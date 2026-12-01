# Screwceus bridge (Fusion add-in)

The bridge runs inside Autodesk Fusion. It serves a small HTTP API on `127.0.0.1:47821` that the local
Screwceus daemon reads:

- the current selection,
- a scan of every solid body with a few facts (no geometry leaves the machine),
- a persistent anchor on each body: body attribute group `screwceus`, name `anchor`.

It also sends the daemon a hint whenever a document is saved or activated. The contract it implements is
section 1 of [`docs/contracts.md`](../docs/contracts.md).

## Layout

```
fusion-addin/
  ScrewceusBridge/                 the add-in folder (the folder name must match the .py and .manifest names)
    ScrewceusBridge.py             Fusion entry points run(context) / stop(context)
    ScrewceusBridge.manifest
    bridge/
      addin.py                     lifecycle: key file, custom event, HTTP server, document events   [adsk]
      fusion_facts.py              selection / scan / tag, run on the main thread                    [adsk]
      dispatcher.py                HTTP thread -> custom event -> main thread, with a 2 s wait          pure
      server.py                    ThreadingHTTPServer, routing, auth, validation, error mapping        pure
      holes.py                     concave test, coaxial grouping, 0.05 mm diameter groups              pure
      facts.py                     Fingerprint / BodyFacts / DocumentInfo JSON from raw cm numbers      pure
      keys.py                      bridge.key / daemon.key handling (0700 dir, 0600 files)               pure
      hints.py                     fire-and-forget POST to the daemon's /internal/hint                  pure
      logsetup.py, config.py, errors.py
  tests/                           pytest; fake_adsk.py stands in for Fusion in test_bridge_fusion_facts.py
  install.sh
```

The add-in uses only the standard library, because Fusion's embedded Python can't import the
`screwceus_fasteners` package. `facts.py` copies that package's JSON shapes by hand, and a test checks the
copy against the pydantic model. The code is written to Python 3.12 syntax. Fusion has shipped Python 3.14
since January 2026, and the dev venv runs 3.14 too.

## Install

```sh
fusion-addin/install.sh              # symlink into Fusion's AddIns folder
fusion-addin/install.sh --uninstall  # remove the symlink
```

The script links the add-in to `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ScrewceusBridge`,
one of Fusion's default add-in folders. To use a different folder, set `FUSION_ADDINS_DIR`. The script won't
overwrite a real (non-symlink) folder that is already there.

## Enable in Fusion

1. **Utilities → Add-Ins → Scripts and Add-Ins** (or press Shift+S).
2. On the **Add-Ins** tab, select **ScrewceusBridge** and click **Run**.
3. Tick **Run on Startup**. The manifest already sets `runOnStartup: true`.

The bridge writes its log to `~/Library/Application Support/Screwceus/bridge.log`. The file is capped at 1 MB,
with 2 backups. Startup problems, such as port 47821 already being in use, show up there and never as Fusion
dialogs.

When you change the code, stop and run the add-in again from the same dialog. If a change doesn't seem to
take effect, restart Fusion, because the embedded interpreter can keep old submodules loaded.

## Smoke test with curl

```sh
KEY=$(cat ~/Library/Application\ Support/Screwceus/bridge.key)
B=http://127.0.0.1:47821

curl -s $B/v1/health                                   # {"ok":true,"addin_version":"0.1.0"}, no key
curl -s -o /dev/null -w '%{http_code}\n' $B/v1/scan    # 401 without the key

# Select a body, face, edge or component in Fusion first:
curl -s -H "X-Bridge-Key: $KEY" $B/v1/selection | python3 -m json.tool
curl -s -H "X-Bridge-Key: $KEY" $B/v1/scan | python3 -m json.tool

# Tag the first selected body:
TOKEN=$(curl -s -H "X-Bridge-Key: $KEY" $B/v1/selection | python3 -c 'import json,sys; print(json.load(sys.stdin)["selected"][0]["token"])')
curl -s -H "X-Bridge-Key: $KEY" -H 'Content-Type: application/json' \
  -d "{\"token\": \"$TOKEN\", \"anchor\": \"$(uuidgen | tr A-Z a-z)\"}" $B/v1/tag | python3 -m json.tool
```

These are the expected error shapes:

| Status | Body | Meaning |
|---|---|---|
| `401` | `{"error":"unauthorized"}` | The key is missing or wrong |
| `404` | `{"error":"not_found"}` | `/v1/tag` got a stale token or one that isn't a body |
| `409` | `{"error":"external"}` | The body belongs to an xref component |
| `409` | `{"error":"no_design"}` | No design is active |
| `503` | `{"error":"main_thread_busy"}` | Fusion didn't run the request within 2 s, for example during a modal dialog or a very large first scan |
| `400` | `{"error":"bad_request","detail":...}` | The request body is malformed. The anchor must be a UUID. |

## How it works

- **Threading.** The HTTP server runs on a daemon thread. Each request registers a pending id, fires the
  custom event `com.screwceus.bridge.dispatch` (`app.fireCustomEvent`), and waits up to 2 s. Fusion calls
  the handler on its main thread, which runs the operation and stores the result. A request that is still
  queued when the wait times out never runs. One that is already running finishes, but its result is
  dropped.
- **Native bodies.** Selections of faces, edges, vertices, bodies and occurrences all resolve to the
  component definition's body (`nativeObject`). The anchor attribute therefore lives on the definition, and
  every instance shares it. Selecting an occurrence includes the bodies of its nested components. Results
  are deduped and capped at 16 bodies.
- **Instance count.** This is the number of occurrences of the owning component at every level, counted
  from `rootComponent.allOccurrences` (scan) or `allOccurrencesByComponent` (selection and tag). Bodies of the
  root component count 1.
- **External.** A component is external when any occurrence path to it passes through an occurrence with
  `isReferencedComponent`. Components nested inside an xref are therefore read-only too.
- **Holes.** A hole needs four things:
  - a cylindrical face,
  - whose `face.evaluator` normal at `pointOnFace` points toward the axis,
  - with coaxial faces merged at the smallest diameter,
  - and diameters grouped to 0.05 mm.

  One extra rule isn't in the contract yet. When the face's circular edges show how far it wraps around its
  axis, a hole must wrap at least 270°. This keeps concave fillets (90°) and slot ends (180°) out. When the
  edges can't show the wrap, the face counts as a hole.
- **Hole cache.** Hole extraction walks every face, so it is cached per body. The cache key is the component
  id, body name, face count, volume, area and bounding box. A first scan that overruns 2 s still fills the
  cache, so the next scan returns in time.
- **Complete scan.** `complete` is true only when the document has a `dataFile`, the timeline marker is at
  the end (always true for direct-modeling designs), and every body was read without error.

## Tests

```sh
cd /Users/jamescow/Desktop/Software/Screwceus
uv run pytest fusion-addin/tests
uv run ruff check fusion-addin
```

`test_bridge_fusion_facts.py` drives selection, scan and tag against `tests/fake_adsk.py`. That file models
only the API members the add-in uses, so it checks the add-in's logic but not Fusion's own behaviour. The
checklist below covers what only a real Fusion session can show.

## Manual verification checklist (inside Fusion)

Run the curl commands above after each step.

- [ ] **Startup.** `health` answers after Fusion launches with Run on Startup ticked. `bridge.key` is 0600 and
      its folder is 0700. `bridge.log` shows "listening".
- [ ] **Stop and run.** Stopping the add-in frees port 47821, and running it again works without restarting
      Fusion. Fusion stays responsive during a pending request.
- [ ] **Hole normals.** On a plate with a through hole, a counterbored hole, a boss and an inside fillet, the
      result is 1 group per diameter, the counterbore counts once at the small Ø, and the boss and fillet don't
      count. This confirms that `face.evaluator` normals point out of the material, toward the axis inside a
      hole.
- [ ] **Split face.** Split a body through a hole's axis, or split the hole face. Each resulting body still
      reports the hole correctly. Check what happens to the anchor: the attribute stays on the "primary"
      piece. Expect a `duplicate` or `missing` issue in the daemon if Fusion copies it.
- [ ] **Copy and paste.** Copy/paste a body, and Paste New a component. Does the pasted body carry the
      `screwceus/anchor` attribute? If it does, the daemon should report a `duplicate`. Record the result.
- [ ] **Mirror.** Mirror a tagged body. Record whether the mirrored body copies the attribute. Its
      fingerprint should `is_match` the original.
- [ ] **Unsaved document.** In a new, unsaved design, `document_id` is `null` and `complete` is `false`.
      After the first save, the id is `urn:adsk.wipprod:dm.lineage:...`.
- [ ] **Timeline rollback.** Drag the marker back: `timeline_at_end` and `complete` are `false`. Move it to
      the end: both are `true`. A direct-modeling design reports `true`.
- [ ] **Xref components.** Insert a design as an xref. Its bodies, and the bodies of components nested
      inside it, have `external: true`, and tagging one returns `409 external`. Check whether
      `design.allComponents` lists xref components at all; if it doesn't, they are missing from `scan`.
- [ ] **Instances.** A component with 3 occurrences, one of them inside a sub-assembly, reports
      `instance_count: 3`. Selecting any instance reports the same token target and anchor.
- [ ] **Anchor move.** Tag body A with anchor X, then tag body B with X. Only B carries X
      (`design.findAttributes`). The anchor survives save, close and reopen.
- [ ] **Hints.** With the daemon running, saving or switching documents posts `saved` or `activated`. With
      the daemon stopped, nothing shows in Fusion's UI.
- [ ] **Scan speed.** On a design with about 200 bodies, time the first and second `scan`. Note whether the
      first scan returns 503.
- [ ] **Busy main thread.** With a modal command dialog open, requests return either a result or 503 within
      about 2 s, never a hang.
