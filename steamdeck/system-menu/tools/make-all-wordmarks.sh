#!/bin/sh
# Make the three home-screen wordmarks (CONFIG, RETURN, EXIT) in the same style and install them.
# Style: CoinOPS logo ("- Helpers/CoinOPS Logo.png"), font SEGA.TTF. PixelFreak chose this look 2026-12-01.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ASSETS="$HERE/../assets"
HELP="/mnt/d/Forgotten Worlds 2027/- Helpers"
OUT=/mnt/e/CoinOPS_SD/resources/system-menu-assets
mkdir -p "$OUT" "$ASSETS/inigo-original"
for f in config.png return.png; do               # keep Inigo's originals once
    [ -f "$ASSETS/inigo-original/$f" ] || cp "$ASSETS/$f" "$ASSETS/inigo-original/$f"
done
for word in CONFIG RETURN EXIT; do
    lower=$(echo "$word" | tr 'A-Z' 'a-z')
    python3 "$HERE/make-wordmark.py" "$HELP/Fonts/SEGA.TTF" "$HELP/CoinOPS Logo.png" "$OUT/$lower.png" "$word" \
        | tee "$OUT/$lower.txt"
done
python3 - "$OUT" "$ASSETS" <<'EOF'
import json, re, shutil, sys
out, assets = sys.argv[1], sys.argv[2]
b = json.load(open(f"{assets}/wordmark-bounds.json"))
for w in ("config", "return", "exit"):
    m = re.search(r"bounds \[(\d+), (\d+), (\d+), (\d+)\]", open(f"{out}/{w}.txt").read())
    b[f"{w}.png"] = [int(x) for x in m.groups()]
    shutil.copyfile(f"{out}/{w}.png", f"{assets}/{w}.png")
json.dump(b, open(f"{assets}/wordmark-bounds.json", "w"), indent=2)
print(b)
EOF
