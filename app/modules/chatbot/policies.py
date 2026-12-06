"""Chat bot permissions (ADR 0038). All organisation-scoped. The AI provider, model, key
and the acceptance of what may leave stay with `system.ai.manage` (ADR 0035); menus,
prices, hours and zones stay with the POS permissions."""

from app.authz.permissions import ORG_ONLY, Permission

SWITCH = Permission(
    "chatbot.bot.switch",
    "Turn the chat bot on or off",
    "Turn the restaurant chat bot on, paused or off for every conversation.",
    scopes=ORG_ONLY,
)
SETTINGS = Permission(
    "chatbot.settings.manage",
    "Manage the chat bot's settings",
    "The Chatwoot connection and its secrets, which inbox answers for which branch and its "
    "transfer account, handoff rules, limits, the daily AI spend cap and the messages.",
    sensitive=True,
    scopes=ORG_ONLY,
)
KNOWLEDGE = Permission(
    "chatbot.knowledge.manage",
    "Manage the chat bot's knowledge",
    "Write, import, version, restore and delete the files the bot answers from.",
    scopes=ORG_ONLY,
)
PLAYGROUND = Permission(
    "chatbot.playground.use",
    "Use the chat bot playground",
    "Ask the bot questions and simulate handoffs without Chatwoot. Uses AI credit.",
    scopes=ORG_ONLY,
)
REPORT = Permission(
    "chatbot.report.read",
    "Read chat bot reports",
    "The overview and analytics: chats, handoffs, unanswered questions, orders and AI "
    "spend, with CSV. They include what customers asked.",
    scopes=ORG_ONLY,
)
CUSTOMERS = Permission(
    "chatbot.customer.manage",
    "Manage chat bot customer data",
    "Search and read what the bot remembers about customers and their chats, and delete it.",
    sensitive=True,
    scopes=ORG_ONLY,
)
PANEL = Permission(
    "chatbot.panel.use",
    "Use the chat bot panel in Chatwoot",
    "Inside a Chatwoot conversation: see why the bot handed off, draft and translate "
    "replies, take over, send, and edit the customer's memory.",
    scopes=ORG_ONLY,
)

PERMISSIONS = (SWITCH, SETTINGS, KNOWLEDGE, PLAYGROUND, REPORT, CUSTOMERS, PANEL)
SOD_RULES = ()
