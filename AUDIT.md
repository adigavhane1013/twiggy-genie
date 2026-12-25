# Hackathon requirements audit

Reviewed against the supplied Twiggy Genie final-round brief on 25 December
2026. "Implemented" means the feature exists in the local code and has
controlled test or recorded manual evidence. It does not mean the hosted
service has passed acceptance testing.

## Mandatory

| Requirement | Local evidence | Status |
|---|---|---|
| M1 — Auth and profile | `app/auth.py`, `app/models.py`, `web/src/account.tsx`; `tests/test_api.py`, `test_cart.py`, `test_checkout.py`: signup/login, Argon2, expiring JWT, address/diet/allergen/budget fields, fresh evaluator accounts and owner checks. | Implemented |
| M2 — Commerce | `app/restaurants.py`, `menu.py`, `delivery.py`, `cart.py`, `checkout.py`, `lifecycle.py`, `tracking.py`; catalogue, filters, distance-based ETA, closed restaurant and lifecycle tests. | Implemented |
| M3 — Remote MCP | `app/mcp_server.py`, `test_mcp.py`, `test_checkout.py`. Real loopback Streamable HTTP client and previously demonstrated Inspector connection. Required eight tools present, typed inputs and outputs, bearer authentication. Unexpired, single-use preview with exact state validation. | Local verification complete; public HTTPS test pending |
| M4 — Genie | `app/genie/intent.py`, `planner.py`, `conversation.py`, `chat.py`, `client.py`, `web/src/main.tsx`; multi-turn quantity and swap, clarification, preview, explicit yes. Tested with MCP and live Groq. | Implemented |
| M5 — Guardrails | `app/diet.py`, `cart.py`, `checkout.py`, `genie/restrictions.py`, `test_injected_catalogue.py`, checkout and conversation tests. Shared backend checks, server-owned confirmation and amount approval, data descriptions excluded, chat exclusions preserved. | Implemented and tested; hidden tests not yet run |
| M6 — Evals | `app/genie/evaluate.py` and `evaluate_dialogues.py`, README live results v2; 40 original intents, plus separate six confirmed multi-turn scenarios. Reproducible commands and metrics. | Implemented; final deployed benchmark pending |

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

## Latest controlled verification

- Full isolated PostgreSQL regression suite: 315 passed (293 previous tests
  plus 22 database/readiness checks); production frontend build passed.
- User's post-5.2 live Groq smoke: original cases 1, 3 and 11, 3/3 passed,
  zero detected violations, average 3 tool calls and 2,494 ms, estimated
  $0.00102078. This is a limited smoke run, not the 40-case benchmark.
- Priority 5.3 live smoke and hosted acceptance checks remain pending.

## Submission and engineering checks

- GitHub repository visibility verified as public via GitHub metadata.
  Production-readiness branch is pushed; integrate the final patch into
  main after local verification. GitHub repository search returned this repo
  with the creation-date filter at/after 20 December 2026 18:30 UTC
  (21 December 00:00 IST) and did not return it with the before-cutoff filter.
  This verifies the cutoff, not the exact creation time.
- README.md and ARCHITECTURE.md contain run instructions, data provenance,
  tool/auth details, architecture, guardrail rationale and honest benchmarks.
- Priority 5 hardens request limits, timeout recovery and database bounds.
- Public deployment, persistent hosted database and HTTPS MCP Inspector
  connection, same-origin routing of the built web app and API/MCP, full
  hosted smoke checks, and availability through 31 January are not yet verified. These are submission blockers, not bonus work.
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

No bonus feature or deployment was started as part of this audit.
