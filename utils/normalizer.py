"""The shared Pydantic contract for future collectors and services."""

from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
import re
from typing import Literal, Self
import unicodedata

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, model_validator


class ContentItem(BaseModel):
    """A game-community item with explicit provenance and mock labeling."""

    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, from_attributes=True, frozen=True
    )

    source_name: str = Field(min_length=1, max_length=100)
    external_id: str = Field(min_length=1, max_length=255)
    source_url: HttpUrl | None = None
    title: str = Field(min_length=1, max_length=500)
    content: str = ""
    game_name: str | None = Field(default=None, max_length=255)
    app_id: int | None = Field(default=None, gt=0, strict=True)
    source_type: Literal["news", "community"] = "news"
    like_count: int | None = Field(default=None, ge=0, strict=True)
    comment_count: int | None = Field(default=None, ge=0, strict=True)
    topic_category: str | None = Field(default=None, min_length=1, max_length=50)
    sentiment: Literal["positive", "neutral", "negative"] | None = None
    published_at: AwareDatetime
    collected_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    is_mock: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def require_real_source_url(self) -> Self:
        if not self.is_mock and self.source_url is None:
            raise ValueError("Real content requires source_url and source_name.")
        if self.is_mock and self.source_type == "community":
            if self.source_url is not None:
                raise ValueError("Mock community data must not claim a real source URL.")
            if not self.game_name or any(value is None for value in (
                self.like_count, self.comment_count, self.topic_category, self.sentiment,
            )):
                raise ValueError("Mock community data requires game, engagement, topic and sentiment fields.")
        return self


class _PlainTextParser(HTMLParser):
    """Extract visible text while preserving basic paragraph boundaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden_depth += 1
        if not self.hidden_depth and tag in {"p", "div", "br", "li", "h1", "h2", "h3", "blockquote"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden_depth = max(0, self.hidden_depth - 1)
        if not self.hidden_depth and tag in {"p", "div", "li", "h1", "h2", "h3", "blockquote"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden_depth:
            self.parts.append(data)


def _clean_text(value: str, *, single_line: bool = False) -> str:
    text = unescape(unicodedata.normalize("NFC", value))
    text = re.sub(r"\[img(?:\s[^\]]*)?\].*?\[/img\]", "", text, flags=re.I | re.S)
    text = re.sub(r"\[(?:/?p|/?h[1-6]|/?list|\*|/\*)\]", "\n", text, flags=re.I)
    text = re.sub(r"\[/?(?:b|i|u|s|quote|code|url)(?:=[^\]]*)?\]", "", text, flags=re.I)
    parser = _PlainTextParser()
    parser.feed(text)
    parser.close()
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", "".join(parser.parts))
    if single_line:
        return " ".join(text.split())
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def normalize_content_item(item: ContentItem | dict) -> ContentItem:
    """Revalidate and clean content without inventing provenance or engagement.

    HTTP(S) URL normalization comes from Pydantic. Query strings and fragments
    are preserved, since they can identify distinct articles or application routes.
    """
    values = item.model_dump(mode="python") if isinstance(item, ContentItem) else item
    validated = ContentItem.model_validate(values)
    values = validated.model_dump(mode="python")
    values["title"] = _clean_text(validated.title, single_line=True)
    values["content"] = _clean_text(validated.content)
    values["published_at"] = validated.published_at.astimezone(UTC)
    values["collected_at"] = validated.collected_at.astimezone(UTC)
    return ContentItem.model_validate(values)
