#!/bin/sh
# From WSL/Linux: compile theme_video_native.so inside the Freedesktop 26.08 SDK (same FFmpeg as the runtime).
set -eu
D=$(cd "$(dirname "$0")/.." && pwd)
sed -i 's/\r$//' "$D/native/build.sh"
flatpak run --user --filesystem="$D" --command=sh org.freedesktop.Sdk//26.08 "$D/native/build.sh"
