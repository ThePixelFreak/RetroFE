#!/bin/sh
# Print width x height and duration of a few theme preview videos (videoSD).
for f in "/mnt/e/CoinOPS_SD/FW27SD/collections/Themes/medium_artwork/videoSD/"*.mp4; do
  printf '%s  ' "$(basename "$f")"
  ffprobe -v error -select_streams v:0 -show_entries stream=width,height,codec_name:format=duration -of csv=p=0 "$f" | tr '\n' ' '
  echo
done | head -8
