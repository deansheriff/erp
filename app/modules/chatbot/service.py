"""What other packages may use from the chat bot (ADR 0038): the listener the POS calls
when a cashier accepts or rejects one of its orders (wired in app/wiring.py)."""

from app.modules.chatbot.notices import order_decided

__all__ = ["order_decided"]
