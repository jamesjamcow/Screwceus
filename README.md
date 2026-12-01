# Screwceus

Screwceus keeps a hands-off fastener ledger while you model in CAD. Select a body in Fusion, double-tap ⌘, and type `add 3 m3x12 screws`. Screwceus records the fasteners against that body and keeps the project totals current as bodies are edited, copied, mirrored or deleted. The model is never uploaded: only a few numbers per body are sent (size, volume, face count, hole sizes).

```
Overlay (Swift, double-tap ⌘) ──► screwceus-local daemon :47820 ──► Fusion add-in :47821 (selection, body tags)
                                        │   └── MCP /mcp ◄── Claude Code / Claude Desktop (your subscription)
                                        └──► Screwceus API (FastAPI + SQLModel, Neon Postgres, Clerk orgs)
```

| Folder | What it is |
|---|---|
| [`packages/fasteners`](packages/fasteners) | Shared Python domain package: fastener specs and their keys, the command grammar, sanity checks ("12 cm" screws, threads that don't fit the holes) and body fingerprints |
| [`backend`](backend) | The API and source of truth. Org-scoped ledger, idempotent commands with undo, reconcile, BOM, Clerk and personal-token auth, device login |
| [`daemon`](daemon) | Background service on your Mac. Overlay API, MCP server, offline outbox, reconcile and issue detection, Claude fallback through `claude -p` |
| [`fusion-addin`](fusion-addin) | Fusion 360 add-in. Localhost bridge for the selection and scans; writes a persistent `screwceus/anchor` attribute on bodies |
| [`overlay`](overlay) | Native macOS menu-bar app with a floating, non-activating panel |
| [`docs/contracts.md`](docs/contracts.md) | The wire contracts between the pieces |

## How bodies stay linked

- **Tagging:** the first fastener logged on a body tags it inside the CAD file with an anchor UUID, and the ledger keys every line to that anchor.
- **Drift:** each line stores the hole layout it was logged against. When the holes change, the overlay offers a one-key fix, for example "holes 3×Ø3.4 → 2×Ø3.4, set to 2".
- **Missing bodies:** when a tagged body disappears, it drops out of totals right away but keeps its history. If an untagged body with the same fingerprint exists (for example after a copy-paste-delete), the overlay offers to relink it.
- **Duplicates and copies:** a body that shares an anchor with another, or looks identical to a tracked one (a copy or mirror), gets a one-click "copy fasteners" offer.
- **Totals:** the quantity is per body, and totals multiply by how many times the component is used in the assembly.

## Quick start (local)

```bash
uv sync --all-packages
cp backend/.env.example backend/.env      # Neon DATABASE_URL, Clerk keys
uv run alembic -c backend/alembic.ini upgrade head
uv run uvicorn screwceus_api.main:app --port 8000 &
uv run screwceus-local login               # browser sign-in through Clerk, stores a token in Keychain
uv run screwceus-local serve               # or: uv run screwceus-local install-agent
./fusion-addin/install.sh                  # then enable ScrewceusBridge in Fusion → Scripts and Add-Ins
./overlay/scripts/bundle.sh && open overlay/build/Screwceus.app
```

The README in each folder has the details. To run the tests, use `uv run pytest packages backend/tests daemon/tests fusion-addin/tests` and `cd overlay && swift run OverlayCoreChecks`.

The previous web app (projects, 3D model upload and labeling) was removed in #17. Its last state is preserved in git history.
