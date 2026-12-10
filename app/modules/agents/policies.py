"""AI workforce permissions (ADR 0041). Giving tasks is granted to no role by default
(Organisation and Super Administrators hold everything); an admin grants it to roles."""

from app.authz.permissions import ORG_ONLY, Permission

TASK_GIVE = Permission(
    "agents.task.give",
    "Give tasks to agents",
    "Give work to an AI agent and confirm what it drafts. An agent only does what both its "
    "role and you are allowed to do, and nothing changes until you confirm it.",
    scopes=ORG_ONLY,
)
AGENT_MANAGE = Permission(
    "agents.agent.manage",
    "Manage agents",
    "Create agents, set each one's role and instructions, turn them on or off, set the "
    "limits, and see usage by person.",
    sensitive=True,
    scopes=ORG_ONLY,
)

PERMISSIONS = (TASK_GIVE, AGENT_MANAGE)
SOD_RULES = ()
