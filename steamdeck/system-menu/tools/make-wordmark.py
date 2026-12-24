"""Make a flame-chrome wordmark (e.g. EXIT) in the style of the CoinOPS logo.

Style reference: "- Helpers/CoinOPS Logo.png" (gold/orange metallic rim, glossy black letters)
Font: "- Helpers/Fonts/SEGA.TTF" (the CoinOPS logo lettering).

Usage: python3 make-wordmark.py <SEGA.TTF> <CoinOPS Logo.png> <out.png> [TEXT]
Writes a transparent PNG (2022x778, letters ~437 px tall like Inigo's config.png) and prints
the alpha bounding box for wordmark-bounds.json.
"""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi

font_path, logo_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
TEXT = sys.argv[4] if len(sys.argv) > 4 else "EXIT"
SS = 2                      # supersampling
LETTER_H = 437              # target height of the finished letters (like config.png's bounds)
W, H = 2022, 778            # canvas, same as config.png

# --- 1. colour ramp from the logo's gold rim, top to bottom ------------------------------
logo = np.asarray(Image.open(logo_path).convert("RGBA")).astype(np.float32) / 255
r, g, b, a = logo[..., 0], logo[..., 1], logo[..., 2], logo[..., 3]
gold = (a > 0.9) & (r > 0.45) & (r - b > 0.25)
rows = np.where(gold.any(axis=1))[0]
top, bot = rows.min(), rows.max()
ramp = []
for t in np.linspace(0, 1, 32):
    y = int(top + t * (bot - top))
    band = gold[max(top, y - 3):y + 4]
    px = logo[max(top, y - 3):y + 4][band][:, :3]
    ramp.append(np.median(px, axis=0) if len(px) else np.array([1.0, 0.6, 0.1]))
ramp = np.array(ramp)                                   # 32 x RGB
gold_lum = (0.3 * r + 0.59 * g + 0.11 * b)[gold]
print("logo gold: median", np.median(logo[gold][:, :3], axis=0).round(2), "lum spread", gold_lum.std().round(3))

# --- 2. text mask ------------------------------------------------------------------------
fs = 900 * SS
font = ImageFont.truetype(font_path, fs)
TRACK = float(sys.argv[5]) if len(sys.argv) > 5 else 0.10   # extra space between letters (x font size)
tmp = Image.new("L", (int(fs * len(TEXT) * 1.4), int(fs * 1.6)), 0)
d = ImageDraw.Draw(tmp)
x = fs // 4
for ch in TEXT:                                          # letters drawn one by one, with tracking,
    d.text((x, fs // 4), ch, font=font, fill=255)        # so each gets its own rim (like the logo)
    x += font.getlength(ch) + TRACK * fs
M = np.asarray(tmp) > 127
ys, xs = np.where(M)
M = M[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
glyph_h = M.shape[0]
scale = (LETTER_H * SS) / (glyph_h * 1.12)              # outline adds ~12% height
M = np.asarray(Image.fromarray(M.astype(np.uint8) * 255).resize(
    (int(M.shape[1] * scale), int(M.shape[0] * scale)), Image.LANCZOS)) > 127
hh = M.shape[0]
pad = int(hh * 0.2)
M = np.pad(M, pad)

# --- 3. regions: black letters, gold rim (outside + the font's inner lines) ---------------
outer = int(hh * 0.055)                                  # gold rim width around the letters
shrink = int(hh * 0.012)                                 # black slightly thinner than the font
inside = ndi.distance_transform_edt(M)
black = inside > shrink
dist_out = ndi.distance_transform_edt(~M)
S = dist_out <= outer
# fill only small enclosed holes (the font's inner lines); keep big openings open
lab, n = ndi.label(~S)
sizes = ndi.sum(np.ones_like(lab), lab, range(1, n + 1))
for i, sz in enumerate(sizes, 1):
    if sz < (hh * 0.25) ** 2 and not (lab[0] == i).any():
        S[lab == i] = True
rim = S & ~black

# --- 4. shading: rounded "tube" bevels, light from the upper left -------------------------
def tube_height(region, width):
    d = ndi.distance_transform_edt(region)
    t = np.clip(d / width, 0, 1)
    return np.sqrt(1 - (1 - t) ** 2)

def lighting(hmap, strength):
    gy, gx = np.gradient(ndi.gaussian_filter(hmap, 1.5 * SS) * strength)
    n = np.dstack([-gx, -gy, np.ones_like(hmap)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    L = np.array([-0.45, -0.65, 0.62]); L /= np.linalg.norm(L)
    diffuse = np.clip((n * L).sum(axis=2), 0, 1)
    Hh = L + np.array([0, 0, 1.0]); Hh /= np.linalg.norm(Hh)
    spec = np.clip((n * Hh).sum(axis=2), 0, 1) ** 40
    return diffuse, spec

h_rim = tube_height(rim, outer * 0.55)
dif_r, spec_r = lighting(h_rim, hh * 0.05)
h_blk = tube_height(black, hh * 0.05)
dif_b, spec_b = lighting(h_blk, hh * 0.05)

# fire texture: stretched multi-scale noise
rng = np.random.default_rng(27)
noise = np.zeros(M.shape, np.float32)
for sigma, w in ((hh * 0.03, 0.55), (hh * 0.07, 0.35), (hh * 0.014, 0.10)):
    n = ndi.gaussian_filter(rng.standard_normal(M.shape).astype(np.float32), (sigma * 0.6, sigma * 1.8))
    noise += w * n / (n.std() + 1e-6)

yy = np.linspace(0, 1, M.shape[0])[:, None] * np.ones((1, M.shape[1]))
ry = np.clip((yy - pad / M.shape[0]) / (1 - 2 * pad / M.shape[0]), 0, 1)
idx = ry * (len(ramp) - 1)
lo = np.floor(idx).astype(int); hi = np.minimum(lo + 1, len(ramp) - 1); f = (idx - lo)[..., None]
base = ramp[lo] * (1 - f) + ramp[hi] * f

# Logo look: deep red-orange in the folds, hot yellow/white on the crests, flame streaks.
shade = 0.25 + 1.05 * dif_r[..., None] + 0.22 * noise[..., None]
deep = np.array([0.55, 0.12, 0.0])
rim_rgb = base * shade
fold = np.clip(1 - h_rim * 1.6, 0, 1)[..., None]          # edges of the tube go red/dark
rim_rgb = rim_rgb * (1 - 0.6 * fold) + deep * 0.6 * fold * shade
crest = (h_rim ** 4)[..., None] * np.clip(0.6 + 0.6 * noise[..., None], 0, 1)
rim_rgb = rim_rgb + crest * np.array([0.35, 0.32, 0.12])  # hot yellow core
rim_rgb = np.clip(rim_rgb + spec_r[..., None] * 1.0, 0, 1)

gloss = np.clip(1 - (ry * 1.6), 0, 1) ** 2               # reflection on the upper part
blk_rgb = np.clip(0.02 + 0.10 * dif_b[..., None] + 0.25 * gloss[..., None] * h_blk[..., None] * 0.6
                  + spec_b[..., None] * 0.85, 0, 1) * np.array([1, 1, 1.03])

rgb = np.zeros(M.shape + (3,), np.float32)
rgb[rim] = rim_rgb[rim]
rgb[black] = blk_rgb[black]

# thin dark edge outside the rim, then alpha
edge = (dist_out <= outer + 2.5 * SS) & ~S
rgb[edge] = np.array([0.18, 0.06, 0.0])
alpha = (S | edge).astype(np.float32)
alpha = ndi.gaussian_filter(alpha, 0.6 * SS)

img = Image.fromarray(np.dstack([rgb, alpha[..., None]]).__mul__(255).clip(0, 255).astype(np.uint8), "RGBA")
img = img.resize((img.width // SS, img.height // SS), Image.LANCZOS)
bbox = img.getbbox()
img = img.crop(bbox)
W = max(W, img.width + 120)                              # long words get a wider canvas
canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
x0, y0 = (W - img.width) // 2, (H - img.height) // 2
canvas.paste(img, (x0, y0))
canvas.save(out_path)
print("saved", out_path, "bounds", [x0, y0, img.width, img.height])

# Preview: the System Menu home screen (black, CONFIG / RETURN / EXIT, like menu.py draws it)
import json
from pathlib import Path
assets = Path(__file__).resolve().parent.parent / "assets"
bounds = json.loads((assets / "wordmark-bounds.json").read_text())
bounds["exit.png"] = [x0, y0, img.width, img.height]
prev = Image.new("RGB", (1280, 720), "black")
for n, fn in enumerate(("config.png", "return.png", "exit.png")):
    src = canvas if fn == "exit.png" else Image.open(assets / fn).convert("RGBA")
    bx, by, bw, bh = bounds[fn]
    s = min(128 / bh, 800 / bw) * (1.08 if n == 2 else 0.94)
    piece = src.crop((bx, by, bx + bw, by + bh)).resize((int(bw * s), int(bh * s)), Image.LANCZOS)
    if n != 2:
        piece.putalpha(piece.getchannel("A").point(lambda v: v * 145 // 255))
    y = 85 + n * 190
    prev.paste(piece, ((1280 - piece.width) // 2, y + (150 - piece.height) // 2), piece)
ImageDraw.Draw(prev).rectangle((150, 85 + 2 * 190, 1130, 85 + 2 * 190 + 150), outline=(238, 177, 75), width=3)
prev.save(str(out_path).replace(".png", "-preview.png"))
close = Image.new("RGBA", canvas.size, (0, 0, 0, 255))
close.alpha_composite(canvas)
close.crop((x0 - 20, y0 - 20, x0 + img.width + 20, y0 + img.height + 20)).convert("RGB").save(
    str(out_path).replace(".png", "-closeup.png"))
