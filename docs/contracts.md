# Screwceus contracts

How the four pieces talk to each other. Each piece owns its side of these contracts. Change this file in the same commit as any change to a contract.

```
Overlay (Swift) ──HTTP──► screwceus-local daemon :47820 ──HTTP──► Fusion add-in bridge :47821
                                   │   └──MCP /mcp ◄── Claude Code / Desktop (subscription)
                                   └──HTTPS + PAT──► Screwceus API (FastAPI, Neon Postgres, Clerk orgs)
```

The shared Python package `screwceus_fasteners` (in `packages/fasteners`) defines these types:
- `FastenerSpec`, `Intent` (`AddOp`, `SetOp`, `RemoveOp`, `ClearOp`, `UndoOp`)
- `HoleGroup`, `Fingerprint`

Their JSON form, from pydantic `model_dump(mode="json")`, is the wire format everywhere below. Mirror it exactly in Swift and in the Fusion add-in.

```jsonc
FastenerSpec = {"kind": "screw"|"nut"|"washer"|"insert"|"standoff", "thread": "M3", "length_mm": 12.0|null, "head": "socket"|"button"|"flat"|"pan"|"hex"|null}
Intent       = {"op": "add", "items": [{"spec": FastenerSpec, "quantity": 3}]}
             | {"op": "set", "items": [{"spec": FastenerSpec, "quantity": 2}]}      // 0 removes the line
             | {"op": "remove", "specs": [FastenerSpec]}
             | {"op": "clear"} | {"op": "undo"}
HoleGroup    = {"diameter_mm": 3.4, "count": 3}
Fingerprint  = {"bbox_mm": [5.0, 20.0, 40.0], "volume_mm3": 3500.0, "area_mm2": 2200.0, "face_count": 18, "holes": [HoleGroup]}
```

## Local files

Every local file lives in `~/Library/Application Support/Screwceus/`. Create the directory with mode 0700 and each file with mode 0600.

| File | Writer | Content |
|---|---|---|
| `bridge.key` | Fusion add-in (created on start if missing) | 32 hex chars |
| `daemon.key` | daemon (created on start if missing) | 32 hex chars |
| `config.json` | daemon | `{"api_base_url": "http://localhost:8000"}` (default) |
| `outbox.sqlite3` | daemon | queued commands |
| `token` | daemon, fallback only | PAT; the primary store is Keychain service `com.screwceus.local`, account `api-token` |

## 1. Fusion bridge API (the add-in, `127.0.0.1:47821`)

- **Binding:** the server listens on 127.0.0.1 only.
- **Auth:** every route except `/v1/health` requires `X-Bridge-Key: <bridge.key>`. A missing or bad key returns `401`.
- **Headers:** responses are JSON and never carry CORS headers.
- **Threading:** all Fusion API work runs on Fusion's main thread through a custom event. The HTTP thread waits up to 2 s (8 s for `/v1/scan`), then returns `503 {"error": "main_thread_busy"}`.
- **Errors:** JSON `{"error": code, "detail"?: text}`. The codes beyond those listed per route are `bad_request` (400), `unknown_route` (404), `method_not_allowed` (405), `too_large` (413) and `internal` (500).
- **Tokens:** an `entityToken` string can change between calls for the same body. Never compare tokens to tell bodies apart; the anchor is the identity.

```jsonc
DocumentInfo = {"cad_system": "fusion",
                "document_id": "urn:adsk.wipprod:dm.lineage:..." | null,   // dataFile.id; null while unsaved
                "name": "Drone Frame v14",
                "timeline_at_end": true}                                   // true for direct-modeling designs
BodyFacts = {"token": "<BRepBody.entityToken>",   // transient handle for this session; only for /v1/tag
             "anchor": "uuid" | null,             // body attribute group "screwceus", name "anchor"
             "name": "Body1", "component_name": "Left motor bracket", "component_id": "<Component.id>",
             "instance_count": 2,                 // occurrences of the owning component (all levels); 1 for root bodies
             "external": false,                   // owned by an externally referenced (xref) component: read-only
             "fingerprint": Fingerprint}          // mm units; holes grouped per HoleGroup rules below
```

| Route | Response |
|---|---|
| `GET /v1/health` | `{"ok": true, "addin_version": "0.1.0"}` (no key needed) |
| `GET /v1/selection` | `{"document": DocumentInfo\|null, "selected": [BodyFacts]}`. Each selected body also carries `anchor_shared: bool`, true when another live body in the design carries the same anchor (found with `findAttributes`, no scan). Each selected face, edge, body or occurrence becomes its solid bodies, deduped by body, at most 16. |
| `GET /v1/scan` | `{"document": DocumentInfo\|null, "bodies": [BodyFacts], "complete": bool}`. Lists every solid body of every component definition in the active design once. `complete` is true only when the document is saved, `timeline_at_end` is true, and every body was read without error. |
| `POST /v1/tag` `{"token", "anchor"}` | `{"ok": true, "body": BodyFacts}`. If another body in the design already carries that anchor, the anchor moves (the old body's attribute is removed). Errors: `404 {"error": "not_found"}`, `409 {"error": "external"}`, `409 {"error": "no_design"}`. |

**Hole rules:**
1. A hole is a cylindrical face whose surface normal points toward its axis (concave). When the face's circle or arc edges show how far it wraps around its axis, it must wrap at least 270°; this excludes fillets and slot ends. A face whose wrap can't be measured still counts.
2. Coaxial cylindrical faces count as one hole, at the smallest diameter. This covers counterbores and split faces.
3. Holes are grouped by diameter rounded to 0.05 mm.
4. Fusion's internal length unit is cm. Convert to mm (×10, area ×100, volume ×1000).

**Events:** on `documentSaved` and `documentActivated`, the add-in calls `POST http://127.0.0.1:47820/internal/hint` with `{"event": "saved"|"activated"}` and `X-Daemon-Key`. It does this fire-and-forget, on a background thread, and ignores every failure.

## 2. Screwceus API (backend, `/v1`)

**Auth.** Send `Authorization: Bearer <token>`. The token is either:
- a Clerk session JWT, verified with JWKS. It must name an active organization, from the v2 claim `o.id` or the v1 claim `org_id`; otherwise the API returns `403`.
- a personal access token, `scw_pat_<base32>`. Only its sha256 hash is stored, and it is bound to one user and one org.

Every row is scoped to the caller's `organization_id`.

```jsonc
DocumentRef = {"cad_system": "fusion", "document_id": "...", "name": "Drone Frame v14"}
BodyIn      = {"anchor": "uuid", "name": "Body1", "component_name": "Left motor bracket", "instance_count": 1, "fingerprint": Fingerprint}
LineOut     = {"spec_key": "screw:M3:L12:-", "spec": FastenerSpec, "label": "M3×12 screw", "quantity": 3,
               "basis_holes": [HoleGroup] | null, "updated_at": "iso"}
BodyOut     = {"anchor", "name", "component_name", "status": "live"|"missing"|"retired", "instance_count",
               "fingerprint": Fingerprint|null, "lines": [LineOut], "last_seen_at": "iso"|null}
ProjectOut  = {"id": 1, "name": "Drone Frame v14"}
CommandResult = {"capture_id", "status": "applied"|"undone"|"noop", "summary": "Left motor bracket: +3 M3×12 screw",
                 "body": BodyOut|null, "undone_capture_id": "uuid"|null}
```

| Route | Behavior |
|---|---|
| `GET /healthz` | `{"ok": true}`, no auth |
| `GET /v1/me` | `{"user_id", "organization_id", "auth": "clerk"\|"pat"}` |
| `POST /v1/documents/resolve` `DocumentRef` | `{"project": ProjectOut, "created": bool}`. On first sight it creates a project named after the document plus a binding `(org, cad_system, document_id) → project`. |
| `GET /v1/documents/{cad_system}/{document_id}/bodies` | `{"project": ProjectOut\|null, "bodies": [BodyOut]}`: the non-retired bodies owned by that document. The document id is URL-encoded. |
| `POST /v1/commands` `CommandIn` | `CommandResult` (see below) |
| `POST /v1/captures/{capture_id}/undo` | `CommandResult`. Undoes that capture. Idempotent. |
| `POST /v1/reconcile` `ReconcileIn` | `{"bodies": [BodyOut], "marked_missing": [anchor], "revived": [anchor]}` |
| `POST /v1/bodies/copy` `{"document": DocumentRef, "from_anchor", "to": BodyIn}` | `BodyOut`. Copies the source's lines, basis included, onto a new tracked body with status `missing`; the next reconcile that sees `to.anchor` in CAD makes it `live`, so a copy whose tag never lands never counts. `409` if `to.anchor` is already tracked. |
| `POST /v1/bodies/{anchor}/retire` / `/restore` | `BodyOut` (status `retired` / `live`) |
| `GET /v1/projects` | `[ProjectOut]` |
| `GET /v1/projects/{id}/bom` | `{"project": ProjectOut, "lines": [BomLine]}` |
| `POST /v1/device/code` `{"client_name"}` | `{"device_code", "user_code": "ABCD-EFGH", "verification_uri", "verification_uri_complete", "expires_in": 600, "interval": 2}`. No auth. |
| `GET /connect?code=` | HTML page: Clerk sign-in, then pick the active org, then **Approve** posts to `/v1/device/approve`. |
| `POST /v1/device/approve` `{"user_code"}` | Clerk JWT only. Binds the code to the user and org. |
| `POST /v1/device/token` `{"device_code"}` | `200 {"access_token": "scw_pat_…", "token_type": "bearer"}` once. Otherwise `400` with one of: `{"error": "authorization_pending"}`, `"expired_token"`, `"invalid_grant"`. |
| `GET /v1/tokens`, `DELETE /v1/tokens/{id}` | List or revoke your own tokens |

**`POST /v1/commands`**

`CommandIn = {"capture_id": "uuid", "document": DocumentRef, "body": BodyIn|null, "text": "add 3 m3x12", "intent": Intent, "holes": [HoleGroup]}`

**Idempotency**
- A repeated `capture_id` returns the stored `CommandResult` and changes nothing.
- A repeated id whose `intent` or `body.anchor` differs returns `409`.

**Body upsert**
- The body is upserted by `(org, anchor)`.
- On every command it updates `name`, `component_name`, `instance_count` and `fingerprint`, sets `status = live`, and sets `last_seen_at = now`.
- If the anchor is tracked under a different document, the API returns `409`.
- `body` is required for every op except `undo`. An `add` or `set` with a null quantity is rejected with `422`.

| Op | Effect |
|---|---|
| `add` | The line quantity goes up by n. The line is created if missing, with `basis_holes = holes`. |
| `set` | The quantity becomes n, and `basis_holes` is set to `holes`. 0 deletes the line. |
| `remove` | Deletes the matching lines. A spec with no matching line is a no-op. |
| `clear` | Deletes every line on the body. |
| `undo` | Reverses this user's latest applied, not-undone capture in the document's project, then marks it undone. Status is `undone`, or `noop` when there is nothing to undo. |

Undo applies the inverse of each recorded delta and clamps at 0; a line that reaches 0 is deleted. Recorded effects are `{spec_key, spec, delta, basis_before}`.

The capture row and the ledger changes commit in the same transaction.

**`POST /v1/reconcile`**

`ReconcileIn = {"document": DocumentRef, "complete": bool, "bodies": [BodyIn]}`. `bodies` is the tagged bodies currently present, one per anchor.

1. Present anchors that are tracked for this document get their facts and `last_seen_at` updated. Any that were `missing` become `live`; these are the "revived" anchors.
2. Present anchors that are not tracked are ignored. Rows are only created by commands or copy.
3. Only if `complete` is true: this document's tracked `live` bodies that are absent become `missing`.
4. `retired` bodies are never changed.

**BOM**

`BomLine = {"spec_key", "label", "spec", "total", "by_body": [{"anchor", "name", "quantity", "instance_count", "subtotal"}]}`

- Only `live` bodies count. `subtotal = quantity × instance_count`, and `total = Σ subtotal`.
- `missing` and `retired` bodies are excluded, so they drop out of totals right away.

## 3. Daemon overlay API (`127.0.0.1:47820`)

- **Auth:** every route except `/healthz` requires `X-Daemon-Key: <daemon.key>`, otherwise `401`.
- **Headers:** no CORS headers.
- **Errors:** non-2xx responses are JSON `{"detail": text}`.
- **Bodies:** `POST` routes without listed fields take `{}`.
- **MCP:** served at `/mcp` (Streamable HTTP), with the same key header.

```jsonc
OverlayContext = {
  "service": {"backend": "ok"|"offline"|"unauthenticated", "fusion": "ok"|"unavailable"|"busy", "pending_writes": 0},
  "document": DocumentInfo|null,
  "project": ProjectOut|null,
  "selection": {"kind": "none"|"body"|"multiple"|"external", "body": SelectedBody|null},
  "issues": [Issue],
  "bom": [{"spec_key", "label", "total"}]                  // project totals, live bodies only
}
SelectedBody = {"token", "anchor": "uuid"|null, "name", "component_name", "instance_count", "holes": [HoleGroup],
                "status": "live"|"missing"|"retired"|"untracked",
                "lines": [{"spec_key", "label", "quantity", "instance_count", "total",
                           "drift": "holes 3×Ø3.4 → 2×Ø3.4"|null,
                           "drift_fix": {"label": "set to 2", "intent": Intent}|null}]}
Issue = {"id": "missing:<anchor>", "kind": "missing"|"duplicate"|"similar", "message": "Bracket is gone — 'Bracket (1)' looks identical",
         "anchor": "uuid"|null,
         "actions": [{"action": "relink"|"copy"|"fresh"|"retire"|"dismiss", "label": "Relink to Bracket (1)", "token": "..."|null}]}
Preview = {"ok": bool, "source": "grammar"|"claude"|null, "intent": Intent|null, "summary": "+3 M3×12 screw"|null,
           "warnings": [{"code", "message"}], "suggestion": {"label": "did you mean M3×12?", "intent": Intent, "summary"}|null,
           "error": "didn't understand 'fancy'"|null, "can_ask_claude": bool}
ActionResult = {"ok": bool, "message": "Left motor bracket: +3 M3×12 screw", "pending": bool, "context": OverlayContext}
// ActionResult.context is the cached context: an action never waits on a scan, so a slow design can't time
// out a write that already applied. A background refresh follows; the overlay's 2 s poll picks it up.
```

| Route | Behavior |
|---|---|
| `GET /healthz` | `{"ok": true}` |
| `GET /overlay/context?cached=1` | `OverlayContext`. With `cached=1`, returns the last context for the active document instantly when one exists. Otherwise it reads the bridge, reconciles (throttled to once every 3 s, plus on hints) and queries the backend. When the backend is offline, it falls back to the last cached document state. |
| `POST /overlay/preview` `{"text"}` | `Preview`. Grammar parse, then `resolve_quantities` and `check` against the selected body's holes. Never calls Claude, and is safe to call on every keystroke. |
| `POST /overlay/ask-claude` `{"text"}` | `Preview` from `claude -p`, with source `claude`. Runs only when explicitly requested. |
| `POST /overlay/commit` `{"text", "intent", "anchor"?}` | `ActionResult`. Re-reads the selection, which must be exactly one non-external body in a saved document. It refuses a body with `anchor_shared` (resolve the `duplicate` issue first), and, when `anchor` is given (drift fixes send it), a body that no longer carries that anchor. Quantities the text didn't state are recounted from the current body's holes. If the body has no anchor, the daemon mints a uuid4 and tags it through the bridge. Then it sends `POST /v1/commands` with a fresh `capture_id`. If the backend is unreachable, it queues the command in the outbox and returns `pending: true`. A queued command replays only under the sign-in that queued it. |
| `POST /overlay/undo` | `ActionResult`. Sends an `undo` command. |
| `POST /overlay/issue` `{"issue_id", "action", "token"}` | `ActionResult`. Runs one issue action; see the reconcile rules below. |
| `GET /overlay/bom` | `{"project": ProjectOut, "lines": [BomLine]}` |
| `POST /overlay/login` | `{"verification_uri_complete", "user_code"}`. Starts the device flow and polls for the token in the background. |
| `POST /internal/hint` `{"event"}` | `204`. Schedules a reconcile. |

**Reconcile and issues** (daemon side)

The daemon runs the bridge `scan`, then sends one body per anchor to `/v1/reconcile` along with `complete`. It then derives three kinds of issue:

**`missing`.** A tracked body is `missing` and has lines.
- Candidates are the untagged, non-external bodies whose fingerprint `is_match` the tracked body's stored fingerprint.
- Actions: `relink` for each candidate (tag the candidate with the old anchor, then reconcile again), plus `retire`.

**`duplicate`.** One anchor sits on two or more bodies.
- For each body there are two actions, both of which first tag that body with a fresh anchor:
  - `copy` copies the fasteners over with `/v1/bodies/copy`.
  - `fresh` leaves the new body with no fasteners.

**`similar`.** An untagged body matches a `live` tracked body that has lines, and is not already a `missing` candidate.
- Actions: `copy` (copy from the tracked body under a fresh anchor, then tag the body with it) and `dismiss`.
- At most 5 of these are shown.

**Copy order.** `copy` creates the backend row first and tags the body second. The row starts `missing`, so a tag that fails after the row exists leaves an inert row that never counts toward totals. The reverse order would leave a tagged body with no row, which no issue can recover.

**Relink guard.** `relink` runs only against a fresh, complete scan of the same document in which the old anchor is absent and the candidate is still untagged.

Dismissed issue ids are kept in daemon memory.

**Drift on a line.** `hole_drift(line.basis_holes, current holes)` gives the change. If `fitting_hole_count(spec, current holes)` is a number n > 0 that differs from the line's quantity, `drift_fix` is a `set` to n.

**MCP tools** (they call the same core functions):

| Tool | What it does |
|---|---|
| `get_context()` | The current context |
| `preview_command(text)` | Preview without committing |
| `apply_command(text)` | Grammar only. On a parse failure it returns the error, so Claude can rephrase into the grammar. |
| `undo()` | Undoes the last change |
| `get_bom()` | Project totals |
| `list_issues()` | Current issues |
| `resolve_issue(issue_id, action, token=None)` | Runs one issue action |

**Claude fallback** (`ask-claude`)

```
claude -p --model haiku --output-format json --json-schema <Intent JSON schema> --tools "" \
  --strict-mcp-config --no-session-persistence "<prompt with text + selected holes>"
```

- It runs with `ANTHROPIC_API_KEY` removed from the environment, so the Claude subscription login is used.
- It times out after 60 s.
- The CLI passes `--json-schema` to the API as a tool input schema, so the schema must be an object. It is `{"type": "object", "properties": {"intent": <Intent schema>}, "required": ["intent"]}`.
- The daemon reads `structured_output.intent` from the result and validates it as an `Intent`.
