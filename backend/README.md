# Screwceus API

FastAPI service for the org-scoped fastener ledger. It stores projects, tracked bodies, fastener
lines and captures in Postgres (Neon in production) and authenticates callers with Clerk session
JWTs or Screwceus personal access tokens. The HTTP contract is section 2 of
[`docs/contracts.md`](../docs/contracts.md).

```
src/screwceus_api/
  main.py     routes (thin)            ledger.py  all ledger rules (commands, undo, reconcile, copy, BOM)
  auth.py     Clerk JWT + PAT → Context device.py  device flow + /connect page
  models.py   tables                   schemas.py wire models
  config.py   settings                 admin.py   screwceus-admin CLI
```

## Setup

Run everything from the repo root (it is the uv workspace root).

```sh
uv sync --all-packages
cp backend/.env.example backend/.env   # then fill in the values
```

`backend/.env` keys:

| Key | Notes |
|---|---|
| `DATABASE_URL` | Neon connection string, e.g. `postgresql://USER:PASSWORD@ep-xxx.us-east-2.aws.neon.tech/neondb?sslmode=require`. `postgres://` and `postgresql://` are rewritten to `postgresql+psycopg://`; query params are kept. Defaults to a local SQLite file when unset. |
| `CLERK_ISSUER` | Your Clerk Frontend API URL, e.g. `https://your-app.clerk.accounts.dev`. Checked against the JWT `iss`. |
| `CLERK_JWKS_URL` | Optional; defaults to `$CLERK_ISSUER/.well-known/jwks.json`. |
| `CLERK_AUDIENCE` | Optional; `aud` is verified only when set. |
| `CLERK_PUBLISHABLE_KEY` | `pk_test_…` / `pk_live_…`. Needed by `GET /connect`; without it the page explains that sign-in is not configured. |
| `PUBLIC_BASE_URL` | Base URL browsers use to reach the API (device-flow links). Default `http://localhost:8000`. |

Unknown keys in `.env` are ignored.

Create or upgrade the schema, then run the server:

```sh
uv run alembic -c backend/alembic.ini upgrade head
uv run uvicorn screwceus_api.main:app --reload --port 8000
```

The API shares its Neon database with tables from an older app. It only owns `ledger_project`,
`document_binding`, `tracked_body`, `fastener_line`, `capture`, `api_token` and `device_code`,
records its migration state in `screwceus_alembic_version`, and Alembic autogenerate ignores every
other table.

## Clerk

1. In the Clerk dashboard, enable **Organizations**. Every API call needs an active organization:
   a Clerk session token without one (`o.id` in v2 tokens, `org_id` in v1) gets `403 {"detail": "select an organization"}`.
2. Copy the **Frontend API URL** into `CLERK_ISSUER` (the JWKS lives at `<issuer>/.well-known/jwks.json`)
   and the **publishable key** into `CLERK_PUBLISHABLE_KEY`.
3. Add your `PUBLIC_BASE_URL` origin to the instance's allowed origins if Clerk asks for it.

The daemon signs in with the device flow: it calls `POST /v1/device/code`, opens
`/connect?code=ABCD-EFGH`, and polls `POST /v1/device/token`. The `/connect` page signs the user in
with Clerk, makes them pick an organization and posts the approval with their session token. The
resulting PAT is bound to that user and organization.

## Admin CLI

`screwceus-admin` works directly against `DATABASE_URL`. It is the way to get a token for local
development without Clerk.

```sh
uv run screwceus-admin issue-token --user-id user_dev --org-id org_dev [--name laptop]   # prints scw_pat_…
uv run screwceus-admin list-tokens
uv run screwceus-admin revoke-token 3
```

## Tests

```sh
uv run pytest backend/tests            # in-memory SQLite
```

To run the same suite on Postgres, point `TEST_DATABASE_URL` at a throwaway database. The fixtures
run `alembic upgrade head` on it and empty the Screwceus tables before every test, so never use a
database you care about:

```sh
docker run --rm -d --name screwceus-pg-test -p 55432:5432 -e POSTGRES_PASSWORD=pg postgres:17
TEST_DATABASE_URL=postgresql://postgres:pg@localhost:55432/postgres uv run pytest backend/tests
docker stop screwceus-pg-test
```
