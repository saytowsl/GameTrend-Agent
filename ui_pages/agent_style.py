"""Workspace-only styling; no shared navigation or other page selectors."""

STYLE = """
<style>
.st-key-agent_workspace { --agent-accent:#b8f34a; }
.st-key-agent_workspace [data-testid="stVerticalBlock"] { gap:.85rem; }
.st-key-agent_workspace [data-testid="stChatMessage"] { background:transparent; padding:0; }
.st-key-agent_workspace [data-testid="stChatMessageAvatarAssistant"],
.st-key-agent_workspace [data-testid="stChatMessageAvatarUser"] { display:none; }
.st-key-agent_workspace [data-testid="stChatMessageContent"] { min-width:0; width:100%; }
.st-key-agent_workspace [data-testid="stMetric"] { min-height:86px; padding:14px 16px; background:#111c25; border-color:#283440; }
.st-key-agent_workspace [data-testid="stMetricValue"] { font-size:1.4rem; letter-spacing:-.03em; }
.st-key-agent_workspace [data-testid="stMetricLabel"] { font-size:.73rem; }
.st-key-agent_workspace [data-testid="stText"] { white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.8; font-size:.88rem; }
.st-key-agent_workspace [data-testid="stMarkdownContainer"] { overflow-wrap:anywhere; }
.st-key-agent_workspace [data-testid="stCaptionContainer"] p { color:#9aafbd; font-size:.75rem; }
.st-key-agent_workspace [data-testid="stExpander"] { border:1px solid #273541; border-radius:12px; background:#101922; }
.st-key-agent_workspace [data-testid="stExpander"] summary { min-height:52px; font-size:.88rem; }
.st-key-agent_workspace [data-testid="stCode"] { max-width:100%; overflow-x:auto; }
.st-key-agent_workspace [data-testid="stDataFrame"] { max-width:100%; overflow-x:auto; }
.agent-hero { padding:20px 26px; background:linear-gradient(110deg,#18271c 0%,#13201f 45%,#111b25 100%); border:1px solid #344837; border-radius:16px; position:relative; }
.agent-kicker { color:#b8f34a; letter-spacing:.16em; font-size:10px; font-weight:750; margin-bottom:14px; }
.agent-hero h2 { color:#f1f6ef; font-size:1.65rem!important; margin:0 0 9px; line-height:1.45; }
.agent-hero p { color:#9caeaa; max-width:850px; line-height:1.8; font-size:.86rem; margin:0; }
.agent-capabilities { display:flex; gap:9px; flex-wrap:wrap; margin-top:14px; }
.agent-capabilities span { font-size:11px; padding:6px 10px; color:#c5d7c3; background:#23342a; border:1px solid #3a4b3a; border-radius:7px; }
.agent-section { display:flex; align-items:center; gap:10px; color:#e8f0f3; font-size:.98rem; font-weight:700; margin:9px 0 3px; }
.agent-section small { font-size:10px; color:#8b9da7; letter-spacing:.14em; font-weight:500; }
.agent-badge { display:inline-flex; align-items:center; padding:5px 9px; border-radius:6px; font-size:11px; font-weight:650; border:1px solid #3c4a59; color:#abb9c7; background:#1b2630; white-space:nowrap; }
.agent-badge.success { color:#b8f34a; border-color:#44603a; background:#21341f; }
.agent-badge.partial_success,.agent-badge.insufficient_data { color:#f5c774; border-color:#6b5530; background:#362e1e; }
.agent-badge.failed { color:#ffadb6; border-color:#71414a; background:#37232b; }
.agent-badge.running { color:#8fceff; border-color:#355b7a; background:#1c2e3e; }
.agent-badge.cancelled { color:#acb1bc; background:#282c35; }
.agent-task { display:flex; gap:14px; border-left:3px solid #b8f34a; padding:15px 19px; border-radius:0 10px 10px 0; background:#16201f; margin:12px 0 15px; }
.agent-task-label { font-size:10px; color:#b8f34a; letter-spacing:.12em; flex-shrink:0; padding-top:4px; }
.agent-task-text { font-size:.92rem; line-height:1.8; color:#e6ede9; white-space:pre-wrap; overflow-wrap:anywhere; min-width:0; }
.agent-result-heading { display:flex; justify-content:space-between; align-items:center; gap:12px; margin:8px 0; flex-wrap:wrap; }
.agent-result-heading strong { font-size:1.1rem; letter-spacing:-.02em; }
.agent-result-heading .meta { display:flex; gap:7px; }
.agent-stage-grid { display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:9px; }
.agent-stage { border:1px solid #2c3947; background:#121c26; border-radius:10px; padding:15px 13px; min-width:0; }
.agent-stage .num { color:#6f8492; font-size:10px; margin-bottom:12px; font-family:monospace; }
.agent-stage .name { color:#d9e3eb; font-size:12px; font-weight:650; margin-bottom:12px; }
.agent-stage .time { color:#879ba9; font-size:10px; margin-top:10px; }
.agent-stage .detail { color:#a5b5c2; font-size:11px; line-height:1.7; margin-top:10px; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; }
.agent-empty { padding:28px 23px; border:1px dashed #3b4854; background:#111a23; border-radius:12px; }
.agent-empty strong { font-size:.9rem; color:#cbd8e1; }
.agent-empty p { margin:8px 0 0; color:#8fa2b1; font-size:.8rem; line-height:1.85; }
.agent-step { display:flex; align-items:flex-start; gap:13px; padding:3px 0 12px; }
.agent-step-index { display:grid; place-items:center; width:28px; height:28px; background:#233328; border:1px solid #43553e; border-radius:8px; color:#b8f34a; font-size:12px; flex-shrink:0; }
.agent-step-body { flex:1; min-width:0; }
.agent-step-title { font-weight:650; color:#dce6ec; font-size:.88rem; line-height:1.7; }
.agent-step-sub { color:#91a3b3; font-size:.75rem; margin-top:5px; overflow-wrap:anywhere; }
.agent-evidence-title { font-size:.96rem; line-height:1.65; font-weight:650; color:#e1ebf2; margin-bottom:8px; overflow-wrap:anywhere; }
.agent-mini-label { color:#91a5b2; font-size:10px; text-transform:uppercase; letter-spacing:.08em; margin-bottom:8px; }
.agent-report-title { font-size:1.2rem; line-height:1.6; font-weight:700; color:#e5eee8; overflow-wrap:anywhere; }
.agent-report-section { font-size:.85rem; color:#d5e3db; font-weight:700; margin:3px 0 12px; }
.agent-report-section span { color:#b8f34a; margin-right:9px; font-family:monospace; }
.st-key-agent_composer { border:1px solid #3d5039!important; border-radius:14px; padding:17px 19px; background:#121e23; margin-top:14px; }
.st-key-agent_composer [data-testid="stChatInput"] { border:1px solid #43543d; border-radius:10px; background:#0d161d; }
.st-key-agent_workspace .st-key-agent_examples button { text-align:left; background:#15212b; border-color:#2e404b; min-height:49px; }
.st-key-agent_workspace .st-key-agent_examples button:hover { border-color:#8bb44d; background:#1d3026; }
@media(max-width:1200px) { .agent-stage-grid { grid-template-columns:repeat(3,minmax(0,1fr)); } .agent-hero { padding:23px; } }
@media(max-width:760px) { .agent-stage-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } .agent-hero h2 { font-size:1.35rem!important; } .agent-task { flex-direction:column; gap:7px; } }
</style>
"""
