"""Shanidar logo kit generator — Keystone direction. All geometry is constructed (no fonts, no live text).
Run: python build_kit.py   → writes SVG masters next to this file."""
import math
from pathlib import Path
OUT = Path(__file__).parent
BASALT, OCHRE, LIME = "#17191E", "#C98A1B", "#F4F0E6"

def f(v): return f"{v:.2f}".rstrip("0").rstrip(".")
def P(*pts): return "M" + "L".join(f"{f(x)} {f(y)}" for x, y in pts) + "Z"

# ---------------- symbol ----------------
def jpt(c, r, th_deg, d):
    th = math.radians(th_deg); u = (math.cos(th), -math.sin(th)); n = (math.sin(th), math.cos(th))
    t = math.sqrt(r*r - d*d); return (c[0] + n[0]*d + u[0]*t, c[1] + n[1]*d + u[1]*t)

def flank(c, ri, ro, side, j, g, stilt):
    """side=+1 right flank (0..j deg), -1 left flank (180-j..180). Joint to keystone has constant gap g."""
    cx, cy = c
    if side > 0:
        po, pi = jpt(c, ro, j, g/2), jpt(c, ri, j, g/2)
        return (f"M{f(cx+ro)} {f(cy+stilt)}V{f(cy)}A{ro} {ro} 0 0 0 {f(po[0])} {f(po[1])}"
                f"L{f(pi[0])} {f(pi[1])}A{ri} {ri} 0 0 1 {f(cx+ri)} {f(cy)}V{f(cy+stilt)}Z")
    po, pi = jpt(c, ro, 180-j, -g/2), jpt(c, ri, 180-j, -g/2)
    return (f"M{f(cx-ri)} {f(cy+stilt)}V{f(cy)}A{ri} {ri} 0 0 1 {f(pi[0])} {f(pi[1])}"
            f"L{f(po[0])} {f(po[1])}A{ro} {ro} 0 0 0 {f(cx-ro)} {f(cy)}V{f(cy+stilt)}Z")

def keystone(c, ri, ro, j, g, kin, kout):
    a0, a1 = j, 180 - j
    p1, p2 = jpt(c, ro+kout, a0, -g/2), jpt(c, ro+kout, a1, g/2)
    p3, p4 = jpt(c, ri-kin, a1, g/2), jpt(c, ri-kin, a0, -g/2)
    r1, r2 = ro+kout, ri-kin
    return (f"M{f(p1[0])} {f(p1[1])}A{f(r1)} {f(r1)} 0 0 0 {f(p2[0])} {f(p2[1])}"
            f"L{f(p3[0])} {f(p3[1])}A{f(r2)} {f(r2)} 0 0 1 {f(p4[0])} {f(p4[1])}Z")

def symbol_parts(small=False):
    # canvas 256; tuned so the mark is optically centred and near-square
    ri, ro = (54, 104) if not small else (50, 108)
    g = 10 if not small else 13
    kin, kout = (18, 18) if not small else (2, 20)
    stilt = 34 if not small else 30
    j = 75 if not small else 75
    top = ro + kout; h = top + stilt
    cy = 128 - h/2 + top + 4          # +4: optical centre slightly above geometric centre
    c = (128, cy)
    return (flank(c, ri, ro, -1, j, g, stilt) + flank(c, ri, ro, +1, j, g, stilt)), keystone(c, ri, ro, j, g, kin, kout)

# ---------------- wordmark (cap height 100, stroke 16) ----------------
W = 16
def rect(x, y, w, h): return P((x, y), (x+w, y), (x+w, y+h), (x, y+h))
def g_H(x): return [rect(x, 0, W, 100), rect(x+64-W, 0, W, 100), rect(x+W-2, 41, 64-2*W+4, W-1)], 64
def g_I(x): return [rect(x, 0, W, 100)], W
def g_A(x):
    hw, wd = 19, 19 + 2*100/math.tan(math.radians(75))
    L = P((x, 100), (x+hw, 100), (x+wd/2+hw/2, 0), (x+wd/2-hw/2, 0))
    R = P((x+wd-hw, 100), (x+wd, 100), (x+wd/2+hw/2, 0), (x+wd/2-hw/2, 0))
    bar = rect(x+19, 64, wd-38, W-1)
    return [L, R, bar], wd
def g_N(x):
    wd, hw = 68, 19
    return [rect(x, 0, W, 100), rect(x+wd-W, 0, W, 100), P((x, 0), (x+hw, 0), (x+wd, 100), (x+wd-hw, 100))], wd
def g_D(x):
    wd = 68; r = 50; sx = x + wd - r
    o = f"M{f(x)} 0H{f(sx)}A{r} {r} 0 0 1 {f(sx)} 100H{f(x)}Z"
    ri = r - W
    i = f"M{f(x+W)} {W}H{f(sx)}A{ri} {ri} 0 0 1 {f(sx)} {100-W}H{f(x+W)}Z"
    return ["EO" + o + i], wd
def g_R(x):
    wd = 66; bh = 58; r = bh/2; sx = x + 62 - r
    o = f"M{f(x)} 0H{f(sx)}A{r} {r} 0 0 1 {f(sx)} {bh}H{f(x)}Z"
    ri = r - W
    i = f"M{f(x+W)} {W}H{f(sx)}A{f(ri)} {f(ri)} 0 0 1 {f(sx)} {bh-W}H{f(x+W)}Z"
    leg = P((x+26, bh-W), (x+45, bh-W), (x+wd, 100), (x+wd-19, 100))
    return [rect(x, 0, W, 100), "EO" + o + i, leg], wd
def g_S(x):
    # two stacked annular arcs, widened 8% horizontally (thins the horizontals optically)
    OS = 1.5; Ht = 100 + 2*OS; r = (Ht - W) / 4; R, ri = r + W/2, r - W/2; sxf = 1.08
    def arc(cy, a_from, a_to, sweep_ccw):
        def p(rad, a): return (R + rad*math.cos(math.radians(a)), cy - rad*math.sin(math.radians(a)))
        po0, po1, pi1, pi0 = p(R, a_from), p(R, a_to), p(ri, a_to), p(ri, a_from)
        large = 1 if abs(a_to - a_from) > 180 else 0
        s_out = 0 if sweep_ccw else 1
        return (f"M{f(po0[0])} {f(po0[1])}A{f(R)} {f(R)} 0 {large} {s_out} {f(po1[0])} {f(po1[1])}"
                f"L{f(pi1[0])} {f(pi1[1])}A{f(ri)} {f(ri)} 0 {large} {1-s_out} {f(pi0[0])} {f(pi0[1])}Z")
    top = arc(R - OS, 25, 276, True)                     # upper bowl: from upper-right terminal, over the top, to the spine
    bot = arc(100 + OS - R, 96, -155, False)             # lower bowl: from the spine, round the right, to lower-left terminal
    wd = 2 * R * sxf
    return [f'<g transform="translate({f(x)} 0) scale({sxf} 1)"><path d="{top}"/><path d="{bot}"/></g>'], wd

KERN = {("S","H"):0, ("H","A"):-8, ("A","N"):-8, ("N","I"):0, ("I","D"):0, ("D","A"):-8, ("A","R"):-8}
GLYPH = {"S": g_S, "H": g_H, "A": g_A, "N": g_N, "I": g_I, "D": g_D, "R": g_R}
TRACK = 24

def wordmark(text="SHANIDAR"):
    x, out, prev = 0.0, [], None
    for ch in text:
        if prev: x += TRACK + KERN.get((prev, ch), 0)
        parts, wd = GLYPH[ch](x)
        out += [p if p.startswith("<g") else (f'<path fill-rule="evenodd" d="{p[2:]}"/>' if p.startswith("EO") else f'<path d="{p}"/>') for p in parts]
        x += wd; prev = ch
    return "".join(out), x

# ---------------- files ----------------
def svg(body, w, h, title="Shanidar logo"):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {f(w)} {f(h)}" width="{f(w)}" height="{f(h)}">'
            f'<title>{title}</title>{body}</svg>\n')

def sym_body(flank_c, key_c, small=False):
    fl, ks = symbol_parts(small)
    return f'<path d="{fl}" fill="{flank_c}"/><path d="{ks}" fill="{key_c}"/>'

def write(name, body, w, h, title="Shanidar logo"): (OUT / name).write_text(svg(body, w, h, title))

wm, wm_w = wordmark()
# symbol
write("shanidar-symbol.svg", sym_body(BASALT, OCHRE), 256, 256)
write("shanidar-symbol-black.svg", sym_body("#000", "#000"), 256, 256)
write("shanidar-symbol-reversed.svg", f'<rect width="256" height="256" fill="{BASALT}"/>' + sym_body(LIME, OCHRE), 256, 256)
write("shanidar-symbol-small.svg", sym_body(BASALT, OCHRE, small=True), 256, 256, "Shanidar logo (small sizes)")
write("shanidar-symbol-small-black.svg", sym_body("#000", "#000", small=True), 256, 256, "Shanidar logo (small sizes)")
# wordmark (cap height 100 → padded box)
pad = 0
write("shanidar-wordmark.svg", f'<g fill="{BASALT}">{wm}</g>', wm_w, 100, "Shanidar wordmark")
write("shanidar-wordmark-black.svg", f'<g fill="#000">{wm}</g>', wm_w, 100, "Shanidar wordmark")
# horizontal lockup: symbol at 256 canvas scaled so arch height ≈ 1.75 × cap height
def horizontal(flank_c, key_c, word_c, bg=None):
    s = 0.86; gap = 34
    sym = f'<g transform="translate(0 {f((100 - 256*s)/2)}) scale({s})">{sym_body(flank_c, key_c)}</g>'
    # symbol canvas has side margins; pull the word in so the visual gap ≈ 0.6 cap height
    fl, _ = symbol_parts(); sym_right = (128 + 104) * s
    wx = sym_right + gap
    h = 100; top = (256*s - 100)/2; H = 256*s
    body = (f'<g transform="translate(0 {f(top)})">{sym}<g transform="translate({f(wx)} 0)" fill="{word_c}">{wm}</g></g>')
    w = wx + wm_w + 8
    if bg: body = f'<rect width="{f(w)}" height="{f(H)}" fill="{bg}"/>' + body
    return body, w, H
for name, args in {"shanidar-horizontal.svg": (BASALT, OCHRE, BASALT),
                   "shanidar-horizontal-black.svg": ("#000", "#000", "#000"),
                   "shanidar-horizontal-reversed.svg": (LIME, OCHRE, LIME, BASALT)}.items():
    b, w, h = horizontal(*args); write(name, b, w, h)
# stacked lockup
def stacked(flank_c, key_c, word_c, bg=None):
    ws = 0.62; W2 = max(256, wm_w*ws) + 40
    body = (f'<g transform="translate({f((W2-256)/2)} 0)">{sym_body(flank_c, key_c)}</g>'
            f'<g transform="translate({f((W2-wm_w*ws)/2)} 248) scale({ws})" fill="{word_c}">{wm}</g>')
    H2 = 248 + 100*ws + 24
    if bg: body = f'<rect width="{f(W2)}" height="{f(H2)}" fill="{bg}"/>' + body
    return body, W2, H2
for name, args in {"shanidar-stacked.svg": (BASALT, OCHRE, BASALT),
                   "shanidar-stacked-reversed.svg": (LIME, OCHRE, LIME, BASALT)}.items():
    b, w, h = stacked(*args); write(name, b, w, h)
# app icon tile
write("shanidar-app-icon.svg", f'<rect width="256" height="256" rx="56" fill="{BASALT}"/>'
      f'<g transform="translate(128 128) scale(0.72) translate(-128 -128)">{sym_body(LIME, OCHRE, small=True)}</g>', 256, 256, "Shanidar app icon")
print("wordmark width", round(wm_w, 1))
