# Reconn Backend

FastAPI backend for bank-statement reconciliation. It accepts organization transaction reports and bank statements, matches records using source-specific rules, stores reconciliation results in PostgreSQL, and exposes APIs for reviewing jobs, matched/unmatched rows, manual settlements, and exports.

## What this service does

- Authenticates users with mobile number + password using HTTP-only JWT cookies.
- Accepts reconciliation uploads in two modes:
  - Separate reports: **Fund Request** + **VA Transaction** files.
  - Combined organization report (single file containing supported products).
- Accepts one or more bank statement files (up to 10 per request).
- Detects bank statement format automatically, with optional manual column mapping for a single custom bank statement.
- Runs reconciliation across supported source types:
  - `fund_request`
  - `va_transaction`
  - `payout`
  - `nxpayout`
  - `upi_payout`
- Creates a reconciliation job, returns a summary immediately, and persists detailed results in the background.
- Tracks job status (`PENDING` / `PROCESSING` / `SAVING` / `COMPLETED` / `FAILED`) and job history.
- Stores reconciliation summaries, per-record results, and unmatched bank rows.
- Supports company management and manual settlement workflows for unmatched bank transactions.
- Provides endpoints for reviewing matched/unmatched records, job history, and combined payout exports.

## Tech stack

- **Python** / **FastAPI**
- **PostgreSQL** with **SQLAlchemy 2.x** and **psycopg**
- **Alembic** for migrations
- **Pandas / OpenPyXL / xlrd** for CSV/XLSX ingestion
- **PyJWT** + **pwdlib (Argon2)** for auth
- **Uvicorn** ASGI server

## Project structure

```text
backend/
  alembic/                  # Migration config and versioned migrations
  app/
    adapters/               # Source/bank file adapters and bank profile detection
    api/
      router.py             # Top-level API router
      routers/
        reconciliation/     # Auth, reconcile, history, jobs, companies, settlements, exports, etc.
    core/                   # Settings, auth dependencies, security helpers
    database/               # SQLAlchemy base and DB session/engine
    db_models/              # ORM models (jobs, results, summaries, users, companies, settlements)
    matching/               # Reconciliation matching engine
    models/                 # Internal dataclasses for normalized transactions/results
    schemas/                # Pydantic request/response schemas
    services/               # Persistence, query, summaries, exports, settlements, cleanup/retention
    utils/                  # File reading, normalization, pagination, reference extraction
    cli.py                  # CLI utilities (report inspection)
    main.py                 # FastAPI app entrypoint
  config/                   # Bank/configuration assets
  tests/                    # Tests
  requirements.txt
  seed_user.py              # Simple script to create a user
  .env.example
```

## Reconciliation flow (high level)

1. Client uploads source report(s) and bank statement file(s) to `POST /api/reconcile`.
2. Files are parsed and normalized into canonical transaction records.
3. The matching engine runs source-specific rules:
   - **Fund Request (credit):** exact amount + flexible party-name match (sequential allocation by bank row order).
   - **VA Transaction (credit):** reference-based matching (exact/strong partial reference + amount checks) with ambiguity/duplicate handling.
   - **Payout / NXPayout / UPI Payout (debit):** reference/UTR-based matching with bank-specific rules (including CUB and NEXASOFT handling) and amount checks where applicable.
4. A reconciliation job and summary are created.
5. The API returns the job id and summary; detailed rows are persisted to the database in the background.
6. Clients poll job status and fetch matched/unmatched/history results via read APIs.

## Prerequisites

- Python 3.11+ (recommended)
- PostgreSQL database

## Setup

1. **Create and activate a virtual environment**

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**

   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment variables**

   Copy `.env.example` to `.env` and fill in values:

   ```env
   DB_HOST=localhost
   DB_PORT=5432
   DB_NAME=reconn
   DB_USER=postgres
   DB_PASSWORD=your_password

   ACCESS_TOKEN_SECRET_KEY=replace-with-a-strong-secret
   REFRESH_TOKEN_SECRET_KEY=replace-with-a-strong-secret

   ACCESS_TOKEN_EXPIRE_MINUTES=5
   REFRESH_TOKEN_EXPIRE_MINUTES=60

   COOKIE_SECURE=false
   COOKIE_SAMESITE=lax

   CLEANUP_SECRET=
   ```

   Notes:
   - `DB_*` variables are used by `app/database/connection.py`.
   - Auth/token settings are loaded by `app/core/config.py`.
   - `CLEANUP_SECRET` is used by internal cleanup/retention flows (if enabled in your deployment).

4. **Run database migrations**

   ```powershell
   alembic upgrade head
   ```

5. **(Optional) Seed a user**

   ```powershell
   python seed_user.py
   ```

   The script prompts for a mobile number and password and creates a `customer` user.

## Running the API

From the `backend` directory:

```powershell
uvicorn app.main:app --reload
```

Default local URL: `http://127.0.0.1:8000`

- OpenAPI docs: `http://127.0.0.1:8000/docs`
- Health check: `GET /api/health`

## API surface (summary)

All routes are mounted under `/api` (see `app/api/routers/reconciliation/`).

- **Auth**
  - `POST /api/auth/login`
  - `POST /api/auth/logout`
  - `POST /api/auth/refresh`
- **Reconciliation**
  - `POST /api/reconcile` (multipart upload; creates job + returns summary)
  - Job status and history endpoints
  - Result listing endpoints for fund request / VA / payout / nxpayout / upi-payout / bank transactions
- **Operations & data management**
  - Companies endpoints
  - Manual settlement endpoints
  - Combined payout export endpoint
  - Internal/cleanup endpoints (protected)

For the exact request/response shapes, use the FastAPI docs (`/docs`) or inspect the router modules.

## Upload notes

- `POST /api/reconcile` expects:
  - `bank_statement_file` (one or more files; max 10)
  - either `organization_report_file` **or** both `fund_request_file` and `va_transaction_file`
  - optional `transaction_type`: `all` | `debit` | `credit` (default: `all`)
  - optional `bank_mapping` (JSON string) for a **single** custom bank statement
- Supported uploads are tabular files handled by the project readers/adapters (CSV/XLSX/XLS depending on adapter support).

## CLI utility

Inspect source report files (Fund Request + VA Transaction) without running the API:

```powershell
python -m app.cli inspect-reports --fund "path\to\fund_request.xlsx" --va "path\to\va_transaction.xlsx"
```

The command prints a JSON inspection summary to stdout.

## Development notes

- Reconciliation persistence is retry-safe in batches and records job failures with classified failure codes/messages.
- On server startup, jobs left in `PROCESSING` / `SAVING` are marked as failed with a `SERVER_RESTARTED` code.
- CORS origins are currently configured in `app/main.py` (localhost Vite ports and the deployed dashboard origin).

## Tests

Tests live under `backend/tests/`. Run them from the `backend` directory (with the virtual environment activated):

```powershell
pytest
```
