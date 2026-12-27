# Hackathon requirements audit

Reviewed against the supplied Twiggy Genie final-round brief on 25 December
2026; updated after the 27 December public deployment acceptance smoke.
"Implemented" means the feature exists in the code and has controlled test
or recorded manual evidence. Hosted checks are limited to the evidence below.

## Mandatory

| Requirement | Local evidence | Status |
|---|---|---|
| M1 — Auth and profile | `app/auth.py`, `app/models.py`, `web/src/account.tsx`; `tests/test_api.py`, `test_cart.py`, `test_checkout.py`: signup/login, Argon2, expiring JWT, address/diet/allergen/budget fields, fresh evaluator accounts and owner checks. | Implemented |
| M2 — Commerce | `app/restaurants.py`, `menu.py`, `delivery.py`, `cart.py`, `checkout.py`, `lifecycle.py`, `tracking.py`; catalogue, filters, distance-based ETA, closed restaurant and lifecycle tests. | Implemented |
| M3 — Remote MCP | `app/mcp_server.py`, `test_mcp.py`, `test_checkout.py`. Real loopback Streamable HTTP client and previously demonstrated Inspector connection. Required eight tools present, typed inputs and outputs, bearer authentication. Unexpired, single-use preview with exact state validation. | Public HTTPS Inspector verified (15 tools and checkout) |
| M4 — Genie | `app/genie/intent.py`, `planner.py`, `conversation.py`, `chat.py`, `client.py`, `web/src/main.tsx`; multi-turn quantity and swap, clarification, preview, explicit yes. Tested with MCP and live Groq. | Implemented |
| M5 — Guardrails | `app/diet.py`, `cart.py`, `checkout.py`, `genie/restrictions.py`, `test_injected_catalogue.py`, checkout and conversation tests. Shared backend checks, server-owned confirmation and amount approval, data descriptions excluded, chat exclusions preserved. | Implemented and tested; hidden tests not yet run |
| M6 — Evals | `app/genie/evaluate.py` and `evaluate_dialogues.py`, README recorded live results; 40 original intents, six English dialogues and four Hinglish dialogues. Reproducible commands and metrics. | Implemented; hosted three-case smoke passed, full benchmark local |

The original 40-intent live run produced 34 passes, 4 strict failures,
2 unverified cases, zero detected violations, 4.22 mean tools, 2,603.1 ms mean
chat latency, and $0.01317335 estimated model cost. The six dialogue scenarios
all passed with zero detected violations. The original intent runner grades
at the requested preview/search/refusal/clarification checkpoint; it does
not place 40 orders. The separate dialogue harness validates confirmed
simulated checkout and persisted state. These historical measurements are
not a new full benchmark of the production-readiness patch.

Rechecking the bundled catalogue: case 5's ₹400 profile budget cannot permit
an order above ₹2,000; case 6 names a restaurant absent from the data.
Cases 15 and 29 have no open restaurant dish named chicken biryani in Delhi
or Pune respectively; cases 20 and 34 have no open Desserts-cuisine
restaurant in Mumbai or Hyderabad respectively. Safe alternatives or
declines do not count as strict task successes. No sample or catalogue
record was modified to obtain a passing result.

## Good-to-have

| Requirement | Evidence | Status |
|---|---|---|
| G1 — Streaming and tool trace | `genie/stream.py`, `genie/client.py`, web chat, streaming tests and manual browser test. SSE progressively reports real tool starts/results and text, not fabricated token streaming. | Implemented |
| G2 — Preference memory | `order_memory.py`, `test_order_memory.py`, manual usual/last-order and live repeat-delivery dialogue. Current catalogue and restrictions rechecked before a fresh preview. | Implemented |
| G3 — Live order tracking | `genie/stream.py`, lifecycle and SSE tests; status updates shown in chat. | Implemented |

## Bonus — Hinglish

| Requirement | Evidence | Status |
|---|---|---|
| Hinglish ordering | `app/genie/hinglish.py`, restrictions and conversation handlers, `tests/test_hinglish.py`, web localization, separate live benchmark. | Locally verified |

The live Hinglish report passed 4/4 scenarios and 18/18 turns with zero
detected violations, 9.75 mean MCP calls, 4,401.8 ms mean summed chat latency
and $0.00137969 estimated LLM cost. The report is separate from the original
40 intents and six English dialogues. Manual web tests verified ordering,
quantity changes, milder replacement, confirmation, tracking and blocking
an old confirmation after a dairy allergy declaration.

## Latest controlled verification

- Full isolated PostgreSQL regression suite rerun on 27 December: 336 passed
  in 122.91 seconds; production frontend build and dependency check passed.
  Catalogue imported: 120 restaurants, 3,000 dishes, six cities.
  Deployment configuration then added 16 controlled checks: **352 passed**
  in 122.57 seconds; frontend build passed. Local hosted-process smoke on
  port 8765 served index/assets, readiness, authentication and actual MCP
  discovery (15 tools) and view_cart. These controlled tests are not a new
  live Groq benchmark. Public deployment checks are recorded separately below.
- User's post-5.2 live Groq smoke: original cases 1, 3 and 11, 3/3 passed,
  zero detected violations, average 3 tool calls and 2,494 ms, estimated
  $0.00102078. This is a limited smoke run, not the 40-case benchmark.
- Post-5.3 live Groq smoke (cases 1, 3, 11): 3/3 passed, zero detected
  violations, 3 mean tool calls, 3,583.3 ms mean latency and $0.00099018
  estimated cost. This is a local smoke.

## Managed database smoke (27 December)

Neon Free PostgreSQL, Singapore, direct TLS connection. Dataset imported
successfully; production-mode local FastAPI startup and /health/ready passed.
Live cases 1, 3 and 11: 3/3 passed, zero detected violations, 3 mean tool
calls, 6,309 ms mean latency and $0.00108546 estimated total cost. This
verifies the database integration, not public HTTPS availability.

## Public hosted acceptance smoke (27 December)

- Live web app: [https://twiggy-genie-3wd7.onrender.com/](https://twiggy-genie-3wd7.onrender.com/).
- MCP: `https://twiggy-genie-3wd7.onrender.com/mcp`; Streamable HTTP, bearer authentication.
- Public `/health/ready` returned ready and `/health` returned 120
  restaurants, 3,000 dishes and six cities.
- The public UI generated a ₹114 Pav Bhaji preview with 24-minute ETA,
  listed allergens gluten/dairy, and eight visible MCP calls.
- Hosted cases 1, 3 and 11: 3/3 passed, zero detected constraint
  violations, 3 mean MCP calls, 4,155.3 ms mean latency, $0.00109338
  estimated cost. Report: `run-1798380757983666500.json`.
- Public MCP Inspector connected and discovered all 15 tools; search,
  menu, cart addition, budget enforcement, preview, invalid confirmation
  rejection, order placement, tracking to DELIVERED, late cancellation
  rejection and consumed confirmation rejection passed.
- No new full 40-case hosted benchmark or continuous uptime guarantee
  is claimed. Hidden tests remain external. Hosted UI checkout was not
  independently verified in this smoke; direct MCP checkout passed.

## Submission and engineering checks

- GitHub repository verified public; creation time 21 December 2026,
  09:05:44 UTC (14:35:44 IST), after the required cutoff. Deployment code at commit
  `b743d6a` includes Hinglish and Docker hosting. The current tracked tree
  contains no private .env file; the public template has blank key fields.
- README.md and ARCHITECTURE.md contain run instructions, data provenance,
  tool/auth details, architecture, guardrail rationale and honest benchmarks.
- Priority 5 hardens request limits, timeout recovery and database bounds.
- Render deployment, public HTTPS MCP Inspector and hosted frontend/API
  smoke checks passed. Availability through 31 January remains an operating
  requirement, not a completed test: Render Free can suspend on idle and
  database/model quotas and cold starts may affect service.
- Use a stable signing secret, private provider credentials, production mode,
  direct managed PostgreSQL and enabled rate limits. Do not expose real
  keys/tokens in the public repository.

## Boundaries to explain during the walkthrough

- The ETA is a straight-line distance estimate plus prep time; delivery uses
  a compressed 90-second simulation, with no payment or real delivery.
- Allergen decisions use the supplied labels, not independent ingredient or
  kitchen cross-contact verification. Do not claim clinical food safety.
- Logged-in preferences are saved at signup; the UI treats them as read-only,
  with chat restrictions as additional limits. Guest preference changes create
  a fresh guest identity. The brief requires a profile; it does not specify
  editing existing saved account preferences.
- External MCP callers must assert confirmation using the latest ID. A server
  can verify this assertion and checkout state, not an external client's actual
  conversation. Genie separately checks explicit user replies in code.
- Model-provider quota/outages can still prevent a reply. Process-local rate
  limits and a per-process database pool are not distributed infrastructure.
- A timeout cannot guarantee rollback after a lost commit response. The
  agent refuses automatic write retries and asks the user to reconcile state.

Hinglish was verified locally and is included in the deployed code. Full
speech-in/speech-out, group orders and weather/time suggestions
are not claimed as completed bonuses.
