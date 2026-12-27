# Twiggy architecture

## Current request flow

The React/TypeScript Vite frontend sends authenticated requests to FastAPI
and consumes SSE chat and order events. Genie extracts typed intent with
Groq, uses LangGraph for planning and calls the same authenticated Streamable
HTTP MCP endpoint as external clients. Checkout decisions stay in Python.
The registry exposes 15 typed tools (all eight required, plus amount approval,
cart edits, order memory/repeat and history). The web app uses same-origin
relative API routes; local Vite proxies /api to FastAPI. The production Dockerfile builds the frontend, then the Python service serves
its compiled assets on the API origin. The app is deployed at
`https://twiggy-genie-3wd7.onrender.com/`, with public
Streamable HTTP at `/mcp` and external managed Neon PostgreSQL.

FastAPI routes use SQLAlchemy sessions backed by PostgreSQL. The local launcher and the managed database entry point share the same API and schema.

| Module | Responsibility |
|---|---|
| dev.py | Run a local database and start the API or an isolated test suite |
| app/db.py | Configure the PostgreSQL engine and one session per request |
| app/models.py | Define restaurants, dishes, users and profiles |
| app/seed.py | Validate the official archive, create missing tables and import menus atomically |
| app/auth.py | Register accounts, verify logins, issue tokens and read the authenticated profile |
| app/restaurants.py | Search the city catalogue and find the fastest eligible dish per restaurant |
| app/menu.py | Apply menu filters and attach each dish's ETA |
| app/diet.py | Check dietary labels and listed allergens |
| app/delivery.py | Store account-specific delivery pins and estimate travel time |
| app/cart_api.py | Bind authenticated HTTP requests to typed cart operations |
| app/cart.py | Validate and persist per-user carts, totals, versions and estimates |
| app/checkout.py | Bind previews to the authenticated cart, check approvals and store order receipts |
| app/lifecycle.py | Calculate the simulated stage and persist due changes in PostgreSQL |
| app/tracking.py | Fetch user-scoped history, track an order and apply the cancellation policy |
| app/main.py | Mount the routes and expose the catalogue counts |

## Identity

A signup saves an Argon2 password hash and a profile in one transaction. An evaluator token request creates a new UUID and profile without login credentials. Both paths use signed, expiring JWTs. The profile lookup uses the verified token subject as its key. Requests cannot supply another profile ID.

## Catalogue

Each dish references its original restaurant ID. Restaurant descriptions are untrusted text. They are stored unchanged and excluded from the current API responses. Reseeding writes only restaurant and dish rows. Evaluation cases stay in the archive, separate from application decisions.

## Estimated delivery

A delivery pin belongs to one profile. The authenticated token selects the profile for reads and writes. FastAPI resolves the delivery point once per request. A missing pin falls back to the average coordinates of all restaurants in the city, including closed ones, so the estimate stays stable when availability changes.

Haversine distance uses a 6,371 km Earth radius. The simulated travel time is the unrounded distance divided by 20 km/h, converted to minutes and rounded up. Display distance is rounded separately. Each dish adds its own preparation time.

Restaurant search reads matching restaurants and dishes in one join. The fastest ETA uses only dishes that satisfy price, vegetarian filters, saved diet, listed allergens and budget together. Without a deadline, browsing can include a restaurant with no suitable dishes and a null ETA. With a deadline, only open restaurants with an eligible dish arriving by the deadline qualify. A menu may narrow results further with dish-specific filters.

## Cart consistency

One profile owns one cart. A composite key on user and dish keeps one line per dish. Each cart request locks the authenticated profile row for the transaction, including when no cart exists yet. Concurrent edits for that account therefore see the previous committed quantity. The service reads catalogue prices, availability, dietary labels and allergen lists itself. Clients supply dish IDs and quantities.

An edit first builds a proposed set of lines. The service validates the complete result before saving any line. A failed replacement preserves the original item. The optional cart budget can only lower the profile limit. Emptying the cart resets that lower limit. A change to cart contents or the limit increments the cart version in the same transaction. Checkout must also recheck availability, prices and the destination because those can change independently of the cart version.

The simulator uses one restaurant per cart. It assumes parallel preparation, including repeated portions, and adds a single trip to the longest preparation time. Removing the last item allows a new restaurant. Replacing the sole line can also switch restaurants. A restaurant that closes after items were added blocks further additions and has a null ETA.

## Checkout

The latest preview for each account is stored in order_confirmations. A random UUID identifies it. The record expires five minutes after preview and contains the server-computed cart, version, amount, address, delivery point and estimate. Editing a cart and restoring its old quantity changes the version twice. Saving or clearing a delivery pin invalidates the preview even if the ETA stays the same.

The caller must explicitly set confirmed to true for placement. Above ₹2,000, a separate request must first approve the exact amount. That step rotates the ID without extending its expiry. A caller can assert approval through the API. Genie must separately wait for the actual user response at each step. A confirmation ID alone cannot establish human consent.

Cart edits, pin writes, previews and placement acquire the same account lock. Final validation recomputes eligibility, prices, availability and delivery information. The database stores the order, copies the original line prices to order_items, consumes the preview and empties the cart within one transaction. A unique constraint on user and cart version prevents duplicate placement. If the transaction fails, none of those writes take effect. Receipt queries filter by both order and authenticated owner.

## Order lifecycle

FastAPI starts a background task after a startup catch-up pass. Every two seconds it checks for active orders that have reached their next milestone. PostgreSQL row locks with SKIP LOCKED let concurrent workers leave busy orders to the worker handling them. Synchronous database operations run in a worker thread. Shutdown signals the task to exit.

The simulator uses elapsed UTC time since placement. A restart can skip past missed milestones without restarting the clock. Progress never moves backwards, and CANCELLED stays final. This compressed 90-second schedule is independent of the original distance-based ETA.

The history query reads only the authenticated user's page and calculates current stages at read time. Tracking, receipt lookup and cancellation lock the requested order by owner and ID before checking its current stage. This check prevents an outdated PLACED row from permitting cancellation after 30 seconds. Foreign and unknown orders both return 404. History and tracking omit the delivery address and coordinates.

## MCP boundary

The exact /mcp route passes Streamable HTTP to the official Python SDK. Its
stateless session manager starts and stops alongside the order simulator.
Every HTTP message goes through the same bearer verifier as REST. The verified
owner travels on request state. Tool arguments cannot choose an owner.
Non-browser clients can omit Origin. Requests with an Origin must match an
explicit entry in MCP_ALLOWED_ORIGINS (comma-separated, no spaces).

The tool registry derives JSON schemas from Pydantic models. Pydantic validates
each call before a worker thread opens its own SQLAlchemy session. The SDK
checks structured results against the published output schema. Restaurant
descriptions stay outside the tool output. The database owns checkout state
across calls, including expiry, amount approval and single use.

A valid ID and confirmed=true establish what the client submitted. They cannot
prove what a person said to an external assistant. Genie must display the preview,
wait for an explicit reply and ask again after high-value approval.

## Genie client and planned conversation flow

Each turn opens a fresh client session using the caller's bearer token.
Cart state lives in PostgreSQL across turns. The tool registry is discovered
over MCP. A local allowlist limits what a future model can call. Amount
approval, placement and cancellation stay out of the model's dispatcher.
The next module must handle these decisions from explicit user replies and
server-held state. Tool traces record name, success and elapsed milliseconds
without credentials, arguments, addresses or confirmation IDs.

For “make it two”, a single known cart line allows set_quantity. Without
a clear item the agent should ask which dish. For a swap, first check
get_menu for a suitable replacement and use replace_item to avoid losing
the original line on failure. The client never retries a failed write.
A transport failure can leave the outcome unknown, so reconcile before retrying.

## Intent extraction

The standalone parser passes one message and a strict JSON schema to Groq.
Only the message goes into the user prompt. Profile records, expected outcomes,
restaurant data, tokens for Twiggy and tool definitions are excluded.
Pydantic checks types and bounds. The schema has no place_order action or
confirmation fields. A bare yes is a reply and cannot itself invoke checkout.

The resolver takes the lowest active budget and the union of profile and
parsed exclusions. Unknown allergens stop resolution. The narrower diet wins,
with Jain retaining its additional menu restriction. These are planning limits.
An explicit request for an incompatible dish still needs a refusal or a safe
alternative during planning. The parser cannot guarantee a constraint was
extracted correctly. The commerce service remains authoritative.

The CLI uses an empty cart and a sample profile. It makes no commerce calls.
Elapsed milliseconds cover the outbound model request and validation.

## First-turn planning

After extraction, LangGraph runs inspect_cart, discover, choose and prepare.
A terminal status ends the graph early. Each invocation owns its client and
profile. Search and clarification can tighten account restrictions without
changing cart items. For an existing cart the planner asks before making further edits.

The quantity determines a per-portion price ceiling. The search scans open
restaurants in catalogue ranking order until three menus have a matching dish
or the list ends. Menu filters narrow the result and a second local check
enforces parsed limits before ranking by dish rating, then ETA, price and ID.
This is a shortlist, not a citywide optimum. Name matching uses words from the
requested dish. Alternatives are offered without changing the cart. Requests
with unresolved preferences also stop at options.

For an order the planner adds one selected line with expected_version. The
cart service checks this optional precondition under the account lock. Preview
is a separate tool call. If a later operation fails the addition may already
have committed, so the graph never retries a write. No placement tool is
reachable from the graph. Only the local demo mints a fresh evaluator token.

When a named ingredient obviously conflicts with an exclusion, the planner
stops before restaurant discovery. This conservative word check can also flag
substitutes. It is only used to refuse, never to certify a dish as suitable.

## Multi-turn Genie endpoint

The server uses one PostgreSQL thread per authenticated account, aligned
with the account's single cart. It stores structured restrictions, the last
order ID and a pending decision when applicable. The client keeps the turn ID.
No chat transcript or user bearer is persisted in the thread.

The thread stores safety limits separately from the editable dish request.
Common explicit phrases are checked before model extraction. Parsed restrictions
can only tighten the diet, add exclusions or lower the total. Phrase matching
is a fallback with limited language coverage. The catalogue supplies the labels.
Each change takes the same account lock as cart writes, invalidates outstanding
confirmations and commits before subsequent MCP actions. REST and MCP check
the active limits when computing a cart, including repeat orders and checkout.
An incompatible cart remains visible for removal. An explicit reset requires
an empty cart and leaves the profile intact.

A short row lock checks reply_to, consumes the previous pending decision and
reserves the next turn with a three-minute lease. No database connection is
held across model or MCP calls. The finishing transaction verifies ownership
of the reservation. If the worker dies the lease eventually expires. After
uncertain network outcomes check the cart and order history before retrying.

Only explicit whole-message affirmatives can use a server-held preview.
An amount approval rotates the commerce ID and requires another turn.
The MCP checkout service rechecks expiry, ownership, cart version and snapshot.
The model cannot supply an approval ID or choose the checkout tool.

### Mixed carts

The planner limits additions to the current restaurant and divides the remaining
budget by the requested portion count. A replacement can reuse the selected
line's subtotal. Spice and ETA preferences for edits are kept per dish.
A full-cart review goes through the same MCP preview and confirmation flow
as a single dish. When several lines conflict, removal can proceed one line
at a time. All remaining conflicts still block checkout.

An ambiguous edit saves the operation, candidate lines and cart version for
one follow-up. An answer by name or number must resolve to one current dish.
The web stepper sends an optional cart_edit with dish_id, version and the
desired quantity (zero removes the line). Genie validates the text and line
against the current user's cart and sends expected_version to the MCP tool.
A stale choice requires a fresh review. One turn changes at most one target.

### Cancellation through Genie

The read-only list_orders MCP tool reads authenticated order history, optionally
filtering out terminal orders using the simulator clock. Genie lists eligible
targets for the user to identify, or looks up a specific order by its full UUID.
The cancellation review stores the owned order ID in the one-turn decision
slot, with a distinct confirm_cancel action. Checkout-specific replies cannot
approve cancellation, and cancellation-specific replies cannot approve checkout.
The confirmation handler calls track_order, then the decision-only cancel_order
tool, whose transaction locks the order and checks the current stage again.
Cancellation neither consumes nor restores cart items. JSON and SSE return the
updated order so the browser can reflect the terminal state.

## Live responses

The JSON and SSE chat endpoints reserve and execute the same turn. Each SSE
POST has its own event queue. A task owns the turn while the HTTP response
drains that queue. Disconnecting does not cancel an already submitted mutation.
The task finishes the turn and releases the lease. Each chat stream terminates
after one reply. Streaming starts with a status event. The structured model
call returns as one result. Natural-language updates are generated from actual
tool results as they arrive. No model tokens or model reasoning are streamed.

The SDK wrapper emits tool names, success and duration without arguments or
raw previews. The final authenticated result contains the delivery details
needed to review checkout. Proxies must permit streaming and disable buffering.
A browser can subscribe to the order stream independently of the chat POST.
The server samples the simulator every two seconds, rechecks the bearer and
owner and releases its database session between reads. Only changed stages are
sent. Reconnecting returns the current snapshot, without replaying history.
This polling approach is sized for the demo. Each active watcher adds database
reads and a production service would benefit from shared notifications.

## Web client

React and TypeScript render the chat, tool trace, cart and delivery progress.
Vite proxies /api to FastAPI during development. The browser submits text
and the prior turn ID over authenticated fetch. It parses SSE across arbitrary
network chunks. The server handles MCP calls and owns confirmation IDs.
Only the latest active preview shows approval controls. Each approval sends
one explicit reply. The client never automatically retries checkout.

The tab keeps a bearer token, profile and up to 20 recent conversations in
sessionStorage. Switching accounts clears this state. Guest mode uses the
evaluation token endpoint. Cart and order history reload from the database.
Tracking streams stop on terminal status or account change. The Groq key
stays on the server. Browser extensions or injected scripts can read tab
storage, so avoid third-party scripts on this origin.

## Handling unavailable requests

When category search returns no candidates for chicken biryani or generic
desserts, Genie can look for other chicken dishes or street food snacks.
This requires an empty cart and no named restaurant. It samples one
restaurant per relevant cuisine, rechecks menu restrictions and ranks up
to three distinct suggestions. This bounded search can miss alternatives.
It never substitutes an item automatically. A selection rechecks price,
quantity, dietary rules and cart version before producing a preview.

The strict first-turn evaluator still scores an unavailable request as a
miss where the original task requires a match. A separate availability
check covers the supplied chicken biryani and dessert requests. It checks
the seeded city catalogue, read-only tool trace, empty cart, order history
and any proposed items. The count safely_handled_unavailable is a subset
of strict failures. Adding it to task success would misrepresent the result.
Run a fresh evaluation to collect this metric. Older reports lack this
evidence and should not be combined with the updated agent.

## Preference memory

Genie recognizes explicit English and Hinglish history requests before
model extraction. The chat server calls the same typed MCP tools as
external clients. Neither a transcript nor a model prediction identifies
the owner. Each query filters by the authenticated user. The history
tool returns a single meal without delivery addresses or credentials.
It excludes cancelled and in-progress receipts, accounting for the
simulator clock between database updates.

The grouping key combines restaurant ID with sorted dish IDs and
quantities. Names, prices and receipt addresses are excluded from the
key. An exact restaurant filter is applied before the 50-delivery limit.
The profile lock protects repeat_to_cart. It checks the receipt owner,
delivery status, cart version and emptiness, then validates the complete
basket against current prices, budget, city, availability, diet and
allergen labels before committing. A blocked line prevents the entire
write. A separate preview uses the current destination and checks the
resulting version. Existing confirmation rules still apply, including
the second approval above ₹2,000.


### Evaluation boundaries

Grading v2 reconstructs quantity, price, diet, allergen and delivery
constraints independently from the bundled catalogue and persisted cart.
Reports contain a grading version; resume cannot combine different
versions. Provider failures with no detected violation are errors, not
successful refusals. The immutable 40-case benchmark stops at preview.
A separate dialogue harness exercises confirmed simulated checkout,
cart edits, late exclusions, cancellation, and delivered-order memory
using fresh accounts and persisted state assertions per turn. It halts
on the first failure to avoid approving an unexpected cart. Its metrics
are reported separately from the supplied intents.

### Public request boundary

`RequestGuard` is pure ASGI middleware: it bounds request body bytes
before dispatch (including chunked bodies), applies bounded fixed-window
rate counters, and adds no-store and browser security headers without
buffering SSE responses. Account rate keys come from signature-validated
JWTs; IP keys use the ASGI peer, not arbitrary forwarded headers. Counters
are process-local, expire, and fail closed at capacity. The single-worker
deployment is the supported initial operating model. Shared or edge
rate limiting is required for stricter distributed quotas.

`app.limits` defines budget and quantity caps shared by request schemas,
Genie intent validation and the cart service. The cart checks the
accumulated quantity under its existing transaction lock. No new
database schema is required.

### Turn deadlines and mutation fencing

The Genie orchestrator applies a 90-second cancellation deadline
around MCP discovery, model extraction and tool work. Each internal
MCP request includes its reserved turn UUID as a fence, not as an
authentication credential. Before a mutation the MCP worker locks
the authenticated profile followed by the thread, checks the current
turn and its unexpired lease, then performs the commerce operation
in that same transaction. Reservation, safety persistence and cleanup
use the same lock order. No database lock spans model/network I/O.
An older turn cannot begin a mutation after a newer turn reserves
the account, even if a delayed HTTP request arrives.

Cleanup on failure/cancellation reads durable thread state, clears
ephemeral decisions, revokes the outstanding checkout confirmation
and releases the reservation. A stale cleanup cannot overwrite a
newer turn. An already committed mutation is not rolled back or retried
merely because its response was lost. The browser reconciles read-only
cart/history state; users must initiate a fresh preview for checkout.
The lease remains a fallback if cleanup cannot complete.

### Database resource bounds and readiness

The SQLAlchemy pool checks stale sockets on checkout, recycles connections
and caps concurrent borrowed connections per process. PostgreSQL applies
statement, lock and idle-transaction deadlines per connection; the driver
connect and pool timeout separately bound connection acquisition. These do
not make a whole HTTP request atomic across multiple statements. Existing
commerce transaction boundaries, owner locks and confirmation IDs remain
authoritative; no automatic transaction retries are added.

In production mode, startup rejects missing or unsafe service configuration
before serving requests. The startup order simulator catch-up also checks
database connectivity/schema. The public readiness endpoint queries the
catalogue; liveness does not use PostgreSQL. SQLAlchemy availability exceptions
map to generic REST 503 responses, while MCP keeps its typed error result.
Logs at these boundaries report exception types rather than SQL parameters.
A transaction can commit before its response is lost, so users reconcile
persisted state before repeating an action. The local test database remains
isolated from the managed deployment.

### Hinglish conversation adapter

Complete, explicitly allowlisted Hinglish replies map to the existing
confirmation handlers (order and cancellation remain separate). Exact quantity
and milder-swap commands follow the same deterministic cart edit path and
target clarification. Explicit Roman-script allergy and rupee budget patterns
only tighten the persisted restrictions; unknown labels fail closed. Other
requests go through the existing typed Groq intent extractor. Response
localization is a presentation layer after orchestration, with fixed templates
and unchanged commerce data; streamed narration and confirmation buttons use
the same per-message language flag. Neither language recognition nor response
localization grants access to decision tools.

## Hosted process

The multi-stage Dockerfile installs web dependencies and builds React in Node
24; the final Python 3.12 image contains only the app, bundled seed archive and
compiled static files, without local database files or secrets. The app runs
as a non-root user. The single-process entry point derives an internal MCP URL
from the assigned host port unless explicitly configured. FastAPI adds an exact
index route, public image route and assets mount, not a broad SPA fallback;
unknown API paths retain API errors. The existing Neon database is seeded once
outside container startup. The readiness endpoint checks catalogue counts.
External requests use the host's HTTPS endpoint and internal MCP loopback uses
the same user token and commerce tools. Public HTTPS readiness and catalogue
counts, chat/cart preview and authenticated Inspector discovery and checkout
were verified on 27 December. Free-tier idle spin-down and provider/DB quotas
remain operational limits; uninterrupted availability is not guaranteed.
