# Twiggy architecture

## Current request flow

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

## Next components

The commerce service will enforce diet, allergens, budget, restaurant availability and order confirmation for all clients. The remote MCP endpoint will expose that service to Genie and external clients. Genie will connect through MCP and require explicit approval before placement. The token endpoint alone does not provide MCP support.

Before public deployment, add request limits for account creation and login, configure persistent secrets, and test user isolation on cart and order operations.
