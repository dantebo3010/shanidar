# Shanidar UI direction

Chosen 2026-12-07, after comparing the ui-ux-pro-max design-system, style, product, typography, Google Fonts and UX
searches against the Shanidar brand book (`brand/brand-book.html`).

## Style: Minimalism & Swiss, warmed by the brand

- **Scope:** English-only interface, built for a worldwide audience (decided 2026-12-07; no localisation for now).
- **Why:** this was the top style match for AI chat, community platforms and dashboards, supports light and dark
  themes, and stays fast on older PCs and slow connections. Its rules (clear grid, plain sans,
  high contrast, few shadows) match the brand voice: steady, plain, honest.
- **Shanidar twist:** basalt, ochre and limestone instead of pure black and white; one ochre "keystone" accent per
  screen (the main action or key number); the stone-course pattern only for empty and loading states.

## Rejected suggestions (and why)

| Suggested | Why not |
|---|---|
| AI purple #7C3AED / #6366F1 + pink | The most common AI-product look; would erase the brand. |
| Dark Mode (OLED) only, slate + run-green | Dark-only hurts daytime reading; green CTA clashes with ochre. Dark stays as an option. |
| Glassmorphism | Blur is costly on the older PCs our contributors use; poor contrast. |
| JetBrains Mono, Rubik/Nunito, Outfit/Work Sans | Fine fonts, but the brand already has a coherent family. |

## Type

| Role | Font |
|---|---|
| Headings | Archivo, Semi-Condensed 700–800 |
| Body and UI | IBM Plex Sans 400–600 |
| Code, CLI, numbers | IBM Plex Mono |

Plain, international English: short sentences, no idioms, so non-native speakers read it easily.
(If localisation is ever added: IBM Plex Sans Arabic was verified to contain all Sorani letters.)

## Rules that matter most for our screens

- **Chat:** stream the answer as it arrives, and show who served it (worker, route) quietly under the message.
- **Status (workers, jobs):** never colour alone. Pair Moss, Rust and Lapis with a word or icon ("online", "failed").
- **Credits:** tabular numbers in IBM Plex Mono; held vs available shown as words, not just colour.
- **Future-proofing (cheap now):** use logical CSS properties (`margin-inline-start`, `padding-inline`) so a later
  translation would not need a rewrite. No language switch is built.
- **Accessibility:** 4.5:1 text contrast in both themes (Ochre Deep #8A5C0E for text on light), visible focus rings,
  44×44 px touch targets, `prefers-reduced-motion` respected.
- **Performance:** no blur, no heavy effects; many users will be on older PCs and slow connections.
