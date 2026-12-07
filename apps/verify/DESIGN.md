# VERIQ verify — design system ("E-gate")

The hosted verification flow (`/v/[id]`) is styled like a biometric e-gate: one fixed rectangular frame, signal lamps that light as each check clears, and a counter that shows real progress. Mode: Operate. Phone-first, three languages (uz, ru, en), strict CSP.

## Tokens (`app/globals.css`, Tailwind `@theme`)

| Token | Value | Use |
|---|---|---|
| `steel` | #eef1f0 | page ground |
| `steel-deep` | #e2e7e5 | pressed rows, disabled fills |
| `panel` | #ffffff | panels, inputs, lamps |
| `line` | #d4dbd9 | hairline borders, rail track |
| `graphite` | #1b2228 | shell bar, primary button, body text |
| `graphite-2` | #2a343b | hover, camera housing |
| `muted` | #56636b | secondary text (≥5.3:1) |
| `signal` | #14a35a | cleared: lamps, progress, focus ring |
| `signal-ink` | #0b7a41 | green text on light grounds |
| `amber` / `amber-ink` | #e5a11c / #7a5206 | in progress, test-mode banner, retry notice |
| `alert` | #b42318 | real failure only |

- Type: Golos Text (self-hosted through `next/font`, Latin and Cyrillic), 17px body, tabular numerals everywhere.
- Radii: 6–12px. No shadows except the instruction plate over the camera.
- Focus: 3px signal outline. Reduced motion turns all transitions off.

## Components (`components/ui.tsx`)

- `btnPrimary` (graphite, 56px), `btnSecondary` (white with a hairline border), `btnLink`.
- `StepRail`: five segments. Done steps are full green, the current one is half green.
- `Lamp`: a lit dot with a halo (idle/busy/ok/fail), the label above and the reading below. Used in a 2×2 grid.
- `Icon`: a small 24px stroke set (arrows, target, check, cross, clock, lock, camera, chevron, phone, doc, face).

## Liveness screen (`components/Liveness.tsx`)

- A 3:4 camera box. An inset 3:4 rounded-rectangle frame whose border fills green clockwise from the top centre. Captured frames take it to 90%, and the server's pass takes it to 100%.
- A square percentage counter at the top right (`role=progressbar`).
- An instruction plate at the bottom with a direction key.
- Lamps:
  - Eyes stays "—" until the backend check exists.
  - Sharpness goes red on `face_not_found`.
  - One face goes red on `multiple_faces` or `identity_changed`.
  - Head moves shows done / total.
- Lamps never claim more than the app knows. Retries show the server's specific reason.

## Rules

- One request per screen. The step name and number are always visible.
- Red is used only for real failures. Amber is for waiting and test mode.
- No invented claims (no "bank-grade" or "certified"). Liveness is not certified; see PRODUCT.md.
