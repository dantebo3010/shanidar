"""Generate Shanidar logo concept SVGs (black, 256 canvas). Re-run after edits."""
import math
from pathlib import Path
OUT = Path(__file__).parent
def f(v): return f"{v:.2f}".rstrip("0").rstrip(".")

def svg(body, w=256, h=256):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{body}</svg>\n'

# ---------- A: Keystone Arch ----------
def pt(c, r, theta_deg, d):
    """Point on circle radius r, on line parallel to radial direction theta offset by d (constant-width joints)."""
    th = math.radians(theta_deg)
    u = (math.cos(th), -math.sin(th)); n = (math.sin(th), math.cos(th))
    t = math.sqrt(r*r - d*d)
    return (c[0] + n[0]*d + u[0]*t, c[1] + n[1]*d + u[1]*t)

def voussoir(c, r_in, r_out, a0, a1, g):
    # edges: joint at a0 offset +g/2 toward a1 side, joint at a1 offset -g/2
    p1 = pt(c, r_out, a0, -g/2); p2 = pt(c, r_out, a1, g/2)
    p3 = pt(c, r_in, a1, g/2);  p4 = pt(c, r_in, a0, -g/2)
    return (f"M{f(p1[0])} {f(p1[1])}A{r_out} {r_out} 0 0 0 {f(p2[0])} {f(p2[1])}"
            f"L{f(p3[0])} {f(p3[1])}A{r_in} {r_in} 0 0 1 {f(p4[0])} {f(p4[1])}Z")

def keystone_arch(g=10):
    # three stones: two flanks + an oversized keystone that protrudes above and below the ring
    c = (128, 184); ro, ri = 104, 60
    d = voussoir(c, ri, ro, 0, 72, g) + voussoir(c, ri, ro, 108, 180, g)
    d += voussoir(c, ri - 16, ro + 16, 72, 108, g)
    return f'<path d="{d}" fill="#000"/>'

# ---------- B: Held (cupped bowl cradling a sphere) ----------
def held():
    # bowl: lower half-annulus, outer r 96, inner r 56, centre (128,140); ends cut flat at the horizon
    cx, cy, ro, ri = 128, 140, 100, 58
    bowl = (f"M{cx-ro} {cy}A{ro} {ro} 0 0 0 {cx+ro} {cy}H{cx+ri}"
            f"A{ri} {ri} 0 0 1 {cx-ri} {cy}Z")
    # sphere resting in the bowl, just above the rim, sized to the hollow
    s_r = 36; s_cy = cy - 22
    sphere = f'<circle cx="{cx}" cy="{s_cy}" r="{s_r}" fill="#000"/>'
    return f'<path d="{bowl}" fill="#000"/>{sphere}'

# ---------- C: Shelter (rounded cave mass, arch mouth, ember inside) ----------
def shelter():
    # mass: tall rounded dome (semicircle on top of rectangle) — a hill/cave seen from outside
    x0, x1, top, base = 40, 216, 44, 212
    R = (x1 - x0) / 2; cx = (x0 + x1) / 2; cy = top + R
    outer = f"M{x0} {base}V{cy}A{R} {R} 0 0 1 {x1} {cy}V{base}Z"
    # mouth: arch opening, offset to the right? keep centred for calm/trust
    mw = 68; mx0, mx1 = cx - mw/2, cx + mw/2; mr = mw/2; mtop = 122
    mouth = f"M{mx0} {base}V{mtop+mr}A{mr} {mr} 0 0 1 {mx1} {mtop+mr}V{base}Z"
    ember = f'<circle cx="{cx}" cy="{168}" r="18" fill="#fff"/>'  # placeholder, replaced below
    # ember as a solid dot inside the mouth (so mark stays single-colour: hole + island)
    dot_r = 13; dot_cy = base - 24
    dot = f"M{cx-dot_r} {dot_cy}A{dot_r} {dot_r} 0 1 0 {cx+dot_r} {dot_cy}A{dot_r} {dot_r} 0 1 0 {cx-dot_r} {dot_cy}Z"
    return f'<path d="{outer}{mouth}{dot}" fill="#000" fill-rule="evenodd"/>'

def lockup(symbol_body, name="SHANIDAR"):
    # exploration lockup — LIVE TEXT (flagged): constructed letterforms come in the kit phase
    w = 256 + 40 + 560
    txt = (f'<text x="{256+40}" y="160" font-family="Segoe UI Semibold, Segoe UI, Arial" font-weight="600" '
           f'font-size="92" letter-spacing="10" fill="#000">{name}</text>')
    return svg(f'<g>{symbol_body}</g>{txt}', w=w, h=256)

concepts = {"a-keystone": keystone_arch(), "b-held": held(), "c-shelter": shelter()}
for k, body in concepts.items():
    (OUT / f"{k}-v2.svg").write_text(svg(body))
    (OUT / f"{k}-lockup-v2.svg").write_text(lockup(body))
print("ok")
