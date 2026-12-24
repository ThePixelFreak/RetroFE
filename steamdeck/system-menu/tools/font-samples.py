"""Render 'COINOPS EXIT' in each candidate font to compare with the CoinOPS logo lettering."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

fonts = sorted(Path(sys.argv[1]).glob("*.[tT][tT][fF]"))
out = Path(sys.argv[2])
rows = []
for f in fonts:
    font = ImageFont.truetype(str(f), 90)
    img = Image.new("RGB", (1500, 130), "white")
    d = ImageDraw.Draw(img)
    d.text((10, 10), "COINOPS EXIT  coinops exit", font=font, fill="black")
    d.text((1300, 100), f.stem[:18], fill="red")
    rows.append(img)
sheet = Image.new("RGB", (1500, 130 * len(rows)), "white")
for n, r in enumerate(rows):
    sheet.paste(r, (0, 130 * n))
sheet.save(out)
print("saved", out, [f.name for f in fonts])
