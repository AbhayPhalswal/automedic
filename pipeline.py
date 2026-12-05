"""AutoMedic RAG pipeline. Owner: Abhay.

PLACEHOLDER on main: answer() returns the agreed shape with canned text so the
app and the evaluation can be built now. The real pipeline lands via Abhay's PR.

Public functions (do not change their signatures without telling the team):
    build_index() -> None
    retrieve(query: str, k: int = config.TOP_K) -> list[dict]
    answer(query: str) -> dict   # {"answer", "sources", "declined", "reason"}
"""
import config


def build_index() -> None:
    raise NotImplementedError("Abhay's PR adds this.")


def retrieve(query: str, k: int = config.TOP_K) -> list[dict]:
    """Ranked hits, best first: [{"id", "code", "title", "score", ...}, ...]."""
    return []


def answer(query: str) -> dict:
    query = (query or "").strip()
    if not query:
        return {"answer": "Please type a question.", "sources": [],
                "declined": True, "reason": "empty_query"}
    if "P0420" in query.upper():
        return {
            "answer": "**P0420: Catalyst System Efficiency Below Threshold (Bank 1)** [1]\n\n"
                      "(Placeholder answer. The real pipeline replaces this.)",
            "sources": [{"n": 1, "id": "stub-P0420", "code": "P0420",
                         "title": "Catalyst System Efficiency Below Threshold (Bank 1)",
                         "source": "placeholder", "url": "", "page": None,
                         "vehicle": "", "licence": ""}],
            "declined": False, "reason": None,
        }
    return {"answer": "Placeholder: please share the OBD-II code (for example P0420).",
            "sources": [], "declined": True, "reason": "need_code"}
