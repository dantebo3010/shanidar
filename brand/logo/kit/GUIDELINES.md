# Shanidar logo: usage guide

**Idea:** an arch stands only because every stone holds up the others. The ochre **keystone** locks it together.
The arch is also the mouth of Shanidar Cave, a place of shelter and care. Community, made structural.

## Files (all in this folder)

| Use | File |
|---|---|
| Primary logo (light backgrounds) | `shanidar-horizontal.svg` |
| Dark backgrounds | `shanidar-horizontal-reversed.svg` (on Basalt), `dist/shanidar-horizontal-white.svg` (one colour) |
| Stacked (square spaces, posters) | `shanidar-stacked.svg`, `shanidar-stacked-reversed.svg` |
| Symbol only (avatar, icon, watermark) | `shanidar-symbol.svg`, `shanidar-symbol-on-dark.svg` |
| One colour | `shanidar-symbol-black.svg`, `shanidar-horizontal-black.svg`, `dist/web/shanidar-symbol-white.svg` |
| Below 48 px | `shanidar-symbol-small.svg` (wider joints, simplified keystone) |
| Wordmark alone | `shanidar-wordmark.svg` |
| App icon | `shanidar-app-icon.svg` (rounded), `dist/web/shanidar-app-icon-square.svg` |
| Website icons | `dist/web/` (favicon.ico/.svg, PNG sizes, `site.webmanifest`, `head-snippet.html`) |
| Presentation with mockups | `presentation.html`, `slides/*.png` |

Regenerate all masters with `python build_kit.py`. The wordmark is built from geometry, with no font and no live text.

## Colours

| Name | HEX | RGB | CMYK (approx.) | Role |
|---|---|---|---|---|
| **Basalt** | `#17191E` | 23 25 30 | 23 17 0 88 | Main colour: arch, wordmark, dark backgrounds |
| **Ochre** | `#C98A1B` | 201 138 27 | 0 31 87 21 | Accent: **the keystone only** (and rare highlights) |
| **Limestone** | `#F4F0E6` | 244 240 230 | 0 2 6 4 | Light background and reversed artwork |

Ochre is the oldest pigment humans used. Contrast: Basalt on Limestone 15.5:1, Ochre on Basalt 6.0:1, and Ochre on white
2.9:1. Because of that last value, **never set text in Ochre on white**. Ochre is for the keystone and graphic accents.
For print, ask the printer to match the HEX values; the CMYK values above are calculated, not proofed.

## Clear space and size

- **Clear space:** keep empty space around the logo at least equal to the **keystone's height** on every side.
- **Minimum size:** horizontal lockup 120 px wide (25 mm in print). Symbol 16 px, using the small-size file below 48 px.

## Don't

- Recolour the flanks Ochre, or the keystone anything other than Ochre, Black or White in one-colour versions.
- Separate, rotate, tilt or animate the keystone apart from the arch, except in deliberate brand motion.
- Retype the wordmark in a font, stretch it, add shadows, gradients, glows or outlines.
- Place the colour logo on busy photos or mid-tone backgrounds. Use the one-colour black or white version instead.
- Add a sparkle, a brain, circuit lines or other AI clichés to the mark.

## Open items

- Get first reactions from 5–10 people, especially to check that the arch doesn't read as a gauge.
- Run a professional trademark search on the mark before registering it. The shape was checked against the logo library only.
- Optional: a lower-case wordmark and a brand typeface for UI and docs.
