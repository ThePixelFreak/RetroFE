#!/bin/sh
# Show what changed in Inigo's sdl3-port since our base (1b71c747), esp. video handoff code.
cd "$HOME/CoinOPS_SD/RetroFE" || exit 1
git fetch -q upstream
echo "upstream/sdl3-port: $(git log -1 --format='%h %ad %s' --date=short upstream/sdl3-port)"
echo "commits since 1b71c747: $(git rev-list --count 1b71c747..upstream/sdl3-port)"
git log --oneline 1b71c747..upstream/sdl3-port | head -15
echo "--- touching video/ScrollingList:"
git log --oneline 1b71c747..upstream/sdl3-port -- RetroFE/Source/Graphics/Component/ScrollingList.cpp \
    RetroFE/Source/Graphics/Component/VideoComponent.cpp RetroFE/Source/Video | head
echo "--- env var in upstream:"
git grep -n "DISABLE_PLAYLIST_HANDOFF" upstream/sdl3-port -- . | head
