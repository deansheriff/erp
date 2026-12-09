"""Stage 16b (ADR 0038): the bot answers. Handoff rules and the ₦ price check; the
webhook's signature; the tools reading the POS for the inbox's branch; the pipeline
answering, staying silent, switched off or paused, and handing off with a summary and a
suggested reply; the daily cap; the Playground; the overview. A fake provider answers
and Chatwoot is a mock: nothing reaches the internet."""

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import ValidationFailed
from app.modules.assistant.providers import (
    ToolCall,
    ToolSpec,
    anthropic_api,
    gemini_api,
    openai_api,
)
from app.modules.chatbot import (
    answer,
    common,
    handoff,
    overview,
    pipeline,
    playground,
    spend,
    tools,
)
from app.modules.chatbot.models import (
    ChatbotContact,
    ChatbotMessage,
    ChatbotTurn,
    ChatbotUsage,
    ChatbotWebhookEvent,
)
from tests.chatbot.conftest import Live, asks, message, said

pytestmark = pytest.mark.db


# ------------------------------------------------------------------ pure rules


def _category(decision: handoff.Decision | None) -> str | None:
    return decision.category if decision else None


def test_handoff_rules() -> None:
    keywords = {"refund": ["refund", "money back"], "allergy": ["nut free"]}

    def before(text: str, turns: int = 0, phrases: tuple[str, ...] = ("human",)) -> str | None:
        return _category(handoff.before_answer(text, turns, 6, keywords, list(phrases)))

    assert before("I want my MONEY  back") == "refund"
    assert before("refunds?") is None  # whole words only
    assert before("Is it nut free?") == "allergy"
    assert handoff.Decision("x", "allergy").red_flag
    assert before("a human please") == "human_request"
    assert before("hello", turns=6) == "turn_limit"
    assert _category(handoff.after_answer(0.9, False, ["₦450"], 0.6)) == "unverified_price"
    assert _category(handoff.after_answer(0.9, True, [], 0.6, "not covered")) == "no_knowledge"
    assert _category(handoff.after_answer(0.5, False, [], 0.6)) == "low_confidence"
    assert handoff.after_answer(0.6, False, [], 0.6) is None
    note = handoff.summary_note(["a", "b"], "Refund?", handoff.Decision("r", "refund"))
    assert note.startswith(chr(0x1F6A9) + " Bot handoff")
    assert note.splitlines()[2:5] == ["- a", "- b", "- "]


def test_every_naira_amount_must_come_from_a_tool() -> None:
    calls = [{"output": {"price": 4500.0, "fee_display": "₦2,000"}}]
    reply = "Jollof is ₦4,500 and delivery N2,000. Total 6500 naira or NGN 7,000."
    assert answer.unverified_amounts(reply, calls) == ["6500 naira", "NGN 7,000"]
    assert answer.parse_json('Sure: {"reply": "hi"} done') == {"reply": "hi"}
    assert answer.parse_json("no json") is None


def test_the_webhook_signature(live: Live) -> None:
    body = b'{"event": "message_created"}'
    now = str(int(clock.now().timestamp()))
    good = pipeline.signature("hook-secret-wxyz9876", now, body)
    assert pipeline.verify(live.db, now, body, good) == "ok"
    assert pipeline.verify(live.db, now, body + b" ", good) == "signature_mismatch"
    assert pipeline.verify(live.db, str(int(now) - 600), body, good) == "stale_timestamp"
    assert pipeline.verify(live.db, None, body, good) == "missing_headers"


# ------------------------------------------------------------------ providers


def test_openai_and_gemini_carry_tool_calls() -> None:
    seen: list[dict[str, Any]] = []

    def openai(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        message = {
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "menu_lookup", "arguments": '{"query": "coke"}'},
                }
            ],
        }
        return httpx.Response(
            200,
            json={
                "model": "gpt-4.1-mini",
                "choices": [{"message": message, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    o = openai_api.OpenAIProvider(
        "k", "gpt-4.1-mini", httpx.Client(transport=httpx.MockTransport(openai))
    )
    spec = ToolSpec(
        "menu_lookup", "Menu.", {"type": "object", "properties": {"query": {"type": "string"}}}
    )
    turn = o.converse(system="S", messages=[{"role": "user", "content": "coke?"}], tools=[spec])
    assert turn.tool_calls == (ToolCall("c1", "menu_lookup", {"query": "coke"}),)
    assert seen[0]["messages"][0] == {"role": "system", "content": "S"}
    assert (
        seen[0]["tools"][0]["function"]["name"] == "menu_lookup"
        and "response_format" not in seen[0]
    )
    o.converse(
        system="S",
        messages=[
            {"role": "user", "content": "coke?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": list(turn.tool_calls),
                "raw": None,
            },
            {
                "role": "tool",
                "tool_call_id": "c1",
                "name": "menu_lookup",
                "content": '{"count": 1}',
            },
        ],
        json_reply=True,
    )
    assert seen[1]["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"query": "coke"}'
    assert seen[1]["messages"][3] == {
        "role": "tool",
        "tool_call_id": "c1",
        "content": '{"count": 1}',
    }
    assert seen[1]["response_format"] == {"type": "json_object"}

    content = {
        "role": "model",
        "parts": [
            {"functionCall": {"name": "opening_status", "args": {}}, "thoughtSignature": "sig"}
        ],
    }

    def gemini(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": content, "finishReason": "STOP"}],
                "usageMetadata": {
                    "promptTokenCount": 5,
                    "candidatesTokenCount": 1,
                    "thoughtsTokenCount": 3,
                },
            },
        )

    g = gemini_api.GeminiProvider(
        "k", "gemini-3.5-flash-lite", httpx.Client(transport=httpx.MockTransport(gemini))
    )
    turn = g.converse(system="S", messages=[{"role": "user", "content": "open?"}], tools=[spec])
    assert turn.tool_calls[0].name == "opening_status" and turn.output_tokens == 4
    g.converse(
        system="S",
        messages=[
            {"role": "user", "content": "open?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": list(turn.tool_calls),
                "raw": turn.raw,
            },
            {
                "role": "tool",
                "tool_call_id": "call_0",
                "name": "opening_status",
                "content": '{"open_now": true}',
            },
        ],
    )
    sent = seen[-1]["contents"]
    assert sent[1] == content  # resent unchanged, thought signature and all
    assert sent[2] == {
        "role": "user",
        "parts": [{"functionResponse": {"name": "opening_status", "response": {"open_now": True}}}],
    }


def test_anthropic_carries_tool_calls() -> None:
    requests: list[dict[str, Any]] = []
    blocks = [
        SimpleNamespace(type="tool_use", id="tu1", name="menu_lookup", input={"query": "coke"})
    ]

    def create(**request: Any) -> Any:
        requests.append(request)
        return SimpleNamespace(
            stop_reason="tool_use",
            content=blocks,
            model="claude-haiku-5-5",
            usage=SimpleNamespace(input_tokens=12, output_tokens=3),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    a = anthropic_api.AnthropicProvider("k", "claude-haiku-5-5", client=client)  # type: ignore[arg-type]
    spec = ToolSpec("menu_lookup", "Menu.", {"type": "object", "properties": {}})
    turn = a.converse(system="S", messages=[{"role": "user", "content": "coke?"}], tools=[spec])
    assert turn.tool_calls == (ToolCall("tu1", "menu_lookup", {"query": "coke"}),)
    assert requests[0]["system"] == "S" and requests[0]["tools"][0]["input_schema"] == {
        "type": "object",
        "properties": {},
    }
    wire = anthropic_api.to_wire(
        [
            {"role": "user", "content": "coke?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": list(turn.tool_calls),
                "raw": turn.raw,
            },
            {"role": "tool", "tool_call_id": "tu1", "name": "menu_lookup", "content": "{}"},
            {"role": "tool", "tool_call_id": "tu2", "name": "opening_status", "content": "{}"},
        ]
    )
    assert wire[1] == {"role": "assistant", "content": blocks}
    assert [b["tool_use_id"] for b in wire[2]["content"]] == ["tu1", "tu2"]  # one user turn


# ------------------------------------------------------------------ tools on POS data


def test_tools_read_the_branch_from_the_pos(live: Live) -> None:
    ctx = tools.ToolContext(live.db, live.place.lekki, "+2348031112222", 7)
    menu = tools.run(ctx, "menu_lookup", {"query": "coca cola"})
    assert menu["items"][0]["name"] == "Coca-Cola 50cl"
    assert (menu["items"][0]["price"], menu["items"][0]["price_display"]) == (500.0, "₦500")
    assert menu["items"][0]["available"] is True
    zone = tools.run(ctx, "delivery_check", {"area": "12 Admiralty Way, Lekki"})
    assert (zone["zone"], zone["fee_display"], zone["minimum_order_display"]) == (
        "Lekki Phase 1",
        "₦1,500",
        "₦2,000",
    )
    assert tools.run(ctx, "delivery_check", {"area": "Ikorodu"})["deliverable"] is False
    hours = tools.run(ctx, "opening_status", {})
    assert hours["open_now"] is True and hours["branch"] == "Lagos Lekki"
    assert tools.run(ctx, "order_status", {})["found"] is False
    assert tools.run(ctx, "cook_dinner", {"x": 1})["error"].startswith("There's no tool")
    assert tools.run(tools.ToolContext(live.db, None), "opening_status", {})["error"] == (
        "This chat's inbox isn't linked to a branch."
    )
    assert [c["ok"] for c in ctx.calls] == [True, True, True, True, True, False]


# ------------------------------------------------------------------ the pipeline


def _turns(live: Live) -> list[ChatbotTurn]:
    return list(live.db.scalars(select(ChatbotTurn).order_by(ChatbotTurn.created_at)))


def test_the_bot_answers_from_the_menu(live: Live) -> None:
    db = live.db
    live.brain.answers = [asks("menu_lookup", query="coca cola"), said("A Coca-Cola 50cl is ₦500.")]
    payload = message("How much is coke?", mid=101)
    assert pipeline.ingest(db, payload) == ("process", 7)
    pipeline.process(db, payload)
    [reply] = live.chatwoot.sent()
    assert reply == {
        "content": "Hi! I'm the restaurant's virtual assistant.\n\nA Coca-Cola 50cl is ₦500.",
        "message_type": "outgoing",
        "private": False,
    }
    assert live.chatwoot.statuses() == []
    [turn] = _turns(live)
    assert not turn.handoff and turn.tool_calls[0]["name"] == "menu_lookup"
    assert turn.confidence == Decimal("0.90") and turn.branch_id == live.place.lekki
    assert db.scalar(select(func.count()).select_from(ChatbotMessage)) == 2  # theirs and ours
    usage = list(db.scalars(select(ChatbotUsage)))
    assert [u.purpose for u in usage] == ["answer", "answer"]
    assert sum(u.cost_usd for u in usage) == spend.cost("claude-haiku-5-5", 1800, 140)
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "chatbot.ai.call")).first()
    assert audit is not None and "Coca" not in json.dumps(audit.changes)  # never the text
    # The prompt names the branch, carries no phone, and the menu came from a tool.
    first = live.brain.calls[0]
    assert "Lagos Lekki branch" in first["system"] and "2348031112222" not in first["system"]
    assert [t.name for t in first["tools"]] == [
        "menu_lookup",
        "order_status",
        "delivery_check",
        "opening_status",
        "place_order",
    ]
    # A resend of the same message is a duplicate; the greeting isn't repeated next time.
    assert pipeline.ingest(db, payload) == ("duplicate", 7)
    live.brain.answers = [said("You're welcome!")]
    pipeline.ingest(db, message("Thanks", mid=102))
    pipeline.process(db, message("Thanks", mid=102))
    assert live.chatwoot.sent()[-1]["content"] == "You're welcome!"


def test_an_invented_price_hands_off_with_notes(live: Live) -> None:
    live.brain.answers = [said("A Coca-Cola is ₦450.")]  # no tool said 450
    payload = message("How much is coke?", mid=201)
    pipeline.ingest(live.db, payload)
    pipeline.process(live.db, payload)
    sent = live.chatwoot.sent()
    assert sent[0]["content"].startswith("Thanks for your patience") and not sent[0]["private"]
    assert live.chatwoot.statuses() == ["open"]
    assert (
        sent[1]["private"]
        and "Reason: The reply quoted a price no tool gave (₦450)" in sent[1]["content"]
    )
    assert "- Says the order came cold." in sent[1]["content"]
    assert len(sent) == 2  # the draft also quoted ₦450, so no suggestion
    [turn] = _turns(live)
    assert turn.handoff and turn.unanswered and turn.handoff_category == "unverified_price"


def test_a_refund_hands_off_before_the_model(live: Live) -> None:
    live.brain.answers = [said("Sorry it came cold. Please send your order number.")]
    payload = message("My order came cold and I want a refund", mid=301)
    pipeline.ingest(live.db, payload)
    pipeline.process(live.db, payload)
    sent = live.chatwoot.sent()
    assert sent[1]["content"].startswith("\U0001f6a9 Bot handoff")
    assert (
        sent[2]["content"].startswith("\U0001f4a1 Suggested reply")
        and "order number" in sent[2]["content"]
    )
    # Set back to pending by a person, the bot starts again with a fresh count.
    conv = pipeline.state_of(live.db, 7)
    assert conv.bot_state == "handed_off"
    conv.handoff_at = clock.now().replace(year=2020)
    live.brain.answers = [said("We're open now.")]
    pipeline.process(live.db, message("Are you open?", mid=302))
    assert conv.bot_state == "active" and conv.bot_turns == 1


def test_silent_paused_off_and_unlinked(live: Live) -> None:
    db = live.db
    pipeline.process(db, message("Hello?", mid=401, status="open"))  # a person owns it
    common.settings(db).switch = "paused"
    pipeline.process(db, message("Hello?", mid=402))
    assert live.chatwoot.requests == [] and live.brain.calls == []
    common.settings(db).switch = "off"
    pipeline.process(db, message("Hello?", mid=403))
    assert live.chatwoot.statuses() == ["open"] and live.brain.calls == []
    common.settings(db).switch = "on"
    pipeline.process(db, message("Hello?", mid=404, conv=8, inbox=99))  # inbox not linked
    assert live.brain.calls == []
    assert (
        "Reason: This chat's inbox isn't linked to a branch" in live.chatwoot.sent()[-1]["content"]
    )
    assert sorted(str(t.handoff_category) for t in _turns(live)) == ["bot_off", "no_branch"]


def test_the_daily_cap_hands_everything_to_people(live: Live) -> None:
    common.settings(live.db).daily_cap_usd = Decimal("0.00")
    pipeline.process(live.db, message("How much is coke?", mid=501))
    assert live.brain.calls == []  # no AI at all, the plain summary instead
    note = live.chatwoot.sent()[1]["content"]
    assert "The daily AI spend cap is reached" in note and "- Customer Adaeze Okafor;" in note


def test_a_resolved_chat_is_summarised_into_memory(live: Live) -> None:
    db = live.db
    live.brain.answers = [said("Yes, we have Coca-Cola.")]
    pipeline.ingest(db, message("Coke?", mid=601))
    pipeline.process(db, message("Coke?", mid=601))
    resolved = {"event": "conversation_status_changed", "id": 7, "status": "resolved"}
    assert pipeline.ingest(db, resolved) == ("summarize", 7)
    from app.modules.chatbot import memory

    memory.summarise_closed(db, 7)
    person = db.scalars(select(ChatbotContact)).one()
    assert person.summaries[0]["summary"] == "Asked about Coca-Cola."
    assert person.phone == "+2348031112222" and memory.profile(person)["name"] == "Adaeze Okafor"
    assert "phone" not in memory.profile(person)
    events = sorted(e.reason for e in db.scalars(select(ChatbotWebhookEvent)))
    assert events == ["ok", "resolved"]


# ------------------------------------------------------------------ playground and overview


def test_the_playground_never_calls_chatwoot(live: Live) -> None:
    chi = live.actor("Chi")
    with pytest.raises(ValidationFailed):
        playground.run(live.db, chi, str(live.place.lekki), "Bot: hi")  # must end with the customer
    live.brain.answers = [
        asks("delivery_check", area="Admiralty Way"),
        said("Yes: ₦1,500 delivery."),
    ]
    asked = playground.run(live.db, chi, str(live.place.lekki), "Do you deliver to Admiralty Way?")
    assert not asked.handed_off and asked.sent.endswith("Yes: ₦1,500 delivery.")
    assert asked.every_amount_checked
    simulated = playground.run(
        live.db,
        chi,
        str(live.place.lekki),
        "Customer: Do you deliver?\nBot: Yes.\nCustomer: My food came cold, refund me",
    )
    assert simulated.decision is not None and simulated.decision.category == "refund"
    assert simulated.lines[2] == "Wants a refund." and "\U0001f6a9" in playground.summary_note(
        simulated
    )
    live.brain.answers = [said("Hello! How can I help?")]
    forced = playground.run(live.db, chi, str(live.place.lekki), "Hello", force_handoff=True)
    assert forced.forced and forced.decision is not None
    assert live.chatwoot.requests == []
    assert all(t.dry_run for t in _turns(live))


def test_the_overview_counts_today(live: Live) -> None:
    db = live.db
    live.brain.answers = [said("Hello!")]
    pipeline.ingest(db, message("Hi", mid=701))
    pipeline.process(db, message("Hi", mid=701))
    pipeline.ingest(db, message("I want a refund", mid=702, conv=9, contact=56))
    live.chatwoot.status = "pending"
    pipeline.process(db, message("I want a refund", mid=702, conv=9, contact=56))
    playground.run(db, live.actor("Chi"), str(live.place.lekki), "Hello")  # not counted
    o = overview.today(db, live.actor("Chi"))
    assert (o.chats, o.answered, o.handed_off, o.answered_share) == (2, 1, 1, 50)
    assert o.reasons == [("refund", "Refund", True, 1)]
    assert [(b.branch, b.inboxes, b.chats, b.answered) for b in o.branches] == [
        ("Lagos Lekki", "4", 2, 1)
    ]
    assert sorted(r.label for r in o.recent) == ["Answered", "Handed off · Refund"]
    assert [r.red_flag for r in o.recent if r.handoff] == [True]
    assert o.spent > 0 and o.last_received is not None
