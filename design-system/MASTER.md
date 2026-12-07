# APIS HR portal design system (master)

Taken from what the portal already ships (`frontend/src/styles.css`); new pages follow it, existing pages are changed
only page by page.

## Principles

1. Numbers first, each with its source and date beside it ("Pocket HRMS, live today", "Bizom, 29-Nov").
2. Colour carries status and always has a word or number with it; never colour alone.
3. Every chart has a table view; every 3D view has a flat, keyboard-usable twin (reduced motion, no WebGL, tests).
4. No placeholder figures: an empty or missing value is a dash with a reason, not zero.
5. Motion is slow and stops when the tab is hidden or reduced motion is on.

## Tokens

| Token | Value | Use |
|---|---|---|
| `--navy` | #14213d | brand bands, hero background |
| `--gold` | #f5b800 | APIS accent, "75 to 90%" status |
| `--blue` | #1e5aa8 | links, focus, interactive accents |
| `--bg` / `--surface` | #f4f6fa / #ffffff | page / cards |
| `--ink` / `--muted` / `--faint` | #1e2433 / #5d6577 / #677085 | text (faint is 4.9:1 on white) |
| ok / warn / fail / info | `--ok-fg` #166534, `--warn-fg` #b45309, `--fail-fg` #b91c1c, `--info-fg` #1d4ed8 on tinted backgrounds | status chips |
| Status fills (charts, hive) | #2f9e5b from 90%, #f5b800 from 75%, #d0453f below, #8a93a8 not counted | |
| Chart series | #257de0, #f47230 | first and second series |
| `--font` | Segoe UI, system-ui ... | all text; `--mono` for codes |
| `--radius` / `--radius-sm` | 10px / 7px | cards / controls |
| `--focus` | 3px ring rgba(30,90,168,.35) | every focusable element |

## Libraries in use

React 19, Vite, TypeScript; Three.js (lazy chunk) for 3D; GSAP ScrollTrigger and Lenis for scroll motion. Motion and
React Three Fiber are not added: the existing pieces cover the need.

## Breakpoints checked

375, 768, 1024, 1440 px. No horizontal scroll at any of them; grids use `minmax(0, 1fr)`.
