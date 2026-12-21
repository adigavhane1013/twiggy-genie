# Twiggy Genie

India AI Open · AI Engineer Build · Phase 1

This checkpoint includes a PostgreSQL catalogue, account registration and login, profile lookup, and the evaluator token endpoint. Cart, checkout, MCP, Genie chat and intent evaluations are still pending.

## Run locally on Windows

Use 64-bit Python 3.12. Extract the ZIP and open PowerShell in the directory containing `dev.py`. No API key, Neon account or separate database installation is needed for local development.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe dev.py
```

On Linux or macOS use `python3.12 -m venv .venv` and replace the Windows interpreter path with `.venv/bin/python`. Run as a regular user.

Open [health](http://127.0.0.1:8000/health) and expect `{"restaurants":120,"dishes":3000,"cities":6}`. Explore [Swagger](http://127.0.0.1:8000/docs). Stop with Ctrl+C. The local launcher starts PostgreSQL on loopback port 55432, stores its files in the ignored .local directory and generates a new signing key at startup. Get a new token after a restart.

## Test an evaluator account

With the API running, open another PowerShell window.

```powershell
$base = "http://127.0.0.1:8000"
$body = '{"diet":"veg","allergens":["peanut"],"city":"Pune","budget":500}'
$account = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType "application/json" -Body $body
Invoke-RestMethod -Uri "$base/api/profile" -Headers @{Authorization = "Bearer $($account.token)"}
```

Expect the supplied Pune profile. Each call creates a new user. Tokens expire after 24 hours. The same bearer token is intended for the future MCP endpoint. The evaluator profile can omit an address. Signup requires an address.

## Run the integration tests

```powershell
.\.venv\Scripts\python.exe dev.py --test
```

The command creates a temporary PostgreSQL cluster on port 55433, seeds it, runs pytest, then removes that temporary database. Use this launcher for tests because the suite writes sample accounts and reimports the catalogue. These are backend tests only. End-to-end agent evaluations will be reported separately.

## Use a managed PostgreSQL database

Create a dedicated empty database. Copy `.env.example` to `.env` and configure the database URL and a secret generated locally with `python -c "import secrets; print(secrets.token_hex(32))"`. Keep both private. For a managed database, run these commands with your virtual environment's Python instead of dev.py.

```sh
python -m app.seed
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The seed command creates missing tables and updates matching catalogue IDs from the archive. It does not drop tables. Schema migrations and deployment are pending.

## Data

The original [organizer archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) includes 120 restaurants, 3,000 dishes and 40 evaluation intents. The importer checks the archive digest, IDs and menu counts. The data contains 430 dishes with spice level 0, including D0013. We preserve these values even though the dataset README lists 1–5.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the module boundaries.
