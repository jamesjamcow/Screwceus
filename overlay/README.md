# Screwceus overlay (macOS)

A menu-bar app that floats a small panel over Fusion 360. Double-tap ⌘ and type `add 3 m3x12` while a body is selected. It talks only to the local daemon (`screwceus-local`, `http://127.0.0.1:47820`) through the overlay API in [`docs/contracts.md`](../docs/contracts.md) section 3.

The panel is non-activating, so Fusion stays the active app and keeps its selection while you type.

## Requirements

- macOS 14 or later
- Swift 6 toolchain. The Command Line Tools are enough (`xcode-select --install`); Xcode is not needed.
- The daemon running: `screwceus-local serve`, or `screwceus-local install-agent` to start it at login.

## Build, check, bundle

```sh
cd overlay
swift build                      # debug build of every target
swift run OverlayCoreChecks      # model, intent, hotkey, routing, client and debouncer checks
./scripts/bundle.sh              # release build -> build/Screwceus.app (ad-hoc signed)
open build/Screwceus.app
```

`swift test` doesn't work with the Command Line Tools alone, because they ship neither XCTest nor the Swift Testing macro plugin. The checks live in the `OverlayCoreChecks` executable instead. It exits non-zero on failure.

### Layout

| Target | What's in it |
|---|---|
| `OverlayCore` (library, no AppKit) | Codable contract models, `JSONValue` (opaque intents), `DaemonClient`, `DoubleTapDetector`, `KeyCommandRouter`, `PreviewChip`, `Debouncer` |
| `ScrewceusOverlay` (app) | `AppDelegate` (status item, Accessibility), `OverlayPanel`/`OverlayPanelController`, `OverlayModel`, SwiftUI views, `HotkeyMonitor` |
| `OverlayCoreChecks` | Test runner for `OverlayCore` |

## First run: Accessibility permission

Double-⌘ has to work while Fusion is the active app, so the overlay watches key events globally. That requires Accessibility permission.

1. On first launch, macOS asks whether Screwceus may control the computer. Click **Open System Settings**.
2. In **Privacy & Security → Accessibility**, turn on **Screwceus**.
3. You don't need to relaunch. The app checks every few seconds and starts listening once access is granted.

Until access is granted, the menu shows **Grant Accessibility for double-⌘…**. You can still open the panel from **Show Overlay** in the menu.

The bundle is ad-hoc signed, so each rebuild has a new signature. After rebuilding, macOS may treat it as a new app. If double-⌘ stops working, remove Screwceus from the Accessibility list and add it again.

## Using it

Menu-bar menu: **Show Overlay**, **Connect Account…** (opens the browser sign-in and shows the code to confirm), daemon status, **Quit**.

| Key | Action |
|---|---|
| ⌘ ⌘ (tap twice, quickly) | Toggle the overlay from any app. If the overlay is open but you clicked into Fusion, this focuses it again. |
| Enter | Commit the previewed command. If the grammar didn't understand it, the first Enter asks Claude ("Asking Claude…"), and a second Enter commits Claude's answer. |
| Tab | Use the suggestion ("did you mean M3×10?") instead of the typed command, then press Enter to commit it. |
| Esc | Hide the overlay |
| ⌘Z | With an empty field: undo the last change (`POST /overlay/undo`). With text in the field: undo typing. |
| ⌘B | Show or hide project totals |

The panel is plain text on one surface (see [DESIGN.md](DESIGN.md)). From top to bottom it shows:
- the command field, and under it one line: what the command will do (amber with a warning, wine on an error), or the last result with **Undo**
- the selected body's name, and each fastener line with its total. A drift fix is an amber word such as **set to 2**. Hover over a line for its per-instance breakdown, or over the fix for the hole change behind it.
- one faint footer line: service problems (**Fusion busy**, **Offline**, **Sign in**, **3 queued**, **Unsaved**; hover over a word for details), **2 issues** and **Totals** (⌘B). Issues and totals expand below it.

You can drag the panel from anywhere that isn't the text field or a link. It reopens where you left it. Esc or double-⌘ closes it.

## Developer knobs

| Env var | Effect |
|---|---|
| `SCREWCEUS_DAEMON_URL` | Daemon base URL (default `http://127.0.0.1:47820`) |
| `SCREWCEUS_DAEMON_KEY_FILE` | Key file (default `~/Library/Application Support/Screwceus/daemon.key`) |
| `SCREWCEUS_OVERLAY_NO_AX_PROMPT=1` | Don't show the Accessibility dialog at launch |
| `SCREWCEUS_OVERLAY_SHOW_ON_LAUNCH=1` | Open the panel at launch |
| `SCREWCEUS_OVERLAY_SNAPSHOT=/tmp/x.png` | Open the panel, render it to a PNG after about 3 s, and quit. No Screen Recording permission is needed. Combine it with `SCREWCEUS_OVERLAY_SNAPSHOT_TEXT="add 3 m3x12"`, `SCREWCEUS_OVERLAY_SNAPSHOT_KEYS=tab,enter`, `SCREWCEUS_OVERLAY_SNAPSHOT_ISSUES=1` and `SCREWCEUS_OVERLAY_APPEARANCE=light\|dark`. |

Run the binary directly to pass these: `build/Screwceus.app/Contents/MacOS/ScrewceusOverlay`.
