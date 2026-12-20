"""Handoff rules and notes (ADR 0038), ported from bott. Before the model runs: sensitive
keywords, asking for a person, and the turn limit. After it: a ₦ amount no tool returned,
the model saying a person is needed, and low confidence."""

import re
from dataclasses import dataclass

# Categories that get a red flag on the summary note.
RED_FLAGS = frozenset({"refund", "complaint", "allergy", "food_poisoning", "legal"})
UNANSWERED = frozenset({"no_knowledge", "low_confidence", "unverified_price"})
LABELS = {
    "refund": "Refund",
    "complaint": "Complaint",
    "allergy": "Allergy",
    "food_poisoning": "Food poisoning",
    "legal": "Legal",
    "human_request": "Asked for a person",
    "turn_limit": "Turn limit",
    "low_confidence": "Low confidence",
    "no_knowledge": "Not in the knowledge",
    "unverified_price": "Price not from the menu",
    "spend_cap": "Daily AI cap reached",
    "bot_off": "Bot switched off",
    "no_branch": "Inbox not linked to a branch",
    "branch_change": "Another branch after ordering",
    "error": "The bot had a problem",
    "forced": "Simulated",
}


@dataclass(frozen=True, slots=True)
class Decision:
    reason: str
    category: str

    @property
    def red_flag(self) -> bool:
        return self.category in RED_FLAGS

    @property
    def label(self) -> str:
        return LABELS.get(self.category, self.category)


def _phrase(phrase: str) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(w) for w in phrase.lower().split())
    return re.compile(r"(?<!\w)" + words + r"(?!\w)")


def keyword_hit(text: str, keywords: dict[str, list[str]]) -> tuple[str, str] | None:
    """(category, phrase) for the first sensitive keyword found, as a whole word."""
    lowered = (text or "").lower()
    for category, phrases in keywords.items():
        for phrase in phrases:
            if phrase.strip() and _phrase(phrase).search(lowered):
                return category, phrase
    return None


def wants_person(text: str, phrases: list[str]) -> bool:
    lowered = (text or "").lower()
    return any(p.strip() and _phrase(p).search(lowered) for p in phrases)


def before_answer(
    text: str, turns: int, max_turns: int, keywords: dict[str, list[str]], phrases: list[str]
) -> Decision | None:
    hit = keyword_hit(text, keywords)
    if hit:
        category, phrase = hit
        return Decision(f"{LABELS.get(category, category)}: mentioned '{phrase}'", category)
    if wants_person(text, phrases):
        return Decision("The customer asked for a person", "human_request")
    if turns >= max_turns:
        return Decision(f"The bot replied {max_turns} times without resolving it", "turn_limit")
    return None


def after_answer(
    confidence: float,
    needs_human: bool,
    unverified: list[str],
    threshold: float,
    model_reason: str = "",
) -> Decision | None:
    if unverified:
        return Decision(
            f"The reply quoted a price no tool gave ({', '.join(unverified[:3])})",
            "unverified_price",
        )
    if needs_human:
        reason = (
            f"The bot couldn't answer: {model_reason}"
            if model_reason
            else "The bot couldn't answer"
        )
        return Decision(reason[:250], "no_knowledge")
    if confidence < threshold:
        return Decision(
            f"Low confidence ({confidence:.2f}, below {threshold:.2f})", "low_confidence"
        )
    return None


def summary_note(lines: list[str], question: str, decision: Decision, branch: str = "") -> str:
    """`branch`: the chat's branch, "Branch not chosen yet", or empty to leave it out."""
    three = [*lines, "", "", ""][:3]
    flag = "\U0001f6a9 " if decision.red_flag else ""
    return (
        f"{flag}Bot handoff\n"
        + (f"Branch: {branch}\n" if branch else "")
        + f"Summary:\n- {three[0][:200]}\n- {three[1][:200]}\n- {three[2][:200]}\n"
        f"Customer's question: {question[:500]}\n"
        f"Reason: {decision.reason}"
    )


def suggestion_note(reply: str) -> str:
    return (
        "\U0001f4a1 Suggested reply (drafted from the knowledge; check it before sending):\n"
        f"{reply}"
    )


def fallback_summary(
    name: str, history: list[dict[str, str]], question: str, turns: int
) -> list[str]:
    earlier = [h["content"] for h in history if h["role"] == "user"][-2:]
    return [
        f"Customer {name or '(no name)'}; the bot replied {turns} time(s).",
        f"Earlier: {' / '.join(earlier)[:160] or 'no earlier messages'}",
        f"Latest: {question[:160]}",
    ]
