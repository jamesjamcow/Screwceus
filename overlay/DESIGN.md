# Overlay design guidelines

The overlay is plain text on one surface. Its tone comes from Wispr Flow's floating bar, which aims to "disappear into your muscle memory": small, quiet, and showing just enough confirmation ([Wispr's design post](https://wisprflow.ai/post/designing-a-natural-and-useful-voice-interface)).

![Overlay, dark](../docs/images/overlay.png)
![Overlay, light](../docs/images/overlay-light.png)

## Rules

1. **Text only.** No cards, pills, badges, keycaps, dividers or icons. Whitespace separates the sections. A control is a word, such as `set to 2`, `Undo` or `Sign in`.
2. **Larger, not denser.** The panel is 600pt wide with 28pt side padding. The input is 24pt, and the preview and fastener lines are 16pt. When something doesn't fit, give it room rather than squeezing it.
3. **Few words.** Each state gets one line. Enter is implied, so the only keys named are the ones that do something less obvious (`M3×12?  ⇥`, `ask Claude  ↩`). There is at most one warning under a preview. Explanations go in tooltips: the per-instance breakdown, the hole change behind a drift fix, and the reason behind a footer word.
4. **Colour only on trouble.** Text is ink, or cream in dark mode, at three strengths. Amber marks what needs attention, wine marks what failed, and blue marks Sign in. Nothing is green, because success needs no colour.
5. **Three sections, top to bottom.** First the input with its preview or result. Then the selected body's name, faintly, with its lines. Last, one faint footer line holding service problems, the issue count and Totals. Issues and totals expand below the footer as plain text.
6. **Native behaviour doesn't change.** The panel is non-activating. Every keyboard shortcut and saved position still works, and so does light/dark. You can drag the panel from anywhere that isn't a control. Esc or double-⌘ closes it, so there's no close button.

## Tokens (`Sources/ScrewceusOverlay/Theme.swift`)

| Token | Dark | Light |
|---|---|---|
| Surface | `#1A1A1A` | `#FCFBF4` |
| Text | `#FFFFEB` | `#1A1A1A` |
| Secondary / tertiary text | text at 58% / 36% | same |
| Border | cream at 12% | ink at 10% |
| Warning | `#FFB867` | `#9A5200` |
| Error | `#FF8FA3` | `#9B2340` |
| Info (Sign in) | `#93ACFF` | `#2D62FF` |

- **Type:** SF Pro. The input is 24pt, the primary size is 16pt and the secondary size is 13pt. Totals use monospaced digits.
- **Shape:** the panel has a 20pt continuous corner radius and a 1px border.
- **Spacing:** sections are 26pt apart, lines 10pt apart, and footer words 18pt apart.

## Motion

| What | Animation |
|---|---|
| Layout (preview, result, expanding sections) | spring, response 0.32, damping 0.86, with text fading in and out |
| Panel shrink | The window resizes after 0.34s, so the content isn't clipped while it animates |
| Working ("Asking Claude…", "Saving…") | A shimmer sweeps across the text every 1.3s |
| Show and hide | Fades over 0.14s in and 0.1s out |

With Reduce Motion on, everything becomes a short fade.

## Checking a change

The snapshot hook renders the panel without Screen Recording permission. Point it at a daemon, or at a small fake that serves `/overlay/context` and `/overlay/preview`. Capture both appearances:

```sh
SCREWCEUS_OVERLAY_SNAPSHOT=/tmp/dark.png SCREWCEUS_OVERLAY_APPEARANCE=dark \
SCREWCEUS_OVERLAY_SNAPSHOT_TEXT="add 3 m3x12" .build/debug/ScrewceusOverlay
```

The Command Line Tools ship without SwiftUI's macro plugin, so `@State` doesn't compile. Keep view state in a plain `State(initialValue:)` property, as `ShimmerText` does.
