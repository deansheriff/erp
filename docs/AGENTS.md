# AI agents

Phase 18 (ADR 0041). Built so far:
- **18a:** agents, the Tasks page, a task's timeline with questions and answers, the
  background run with its limits, and lookups for answering questions.

Still to come: drafts to confirm with HR records (18b), documents (18c), finance drafts
(18d), writing replies (18e), and agents in Chat and the app (18f). Permissions are in
`docs/PERMISSIONS.md`.

Agents only look things up for now. They change nothing.

## Setting up

1. **Turn the assistant on** (Assistant → Settings, Super Administrators) and accept the
   data kinds agents need (below).
2. **Make a role for each agent** in Administration → Roles, with only what it should
   reach. A role with approval or administration permissions can't be given to an agent
   (anything that approves, decides, reimburses or authorises; posting journals; making
   payments; and the system, identity, roles and audit permissions).
3. **Make the agent** in Agents → Agents (Organisation and Super Administrators): a name,
   a one-line job people see when choosing, the role, its instructions, and on or off.
   Each agent gets its own account, which can't sign in.
4. **Grant "Give tasks to agents"** (`agents.task.give`) to the roles that should use
   them. No role has it by default, except the administrators, who hold everything.

## What may go to the AI provider

Agents send only the kinds accepted in Assistant settings:

| Kind | What's sent | Tools |
|---|---|---|
| Directory | names, job titles, departments, branches | finding people |
| Personal details | contact details such as work emails (later: addresses, dates of birth, next of kin) | added to the above when accepted |
| HR records | the person's own leave balances and requests, and expense claims | their leave, their claims |
| Business records | customers and suppliers with their balances, stock levels, jobs with their applicant counts | customers, suppliers, stock, jobs |

Pay, bank details, statutory IDs and sensitive fields are never sent. There's no setting
to send them.

## Giving a task

In **Agents → Tasks**:

- **Choose an agent** and say what you need. Each card shows what it can look up for you.
- **A task runs in the background.** Its page refreshes while the agent works.
- **The timeline** shows your request, what the agent looked up ("Searched the directory
  for …"; never the data itself), its questions, your answers, and its answer with links
  to the records.
- **Questions:** when something's missing or unclear, the agent asks and the task waits.
- **Adding more:** once it's done, you can add to the task and it carries on.
- **Cancelling:** at any time.
- **Only you** see your tasks.

## What an agent may do for you

- **Both must be allowed.** An agent only uses a lookup when both its role and you hold
  the permission, the agent at least as widely as you. Lookups of your own records (your
  leave, your claims) only need both to hold it.
- **It runs as you**, so every module's own rules apply. Each lookup is in the audit log
  as yours, with the agent's task.
- **Lookups so far:** people; your leave; your expense claims; customers and suppliers
  with what they owe or are owed; stock levels; open jobs with their applicants.

## Limits

- **Tasks:** 100 per person a month (to confirm). Following up doesn't count again.
- **Steps:** after 25 steps (each a model turn) the task asks whether to carry on (to
  confirm). Carry on gives it another 25.
- **Usage** by person, with steps and tokens, is on the Agents page.
- **If a worker misses a task**, a sweep every minute picks it up.

## Defaults (confirm before go-live)

- 100 tasks per person a month.
- 25 steps per task before it asks.
- No role may give tasks except the administrators.
