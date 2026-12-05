"""AutoMedic Streamlit app. Owner: Nikhil.

Calls pipeline.answer(query) -> {"answer", "sources", "declined", "reason"}
(see config.py for the full contract).

Theme "Night drive": dark, like a car's infotainment screen. Your questions are
teal bubbles on the right; AutoMedic answers in dark cards. A trouble code is
shown as a glowing cyan readout; declines are an amber card, failures a red one.
Base colours live in .streamlit/config.toml; the rest is the CSS below.

States: empty (welcome card), spinner while answering, answered (readout,
answer, numbered sources matching the [n] citations), follow-up questions when
a description isn't enough (need_code, shown as a normal reply; the chat so far
is passed to pipeline.answer() so the next message is read with it), declined
(why, and what to try next) and error (a plain message; details tucked away).

Run:  streamlit run app.py
"""
import html
import re
import traceback

import streamlit as st

import config

EXAMPLES = [
    "What does P0420 mean?",
    "P0300 on my WagonR",
    "Oil pressure warning light on my Creta",
    "My car shakes when idling",
]

CODE_RE = re.compile(r"\b([PBCU])\s*-?\s*(\d{4})\b", re.IGNORECASE)

_cars = config.VEHICLES
CARS_TEXT = f"{', '.join(_cars[:-1])} or {_cars[-1]}"

# Decline reasons from config.DECLINE_REASONS -> (what happened, what to do next).
DECLINE_HELP = {
    "empty_query": ("Type a code or a question first.",
                    "For example, P0420, or “oil light on my Nexon”."),
    "need_code": ("AutoMedic needs the trouble code for this.",
                  "Ask your garage or use an OBD-II scanner to read the code, "
                  "then type it here, like P0420."),
    "unknown_code": ("{code} isn't in AutoMedic's code list.",
                     "Check the letter and the four digits. Codes such as P1xxx are "
                     "maker-specific and may need the dealer's scanner."),
    "low_confidence": ("AutoMedic's sources don't cover this.",
                       f"Ask about an OBD-II code, or a warning light on a {CARS_TEXT}."),
    "error": ("The answer didn't load.",
              "Ask again. If it fails twice, the data index may need rebuilding."),
}

FAILED_TEXT = "The answer didn't load."

CSS = """
<style>
:root {
  --bg: #121A21; --panel: #18232C; --panel-line: #243440; --side: #0E151B;
  --text: #DBE4EA; --muted: #8FA1AD; --cyan: #3FD0D6; --cyan-soft: #7FE3E8;
  --teal: #1F6F74; --amber: #F0B13A; --amber-bg: #1F1C14; --amber-line: #5A4417;
  --red: #F2766B; --red-bg: #231617; --red-line: #6A2B28;
}
.block-container { max-width: 50rem; padding-top: 1.6rem; }
header[data-testid="stHeader"] { background: transparent; }
section[data-testid="stSidebar"] { background: var(--side); border-right: 1px solid var(--panel-line); }

/* masthead */
.am-top { display: flex; align-items: center; gap: .6rem; padding-bottom: .9rem;
  border-bottom: 1px solid var(--panel-line); margin-bottom: 1.2rem; }
.am-dot { width: .6rem; height: .6rem; border-radius: 50%; background: var(--cyan);
  box-shadow: 0 0 10px var(--cyan); flex: none; }
.am-name { font-size: 1.35rem; font-weight: 700; color: #F1F6F9; margin: 0; padding: 0; line-height: 1; }
.am-tag { color: var(--muted); font-size: .9rem; margin-left: auto; }

/* chat messages: no default avatars or backgrounds */
[data-testid="stChatMessage"] { background: transparent; padding: 0; gap: 0; }
[data-testid="stChatMessageAvatarUser"], [data-testid="stChatMessageAvatarAssistant"],
[data-testid="stChatMessage"] > img { display: none; }

/* your question: teal bubble on the right */
.am-u { margin: 1rem 0 .4rem auto; width: fit-content; max-width: 78%; background: var(--teal);
  color: #EAFCFD; padding: .55rem .9rem; border-radius: 14px 14px 4px 14px; line-height: 1.45; }

/* AutoMedic's reply: dark card on the left */
[class*="st-key-bot"], [class*="st-key-decline"], [class*="st-key-failed"], [class*="st-key-welcome"] {
  background: var(--panel); border: 1px solid var(--panel-line); border-radius: 14px 14px 14px 4px;
  padding: .85rem 1rem; max-width: 92%; }
[class*="st-key-decline"] { background: var(--amber-bg); border-color: var(--amber-line); }
[class*="st-key-failed"] { background: var(--red-bg); border-color: var(--red-line); }
[class*="st-key-welcome"] { max-width: 100%; border-radius: 14px; }

/* the readout */
.am-lbl { color: var(--muted); font-size: .82rem; margin-bottom: .15rem; }
.am-code { font-family: 'DejaVu Sans Mono', 'Consolas', ui-monospace, monospace; font-weight: 700;
  font-size: 2.1rem; letter-spacing: .14em; line-height: 1.1; color: var(--cyan);
  text-shadow: 0 0 12px rgba(63, 208, 214, .35); }
.am-code.dim { color: var(--muted); text-shadow: none; }
.am-title { font-weight: 700; color: #F1F6F9; margin: .25rem 0 .35rem; line-height: 1.35; }
.am-cursor { animation: am-blink 1.1s steps(1) infinite; }
@keyframes am-blink { 50% { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .am-cursor { animation: none; } }

/* sources */
.am-src { border-top: 1px solid var(--panel-line); margin-top: .6rem; padding-top: .45rem;
  font-size: .9rem; color: var(--muted); }
.am-src div { margin: .15rem 0; }
.am-src a { color: var(--cyan-soft); text-decoration: none; }
.am-src a:hover { text-decoration: underline; }

/* decline / failure text */
.am-why { font-weight: 700; margin: 0 0 .2rem; color: var(--amber); }
[class*="st-key-failed"] .am-why { color: var(--red); }
.am-next { margin: 0; }
.am-said { color: var(--muted); font-size: .92rem; margin: .45rem 0 0; }

/* example questions: outlined cyan chips */
[class*="st-key-ex"] button { background: transparent; border: 1px solid var(--teal);
  color: var(--cyan-soft); border-radius: 999px; min-height: 0; padding: .3rem .9rem; }
[class*="st-key-ex"] button:hover { border-color: var(--cyan); color: var(--cyan); }

/* sidebar */
[class*="st-key-new"] button { background: transparent; border: 1px solid #2B6F74; color: var(--cyan-soft); }
[class*="st-key-hist"] button { background: transparent; border: none; color: var(--muted);
  justify-content: flex-start; padding: .3rem .5rem; min-height: 0; }
[class*="st-key-hist"] button:hover { background: #1B2832; color: var(--text); }
.am-side-h { color: var(--muted); font-size: .8rem; margin: 1rem 0 .2rem .5rem; }
.am-side-note { color: var(--muted); font-size: .85rem; line-height: 1.45; margin-top: 1.4rem; }
.am-side-note b { color: var(--text); }

[data-testid="stChatInput"] > div { border-radius: 10px; border: 1px solid #2B3C48; }
.stApp button:focus-visible { outline: 2px solid var(--cyan); outline-offset: 2px; }
</style>
"""


# ------------------------------------------------------------ helpers (no Streamlit)
def safe_answer(answer_fn, query: str) -> dict:
    """Call the pipeline and always return the contract shape, never raise."""
    try:
        out = answer_fn(query)
        if not isinstance(out, dict) or not {"answer", "sources", "declined", "reason"} <= set(out):
            raise ValueError(f"pipeline.answer() returned an unexpected shape: {out!r}")
        return out
    except Exception:  # noqa: BLE001 - the app must never crash on a question
        return {"answer": FAILED_TEXT, "sources": [], "declined": True,
                "reason": "error", "detail": traceback.format_exc()}


def find_code(text: str) -> str:
    """First OBD-II code in the text, normalised: 'p 0420' -> 'P0420'; '' if none."""
    m = CODE_RE.search(text or "")
    return (m.group(1) + m.group(2)).upper() if m else ""


def sorted_sources(sources: list) -> list:
    return sorted(sources or [], key=lambda s: (s.get("n") is None, s.get("n") or 0))


def _safe_url(url: str) -> str:
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else ""


def sources_html(sources: list) -> str:
    """Numbered sources matching the [n] citations: [n] title (linked), where it's from."""
    rows = []
    for s in sorted_sources(sources):
        title = s.get("title") or s.get("id") or "Untitled"
        if s.get("code") and s["code"] not in title:
            title = f"{s['code']}: {title}"
        label = html.escape(f"[{s.get('n', '?')}] {title}")
        url = _safe_url(s.get("url", ""))
        head = f'<a href="{html.escape(url)}" target="_blank" rel="noopener">{label}</a>' if url else label
        where = s.get("source") or ""
        if s.get("vehicle") and s["vehicle"] not in where:
            where = f"{where} ({s['vehicle']})" if where else s["vehicle"]
        if s.get("page") is not None:
            where = f"{where}, page {s['page']}" if where else f"page {s['page']}"
        rows.append(f"<div>{head}{', ' + html.escape(where) if where else ''}</div>")
    return f'<div class="am-src">{"".join(rows)}</div>' if rows else ""


def readout_html(label: str, code: str = "", title: str = "", dim: bool = False, empty: bool = False) -> str:
    """The glowing readout at the top of a card: small label, big code, its name."""
    if empty:
        code_html = '<div class="am-code dim">P<span class="am-cursor">_</span>___</div>'
    elif code:
        code_html = f'<div class="am-code{" dim" if dim else ""}">{html.escape(code)}</div>'
    else:
        code_html = ""
    title_html = f'<div class="am-title">{html.escape(title)}</div>' if title else ""
    return f'<div class="am-lbl">{html.escape(label)}</div>{code_html}{title_html}'


# ------------------------------------------------------------ rendering
def render_result(result: dict, query: str, key: str) -> None:
    code = find_code(query)
    srcs = sorted_sources(result.get("sources"))

    # Follow-up questions to narrow the problem down: a normal reply, not a decline card.
    if result.get("reason") == "need_code" and (result.get("answer") or "").strip():
        with st.container(key=f"bot_{key}"):
            st.markdown(result["answer"])
        return

    if not result["declined"]:
        with st.container(key=f"bot_{key}"):
            match = next((s for s in srcs if code and s.get("code") == code), None)
            first = srcs[0] if srcs else {}
            if match:
                st.markdown(readout_html("Trouble code", code, match.get("title", "")), unsafe_allow_html=True)
            elif first.get("vehicle") and not first.get("code"):
                # Not the record title: a manual page can cover several lights, so its title may
                # name a neighbouring one (the Nexon pages are tables).
                st.markdown(readout_html("From the owner's manual", title=f"{first['vehicle']} warning light"),
                            unsafe_allow_html=True)
            st.markdown(result["answer"])
            refs = sources_html(srcs)
            if refs:
                st.markdown(refs, unsafe_allow_html=True)
        return

    reason = result.get("reason") or "error"
    why, next_step = DECLINE_HELP.get(reason, DECLINE_HELP["error"])
    why = why.format(code=code or "That code")
    failed = reason == "error"
    with st.container(key=f"{'failed' if failed else 'decline'}_{key}"):
        if reason == "unknown_code" and code:
            st.markdown(readout_html("Trouble code", code, "No record", dim=True), unsafe_allow_html=True)
        # The pipeline's own words add detail (e.g. "index missing"). For need_code they say why:
        # symptoms that fit several codes, or a light the car's manual pages don't cover. They
        # already say what to do, so they replace the generic next step.
        said = (result.get("answer") or "").strip()
        own_words = reason in ("need_code", "unknown_code", "error") and said and said != FAILED_TEXT
        body = f'<p class="am-why">{html.escape(why)}</p>'
        if not (reason == "need_code" and own_words):
            body += f'<p class="am-next">{html.escape(next_step)}</p>'
        if own_words:
            body += f'<p class="am-said">{html.escape(said)}</p>'
        st.markdown(body, unsafe_allow_html=True)
        if result.get("detail"):
            with st.expander("Technical details"):
                st.code(result["detail"])


def user_bubble(text: str) -> None:
    st.markdown(f'<div class="am-u">{html.escape(text)}</div>', unsafe_allow_html=True)


@st.cache_resource(show_spinner="Starting AutoMedic…")
def load_pipeline():
    """Import the pipeline once per server and warm it up so the first question is quick."""
    import pipeline
    try:
        pipeline.retrieve("P0420")  # loads (or builds) the index; real errors surface per question
    except Exception:  # noqa: BLE001
        pass
    return pipeline


def main() -> None:
    st.set_page_config(page_title="AutoMedic", layout="centered")
    st.markdown(CSS, unsafe_allow_html=True)

    if "messages" not in st.session_state:
        st.session_state.messages = []
    pending = None

    with st.sidebar:
        if st.button("+ New question", key="new", use_container_width=True):
            st.session_state.messages = []
            st.rerun()
        asked = [m["content"] for m in st.session_state.messages if m["role"] == "user"]
        if asked:
            st.markdown('<div class="am-side-h">This session</div>', unsafe_allow_html=True)
            for i, q in enumerate(reversed(asked)):
                if st.button(q, key=f"hist{i}", use_container_width=True, help="Ask again"):
                    pending = q
        st.markdown(
            '<div class="am-side-note">Answers come only from the dtcdb OBD-II code list '
            "(checked against the Delaware DMV list) and the warning-light pages of the "
            f"{html.escape(', '.join(_cars[:-1]))} and {html.escape(_cars[-1])} owner's manuals. "
            "Safety warnings are quoted word for word from the manual."
            "<br><br>The Delaware DMV says its list is “for information purposes only and is not "
            "intended for use in vehicle repairs”.</div>",
            unsafe_allow_html=True)

    st.markdown('<div class="am-top"><span class="am-dot"></span><h1 class="am-name">AutoMedic</h1>'
                '<span class="am-tag">Car trouble codes, explained</span></div>', unsafe_allow_html=True)

    typed = st.chat_input("Describe the problem, a warning light or a code")
    pending = typed or pending

    # Empty state: an empty readout, then example questions as chips.
    if not st.session_state.messages and not pending:
        with st.container(key="welcome"):
            st.markdown(readout_html("Trouble code", empty=True), unsafe_allow_html=True)
            st.markdown("Tell me what your car is doing, which warning light is on, or the code "
                        f"from your scanner. I know the warning lights of the {CARS_TEXT}.")
        cols = st.columns(2)
        for i, ex in enumerate(EXAMPLES):
            if cols[i % 2].button(ex, key=f"ex{i}", use_container_width=True):
                pending = ex

    for i, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            if msg["role"] == "user":
                user_bubble(msg["content"])
            else:
                render_result(msg["result"], msg["query"], key=str(i))

    if pending:
        n = len(st.session_state.messages)
        with st.chat_message("user"):
            user_bubble(pending)
        with st.chat_message("assistant"):
            # The chat so far, so a reply to AutoMedic's follow-up questions is read with it.
            history = [{"role": "user", "content": m["content"]} if m["role"] == "user" else
                       {"role": "assistant", "content": m["result"].get("answer", ""),
                        "reason": m["result"].get("reason")}
                       for m in st.session_state.messages]
            with st.spinner("Looking that up…"):
                result = safe_answer(lambda q: load_pipeline().answer(q, history=history), pending)
            render_result(result, pending, key=str(n + 1))
        st.session_state.messages += [{"role": "user", "content": pending},
                                      {"role": "assistant", "result": result, "query": pending}]


main()
