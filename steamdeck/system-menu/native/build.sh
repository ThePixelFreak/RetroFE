#!/bin/sh
# Build theme_video_native.so (Inigo's FFmpeg preview decoder) against the Flatpak runtime's FFmpeg.
# Run inside org.freedesktop.Sdk//26.08:  flatpak run --command=sh org.freedesktop.Sdk//26.08 native/build.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cc -O2 -fPIC -shared -Wall -Wextra "$here/theme_video_native.c" -o "$here/../theme_video_native.so" \
    $(pkg-config --cflags --libs libavformat libavcodec libavutil libswscale)
ls -la "$here/../theme_video_native.so"
