"""Explainable event links for hotspot grouping, separate from record deduplication."""

from datetime import timedelta
from difflib import SequenceMatcher
from itertools import combinations
import re
import unicodedata

from pydantic import Field

from services.data_fusion_service import EventLink
from utils.normalizer import ContentItem

STOP_WORDS = set("a an the of to for and or is are in on at from by with as be it this that "
                 "new latest update patch notes game gameplay games news players player live "
                 "cs2 counter strike dota apex legends pubg stardew valley version day stage ".split())


class EventAssociation(EventLink):
    aggregation_confidence: float = Field(ge=0, le=1)


def normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def content_terms(text: str) -> set[str]:
    """Latin/Cyrillic words and Chinese bigrams; no external model or learned statistics."""
    text = normalized(text)
    words = set(re.findall(r"[^\W\d_]{3,}", text, flags=re.UNICODE)) - STOP_WORDS
    for phrase in re.findall(r"[\u4e00-\u9fff]+", text):
        words.discard(phrase)
        words.update(phrase[index:index+2] for index in range(len(phrase)-1))
    return words


def title_versions(item: ContentItem) -> set[str]:
    # Exact suffix matters: 7.42 and 7.42a are different updates. Dates are separate anchors.
    return set(re.findall(r"(?<![\d.])\d{1,3}\.\d{1,3}[a-z]?(?![\d.])", normalized(item.title)))


def title_dates(item: ContentItem) -> set[str]:
    return set(re.findall(r"\b\d{1,4}[/\-]\d{1,2}(?:[/\-]\d{1,4})?\b", item.title))


def series_key(item: ContentItem) -> tuple[str, str, str] | None:
    """A named tournament edition AND stage: daily updates may belong to one event series."""
    match = re.search(r"\b([A-Z]{3,8})\s+(20\d{2})\s*[:：-]?\s*(.*?)\s+Day\s+\d+\b", item.title)
    if match:
        stage = normalized(match.group(3)).strip()
        if stage and len(stage) <= 60:
            return match.group(1).casefold(), match.group(2), stage
    return None


def _named_phrases(item: ContentItem) -> set[str]:
    # Named multiword title spans retain original capitalisation as evidence.
    phrases = set()
    tokens = re.findall(r"[A-Za-z][A-Za-z'-]*", item.title)
    for left, right in zip(tokens, tokens[1:]):
        if left[0].isupper() and right[0].isupper() and left.casefold() not in STOP_WORDS and right.casefold() not in STOP_WORDS:
            phrases.add(normalized(left + " " + right))
    return phrases


def event_association(left: ContentItem, right: ContentItem, left_index=0, right_index=1) -> EventAssociation | None:
    """Return a candidate only with multiple independent text anchors; never use title alone."""
    if (not left.game_name or not right.game_name or normalized(left.game_name) != normalized(right.game_name)
            or left.is_mock != right.is_mock or left.source_type != right.source_type
            or (left.app_id and right.app_id and left.app_id != right.app_id)):
        return None
    span = abs(left.published_at-right.published_at)
    if span > timedelta(days=7) or not left.content.strip() or not right.content.strip():
        return None
    versions_a, versions_b = title_versions(left), title_versions(right)
    dates_a, dates_b = title_dates(left), title_dates(right)
    series_a, series_b = series_key(left), series_key(right)
    if versions_a and versions_b and versions_a != versions_b:
        return None
    if dates_a and dates_b and dates_a != dates_b:
        return None
    # Distinct tournament editions, series stages or numbered named events remain distinct.
    years_a = set(re.findall(r"\b20\d{2}\b", left.title))
    years_b = set(re.findall(r"\b20\d{2}\b", right.title))
    if years_a and years_b and years_a != years_b:
        return None
    if series_a and series_b and series_a != series_b:
        return None
    terms_a, terms_b = content_terms(left.content), content_terms(right.content)
    shared_body = terms_a & terms_b
    containment = len(shared_body)/min(len(terms_a), len(terms_b)) if terms_a and terms_b else 0
    title_terms_a, title_terms_b = content_terms(left.title), content_terms(right.title)
    shared_title = title_terms_a & title_terms_b
    title_overlap = len(shared_title)/len(title_terms_a | title_terms_b) if title_terms_a or title_terms_b else 0
    title_ratio = SequenceMatcher(None, normalized(left.title), normalized(right.title), autojunk=False).ratio()
    evidence = ["same_known_game_and_provenance", f"publication_span_hours={span.total_seconds()/3600:.1f}"]
    confidence = None
    if series_a and series_a == series_b and len(shared_body) >= 3 and containment >= 0.25:
        confidence = 0.92
        evidence += [f"tournament_edition_stage={series_a}", "daily_updates_of_one_named_series"]
    elif versions_a and versions_a == versions_b and span <= timedelta(hours=72):
        if len(shared_body) >= 2 and containment >= 0.15:
            confidence = 0.88
            evidence += ["exact_version=" + ",".join(sorted(versions_a)), "shared_substantive_body_terms"]
    else:
        # No edition/stage permission to discard title digits; conflict is a veto for generic matching.
        numbers_a = set(re.findall(r"\d+", left.title))
        numbers_b = set(re.findall(r"\d+", right.title))
        if numbers_a and numbers_b and numbers_a != numbers_b:
            return None
        phrases = _named_phrases(left) | _named_phrases(right)
        confirmed = [phrase for phrase in phrases
                     if phrase in normalized(left.title + " " + left.content)
                     and phrase in normalized(right.title + " " + right.content)
                     and phrase in normalized(left.content) and phrase in normalized(right.content)]
        if confirmed and span <= timedelta(hours=48) and (len(shared_body) >= 3 or containment >= 0.5):
            confidence = 0.85
            evidence += ["named_event=" + ",".join(sorted(confirmed)), "name_present_in_both_bodies"]
        elif (span <= timedelta(hours=48) and len(shared_title) >= 2 and len(shared_body) >= 5
              and containment >= 0.7 and title_ratio >= 0.8 and title_overlap >= 0.75):
            confidence = 0.8
            evidence += ["multiple_distinctive_title_terms", "strong_substantive_body_overlap"]
    if confidence is None:
        return None
    evidence += ["shared_title_terms=" + ",".join(sorted(shared_title)[:12]),
                 "shared_body_terms=" + ",".join(sorted(shared_body)[:12]),
                 f"body_term_containment={containment:.3f}"]
    return EventAssociation(left_index=left_index, right_index=right_index, is_mock=left.is_mock,
        title_similarity=round(title_ratio, 4), content_similarity=round(containment, 4),
        aggregation_confidence=confidence, evidence=evidence)


def find_event_associations(items: list[ContentItem]) -> list[EventAssociation]:
    return [edge for (i, a), (j, b) in combinations(enumerate(items), 2)
            if (edge := event_association(a, b, i, j)) is not None]
