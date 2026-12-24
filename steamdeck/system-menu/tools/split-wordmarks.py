"""Cut Inigo's flame wordmarks (CONFIG, RETURN, ...) into single letters, by empty alpha columns.

Usage: python3 split-wordmarks.py <folder with config.png etc.> <out folder>
Writes <out>/<WORD>_<n>_<letter>.png and prints each letter's column range.
"""
import sys
from pathlib import Path
from PIL import Image

WORDS = {"config.png": "CONFIG", "return.png": "RETURN", "shutdown.png": "SHUTDOWN",
         "cancel.png": "CANCEL", "cancel-v2.png": "CANCEL", "reboot.png": "REBOOT"}


def segments(img, threshold=24, min_gap=6):
    alpha = img.getchannel("A")
    w, h = img.size
    px = alpha.load()
    filled = [any(px[x, y] > threshold for y in range(0, h, 2)) for x in range(w)]
    segs, start, gap = [], None, 0
    for x, f in enumerate(filled + [False] * (min_gap + 1)):
        if f:
            if start is None:
                start = x
            gap = 0
        elif start is not None:
            gap += 1
            if gap > min_gap:
                segs.append((start, x - gap + 1))
                start, gap = None, 0
    return segs


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for fn, word in WORDS.items():
        p = src / fn
        if not p.exists():
            continue
        img = Image.open(p).convert("RGBA")
        segs = segments(img)
        print(f"{fn}: {img.size} {len(segs)} pieces for {word} ({len(word)} letters): {segs}")
        if len(segs) == len(word):
            for n, ((a, b), ch) in enumerate(zip(segs, word)):
                img.crop((a, 0, b, img.size[1])).save(out / f"{Path(fn).stem}_{n}_{ch}.png")


if __name__ == "__main__":
    main()
