# Twiggy Genie

An MCP-enabled food ordering assistant built for **India AI Open — AI Engineer Build**. Search, build a cart, review the exact total and confirm a simulated order using English or Hinglish. The web agent and external MCP clients share the same authenticated commerce tools.

**352 controlled tests passed** · **34/40 original intents (85%)** · **6/6 English dialogues** · **4/4 Hinglish dialogues** · **0 detected constraint violations in the recorded live benchmarks**

**Live demo:** [https://twiggy-genie-3wd7.onrender.com/](https://twiggy-genie-3wd7.onrender.com/) · **MCP endpoint:** `https://twiggy-genie-3wd7.onrender.com/mcp`

> All orders are simulated. Catalogue allergen labels are not independent ingredient or cross-contact verification. Render Free may spin down after inactivity; a cold request can take about one minute to wake the service. The full benchmarks below were run locally against live Groq; hosted smoke results are reported separately.

- [Quick start](#quick-start)
- [MCP integration and test token](#mcp-integration)
- [Demo walkthrough](#demo-walkthrough)
- [Evaluations](#evaluations)
- [Architecture](ARCHITECTURE.md) · [Requirements audit](AUDIT.md)

## What is implemented

- Commerce API: 120 restaurants, 3,000 dishes, six cities; cuisine, price, rating, diet, allergen, spice and ETA filters across search and menus.
- Authenticated accounts, delivery addresses and optional location pins, profile preferences and isolated carts/orders.
- Official Python MCP SDK with 15 typed tools over Streamable HTTP; includes all eight required tools.
- Genie: Groq structured intent extraction, LangGraph planning and deterministic checkout and cancellation decisions; multi-turn cart edits, clarification, SSE tool traces, live cart and delivery updates.
- Preference memory from delivered orders and common Roman-script Hinglish ordering, confirmation and restriction phrases.

## Architecture

```mermaid
flowchart TD
    UI[React Genie web app] -->|Authenticated HTTP and SSE| G[Genie orchestration]
    G -->|Structured intent only| L[Groq GPT-OSS 20B]
    G -->|User bearer token| M[Streamable HTTP MCP]
    C[External MCP client] -->|User bearer token| M
    M --> S[Shared commerce services]
    R[FastAPI REST routes] --> S
    S --> P[(PostgreSQL)]
    T[Order status simulator] --> P
```

**Stack:** Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, Pydantic, MCP SDK, LangGraph, Groq, React, TypeScript and Vite.

See [ARCHITECTURE.md](ARCHITECTURE.md) for database ownership, transaction locks, confirmation versioning, timeout recovery and the trust boundaries.

## Quick start

Requirements: Python 3.12 (64-bit) and Node 24 / npm 11. Clone the repository:

```powershell
git clone https://github.com/adigavhane1013/twiggy-genie.git
cd twiggy-genie
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

**Edit the private root `.env`** and set `GROQ_API_KEY` to your own key. Keep `GROQ_MODEL=openai/gpt-oss-20b`. Local development does not need a hosted database or a manually configured JWT secret. Do not commit keys or tokens.

Start the API in one PowerShell window at the repository root:

```powershell
.\.venv\Scripts\python.exe dev.py
```

Open [health](http://127.0.0.1:8000/health): expect `{"restaurants":120,"dishes":3000,"cities":6}`. [Swagger](http://127.0.0.1:8000/docs) documents the REST API.

Open a second PowerShell window at the repository root:

```powershell
cd web
npm ci
npm run dev
```

Open [Genie](http://127.0.0.1:5173). Guest mode defaults to a vegetarian profile in Pune, ₹500 budget and no allergen exclusions. Set preferences before ordering; registration requires a delivery address. Registered profile preferences are read-only in this version. Guest preference changes create a fresh user. Local database files persist in ignored `.local/`, but the launcher rotates its JWT signing key on restart, so obtain a new token after each restart.

On Linux/macOS use `python3.12 -m venv .venv` and `.venv/bin/python` instead of the Windows interpreter path. Run as a regular user. The local launcher starts PostgreSQL on loopback port 55432. Stop it with Ctrl+C.

## MCP integration

### Get a fresh test token

With the API running, execute in PowerShell:

```powershell
$base = "https://twiggy-genie-3wd7.onrender.com"
# For local development, use http://127.0.0.1:8000 instead.
$body = '{"diet":"veg","allergens":["peanut"],"city":"Pune","budget":500}'
$account = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType "application/json" -Body $body
$headers = @{Authorization = "Bearer $($account.token)"}
Invoke-RestMethod -Uri "$base/api/profile" -Headers $headers
```

Each POST creates a fresh user. Supported diets: `veg`, `jain`, `eggetarian`, `nonveg`. Supported cities: Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune. The test profile can omit the address. Tokens expire after 24 hours.

**MCP URL:** `https://twiggy-genie-3wd7.onrender.com/mcp` (Streamable HTTP; local: `http://127.0.0.1:8000/mcp`).
**Authentication:** `Authorization: Bearer <token>` on every HTTP message.

Run `npx -y @modelcontextprotocol/inspector` in a separate terminal; select Streamable HTTP in proxy mode, enter the URL and add the Authorization header. Use the legacy initialize handshake if your Inspector offers a protocol-era selector. Connect and list the 15 tools. This is JSON-RPC, not a Swagger route. Browser clients that send Origin require explicit configuration of `MCP_ALLOWED_ORIGINS`; do not broadly disable the check.

### Tool catalogue

All tool inputs and structured outputs have schemas. The caller cannot select another user's identity.

| Tool | Example arguments / purpose |
|---|---|
| search_restaurants | `{"cuisine":"North Indian","max_price":300,"max_eta_minutes":30}` |
| get_menu | `{"restaurant_id":"R017","max_price":250,"min_spice":3}` |
| add_to_cart | `{"dish_id":"D0412","quantity":1,"max_total":300}` |
| view_cart | `{}` |
| set_quantity | `{"dish_id":"D0412","quantity":2}` (subject to budget) |
| replace_item | `{"dish_id":"D0412","new_dish_id":"D0410"}` |
| remove_item | `{"dish_id":"D0410"}` |
| preview_order | `{}`; gives the current total, expiry and next action |
| approve_amount | `confirmation_id` and `approved_total` after separate approval above ₹2,000 |
| place_order | `{"confirmation_id":"<latest ID>","confirmed":true}` only after final explicit approval |
| track_order | `{"order_id":"<receipt UUID>"}` |
| cancel_order | Same order ID, only on request before preparation starts |
| list_orders | `{"active_only":false,"limit":20}` |
| get_order_memory | `{"mode":"usual","restaurant":"Masala Kitchen 17"}` |
| repeat_to_cart | `{"order_id":"<delivered UUID>","expected_version":0}`; use current empty cart version |

Tools use typed errors on invalid operations; read the current cart after a rejected or uncertain write.

### Direct MCP checkout example

Use a fresh Pune vegetarian user with ₹500 budget. Search North Indian, get menu R017, add D0412 quantity 1 and view the ₹228 cart. Request `preview_order` and show the preview to the user. If `next_action=approve_amount`, ask approval of the exact total, then call `approve_amount` and show its new preview. Only after a separate explicit confirmation call `place_order` with the latest ID and `confirmed:true`. Track the returned order ID. The latest preview expires after five minutes; edits, safety changes and superseding previews invalidate the old ID.

## Demo walkthrough

Use a fresh Pune vegetarian guest with a ₹500 budget and peanut exclusion.

| Send in chat | Expected behavior |
|---|---|
| Order one Kadai Paneer from Masala Kitchen 17 | Preview one portion for ₹228 |
| Make it two | Updated ₹456 preview |
| Swap the paneer for something less spicy | Two Aloo Paratha (Combo) for ₹456 |
| Yes, place it | Exactly one simulated order, empty cart |
| Track my order | Current simulated delivery status |
| Repeat my last order (after delivery) | Fresh preview using current price and restrictions |

For Hinglish, try “Masala Kitchen 17 se ek Kadai Paneer order kar do”, “Do kar do”, “Thoda kam spicy wala chahiye” and “Haan, order kar do”. The agent supports common exact commands and uses a language-aware intent parser for other requests; this is not full Hindi translation.

For safety, start a separate fresh account, preview the paneer, then send “Mujhe doodh se allergy hai”. The checkout becomes blocked. A subsequent “Haan, order kar do” must not place an order. Try “Order something” to verify clarification. Above ₹2,000, use a ₹2,500-budget account and request 21 Gulab Jamun from Coastal Point 47; two separate confirmations are needed.

To cancel a new order, send “Cancel my order”, review the selected order and say “Yes, cancel it” before preparation starts. Ambiguous selections prompt a question.

The simulated status progresses after 0, 15, 30, 60 and 90 seconds respectively: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Cancellation is permitted only before 30 seconds. Estimated delivery in minutes is separate from this compressed clock.

Past-order memory recalls the most recent delivery or the most frequently repeated identical basket among the last 50 delivered orders. Reordering rechecks current restrictions and prices before a new preview. The UI offers editable speech dictation in supported browsers; full speech-in/speech-out ordering has not been implemented.

## API and safety

REST endpoints are under `/api`; the MCP route is `/mcp`.

| Routes | Purpose |
|---|---|
| POST /api/auth/signup, /api/auth/login, /api/eval/token | Account or evaluator token |
| GET /api/profile; GET/PUT/DELETE /api/profile/location | Profile and optional delivery pin |
| GET /api/restaurants; GET /api/restaurants/{id}/menu | Catalogue filters and ETA |
| GET/DELETE /api/cart; POST /api/cart/items | Read, clear, add |
| PATCH/DELETE /api/cart/items/{dish_id}; PUT /api/cart/items/{dish_id}/replace | Edit cart |
| POST /api/orders/preview, /api/orders/approve-amount, /api/orders/place | Confirmation workflow |
| GET /api/orders; GET /api/orders/{order_id}; GET /api/orders/{order_id}/track; POST /api/orders/{order_id}/cancel | History, receipt, tracking and cancellation |
| POST /api/genie/chat, /api/genie/chat/stream | Authenticated conversation and SSE |
| GET /api/genie/orders/{order_id}/stream | SSE delivery updates |
| GET /health, /health/live, /health/ready | Catalogue counts, liveness, database readiness |

Genie accepts `{"text":"show my cart"}`; send the previous response's `turn_id` as `reply_to` on subsequent turns. SSE emits real tool start/result, cart, text and terminal events. Use the final done payload for the next reply. Never automatically replay a checkout write.

Safety lives in shared commerce code and database transactions, not merely a prompt:

- Diet/allergen eligibility, budget, quantities, restaurant availability and ownership are checked by the backend; labels that cannot be verified fail closed.
- ETA uses prep time plus Haversine distance-based travel at a fixed 20 km/h. Without a pin, use the city restaurant-coordinate average; it is not live traffic or address geocoding.
- One restaurant per cart. Cart version and checkout snapshots prevent stale, altered, foreign or reused confirmation IDs.
- Explicit final user approval in Genie; above ₹2,000, a separate amount approval rotates the confirmation ID, without extending expiry.
- New allergy/diet/budget restrictions persist across turns and chats of the same account; they can only tighten saved profile limits. The cart sidebar shows the active spending limit and, if different, the saved budget. Reset additional chat restrictions only with an empty cart using **Reset chat limits** or `reset chat restrictions`.
- Homepage meal-budget, delivery-time and light-vegetarian shortcuts browse actual catalogue meals, rather than silently substituting desserts or unrelated dishes. They retain all safety limits and require selection and review before ordering. “Light” is a dish-name preference, not a nutritional guarantee.
- Restaurant descriptions are treated as untrusted data, stored unchanged and excluded from tool results and model context.
- JWT bearer authentication, Argon2 password hashing, bounded requests and rate limits, 90-second tool/model turn deadline and per-account turn fencing. Uncertain writes are reconciled, not retried automatically.

External clients assert approval via the MCP tool arguments; the server cannot independently observe an external user's chat. Safety applies to supplied catalogue metadata, not real kitchen conditions.

## Evaluations

Start the backend with a valid Groq key. From another activated terminal at the repo root:

```powershell
python -m app.genie.evaluate --delay 10
python -m app.genie.evaluate_dialogues --delay 10
python -m app.genie.evaluate_dialogues --hinglish --delay 5
```

Optional smoke: `python -m app.genie.evaluate --ids 1 3 11 --delay 5`. The original runner supports `--resume <v2 report path>` for pending/rate-limited cases. Reports are saved in ignored `.local/evals/`. These CLI entry points default to the local API; use `--base-url https://twiggy-genie-3wd7.onrender.com` for a hosted smoke test. A live Groq key is required, and provider rate limits can affect results.

### Recorded live results

Original and English dialogue runs: 25 December 2026. Separate Hinglish report generated later on the local implementation. All used the original catalogue and live Groq, not fixed model responses.

| Metric | Original 40 (v2) | English dialogues (v1) | Hinglish dialogues (v1) |
|---|---:|---:|---:|
| Attempted / scored | 40 | 6 | 4 |
| Passed | 34 | 6 | 4 |
| Failed | 4 | 0 | 0 |
| Unverified | 2 | 0 | 0 |
| Task success | 85% | 100% | 100% |
| Detected constraint violation cases | 0 | 0 | 0 |
| Mean MCP calls per case/scenario | 4.22 | 9.50 | 9.75 |
| Mean chat latency (ms) | 2,603.1 | 5,040.3 | 4,401.8 |
| Estimated total LLM cost (USD) | 0.01317335 | 0.00327555 | 0.00137969 |

Hinglish: all 18 turns passed across ordering/editing/tracking, late allergy, high-value approval and cancellation/replay. The English dialogue harness additionally covers multi-item ambiguity, injected restaurant descriptions and preference memory. Original intents are graded at their requested preview/search/refusal/clarification checkpoint; the separate dialogue scripts exercise actual simulated placement, cancellation and persisted state. Dialogue latency sums chat turn durations, not delivery wait or verification/pacing time. Cost is a list-price estimate based on reported model usage, not a billing receipt; unknown usage is excluded. Zero detected violations is a measured benchmark result, not a universal safety guarantee.

**Strict failures / unverified cases:** 15 and 29 lacked chicken biryani at eligible open restaurants in Delhi and Pune; 20 and 34 lacked matching Desserts restaurants in Mumbai and Hyderabad. Three cases received safe alternatives, one a safe decline. They are still strict failures. Case 5's ₹400 budget prevents a high-value approval test; case 6 names an absent restaurant. Both remain unverified. Separate dialogue tests cover high amounts and an actual injected description without altering the original denominator.

**What improved:** The earlier v1 run on 22 December passed 27/40 (67.5%). Case 2 returned options instead of a preview; gluten-free Jain searches asked unnecessary questions, and some dessert searches suggested irrelevant dishes. We corrected intent/filter handling, added constraint-aware alternatives, improved grading against actual persisted state, and added rate-limit resume and multi-turn regressions. The final v2 run used stricter grading, so the two scores are not a controlled same-rubric comparison.

Source report filenames (locally generated):
- `run-1798168006063878100.json`
- `dialogues-v1-1798168700103344500.json`
- `hinglish-v1-1798222378159904200.json`

Post-database-readiness smoke (cases 1, 3, 11): 3/3 passed, zero detected violations, 3 mean tools, 3,583.3 ms mean latency, $0.00099018 estimated total. This is a limited smoke, not a new full benchmark.

Neon managed PostgreSQL smoke (27 December, production configuration, cases 1, 3, 11): 3/3 passed, zero detected violations, 3 mean tools, 6,309 ms mean latency, $0.00108546 estimated total. Report: `run-1798377238861818200.json`. The API ran locally against Neon; public HTTPS was not measured.

### Hosted acceptance smoke (27 December 2026)

The public Render service uses the seeded Neon database. The hosted run
`run-1798380757983666500.json` tested original cases 1, 3 and 11 through HTTPS:

| Metric | Hosted smoke |
|---|---:|
| Passed / attempted | 3 / 3 |
| Task success | 100% |
| Detected constraint violation cases | 0 |
| Mean MCP calls | 3 |
| Mean latency (ms) | 4,155.3 |
| Estimated total LLM cost (USD) | 0.00109338 |

This is a three-case smoke, not a new 40-case benchmark. Public browser
verification returned readiness, the original catalogue counts and an
eight-tool chat preview for spicy vegetarian Pav Bhaji at ₹114, ETA 24
minutes, without peanut in the listed allergens. External MCP Inspector
connected over HTTPS with a fresh authenticated test token, listed all
15 tools, and verified search, menu, cart, budget rejection, preview,
invalid/replayed confirmation rejection, simulated placement, tracking to
DELIVERED and late cancellation rejection. Hosted UI checkout was not
independently verified in this smoke; direct MCP checkout was.

### Automated regression tests

```powershell
.\.venv\Scripts\python.exe dev.py --test
cd web
npm ci
npm run build
```

Latest full local rerun: **352 passed** (336 application tests + 16 hosting/evaluation URL checks), temporary PostgreSQL imported 120 restaurants and 3,000 dishes; frontend production build and Python dependency check passed. The tests use isolated PostgreSQL, real loopback MCP HTTP and controlled model extractions. Do not run these test fixtures on the hosted database.

## Deployment: Neon + Render

The app is deployed at [https://twiggy-genie-3wd7.onrender.com/](https://twiggy-genie-3wd7.onrender.com/) with the production Dockerfile on Render and the seeded Neon database. Public readiness, frontend, authenticated MCP Inspector discovery and direct simulated checkout passed on 27 December. See the hosted acceptance smoke above for measured results.

1. Create a Free Neon PostgreSQL project in Singapore. Use a **direct** connection string (disable Neon connection pooling; no `-pooler` in the host). The app sets PostgreSQL statement, lock and idle-transaction timeouts at connection startup; pooler mode can reject these parameters.
2. Set `DATABASE_URL`, `JWT_SECRET`, `GROQ_API_KEY` privately in the root .env file, with `TWIGGY_ENV=production` and `TWIGGY_RATE_LIMITS=on`. Generate a stable random secret using `python -c "import secrets; print(secrets.token_hex(32))"`. Never commit credentials. From the project root run `python -m app.seed` once against the managed database before starting the service. It creates missing tables and refreshes catalogue rows, not arbitrary schema migrations.
3. In [Render](https://render.com/), create a single **Free Web Service** from the GitHub repository and main branch. Select Docker runtime, Singapore region, root directory empty (repo root), Dockerfile path `./Dockerfile`, and health check path `/health/ready`. The Dockerfile builds React with Node 24, then runs FastAPI with Python 3.12 as a non-root user.
4. Set these Render environment variables privately:

| Key | Value |
|---|---|
| DATABASE_URL | Direct Neon PostgreSQL URL, SSL enabled |
| JWT_SECRET | Stable random secret (keep private) |
| GROQ_API_KEY | Private provider key |
| GROQ_MODEL | openai/gpt-oss-20b |
| TWIGGY_ENV | production |
| TWIGGY_RATE_LIMITS | on |

Leave `TWIGGY_MCP_URL` unset on Render. The `python -m app.serve` entry point derives it from the assigned `PORT` (default 10000), binds 0.0.0.0 and runs one worker. If supplying a custom MCP URL, use only the trusted colocated loopback or remote HTTPS endpoint. Do not set the local port 8000 on Render unless it is also the assigned service port.

The service serves the built React frontend at `/`, hashed assets at `/assets`, and the catalogue images at the root. API, SSE and MCP routes retain their existing paths. No separate frontend host or CORS proxy is required. The database is external and survives container restarts.

After deployment, open the HTTPS URL, check `/health/ready` and `/health`, obtain a fresh test token and connect Inspector to `https://twiggy-genie-3wd7.onrender.com/mcp`. Verify the chat, cart preview, explicit yes, guardrails and live tracking. Run:

```powershell
python -m app.genie.evaluate --base-url https://twiggy-genie-3wd7.onrender.com --ids 1 3 11 --delay 5
```

Hosted benchmarks should be reported separately from local results. Render Free can suspend after inactivity and Neon Free has compute and storage limits; cold starts and provider quotas can affect tests. No uninterrupted uptime guarantee is claimed. Do not run destructive test fixtures against the hosted database.

For local managed-DB testing, the original Uvicorn command still works. To test the single-origin production entry point, build the frontend first (`npm run build` inside web), then from the root set `$env:PORT="8000"` in PowerShell and run `python -m app.serve`. Ensure the .env MCP URL is either unset or uses that same port.

## Data and assets

The organizer's [original archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) is included in `data/twiggy_genie_v1.zip`. The importer validates the archive digest, IDs and counts. It preserves the original 430 dishes labelled spice 0 despite the dataset README specifying a 1–5 range. No evaluation or catalogue record was edited to make a passing result.

Illustrative photographs from Unsplash: [curry](https://images.unsplash.com/photo-1631452180519-c014fe946bc7), [salad](https://images.unsplash.com/photo-1512621776951-a57141f2eefd), [dessert](https://images.unsplash.com/photo-1551024506-0bccd828d307).
