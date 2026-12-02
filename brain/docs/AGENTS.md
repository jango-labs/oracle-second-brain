# Personal agents

Five specialist agents share **one** Personal Brain. An agent is *data*: a profile in `~/JangoAI/config/agents/<id>.yaml` (edit freely; defaults are never overwritten)
that defines a role prompt, approved tools, permitted knowledge domains (object types), allowed scopes, action boundaries, escalation rules and example workflows.
There is no separate memory, database or vector store per agent (a test asserts none exists). Each profile is also described for humans in the vault under `50_AI_Agents/`
(`jangobrain agents sync-vault`; already done for the real vault).

| Agent | Domains (object types) | Scopes | Tools | Boundaries |
|---|---|---|---|---|
| **productivity** - Personal Productivity & Schedule Manager | project, decision, event, trip, idea, journal_entry | brain | search, entity, project, timeline, calendar (read) | read-only calendar; time blocks/reminders/tasks are *proposed* |
| **meals** - Smart Meal Planner & Grocery Concierge | recipe, restaurant, preference, product, place, event | brain | search, entity, timeline | never purchases/orders; lists are suggestions |
| **travel** - Travel & Itinerary Concierge | trip, place, restaurant, photography_location, event, document, equipment, journal_entry | brain, email, photos, web | search, entity, relationships, timeline, email (read), calendar (read), photos | no bookings; planned != happened; ID data only via explicit Protected opt-in |
| **health** - Health, Fitness & Habit Coach | journal_entry, preference, idea, topic, event | brain | search, entity, timeline | no diagnosis; Protected *health* data only on explicit request, local model only |
| **home** - Home Maintenance & Chore Coordinator | home_asset, purchase, product, document, event | brain, email | search, entity, timeline, email (read), calendar (read) | no purchases/contractors; safety issues -> licensed professional |

## Using them
* Jango AI Ask page -> **Specialist** selector (General / Auto-route / a specific agent); or `POST /v1/ask {"agent": "auto"}`; `POST /v1/agents/{id}/ask`.
* **Routing** is explainable keyword scoring (`POST /v1/agents/route`); ties or low scores fall back to the general Jango front door.
* Retrieval is the same hybrid retriever, restricted to the agent's domains/scopes/tools; if nothing relevant is found the agent says so (no fabrication).
* **Actions are proposals only**: when the question implies an action (schedule, remind, plan, grocery list...) the agent writes proposals to the **Needs review** queue as
  `agent_action` items. Approving records your intent; **no executor exists**, so nothing external (calendar write, purchase, message) can happen. Tested.
* Escalation: anything consequential (calendar/task changes, spending, contacting someone, medical concerns) is out of scope or requires your approval, as written in each profile.
* The read-scope token (MCP) cannot run agents; agents are an admin (Jango AI) capability.

Add an agent: drop a new YAML (validated: unknown tools are rejected) into `config/agents/`; no code change.
