#!/usr/bin/env bash
# ============================================================
# CoinOPS Steam Deck - local build
#
# Runs Inigo's GitHub workflow (.github/workflows/coinops-flatpak-native.yml)
# on this machine instead of on a GitHub runner.
#
# The workflow file itself is read and its "run:" steps are executed in
# order, so merging upstream sdl3-port changes into this branch updates the
# build automatically. Only the "uses:" steps (checkout / upload) are
# replaced here, because they are GitHub-only actions.
#
# Usage:
#   steamdeck/build.sh                 full build
#   SKIP_FETCH=1 steamdeck/build.sh    don't update MAME/Supermodel sources
#   LIST_STEPS=1 steamdeck/build.sh    just print the workflow steps
#   FROM_STEP=N  steamdeck/build.sh    start at step number N
#   APP_ID=...   steamdeck/build.sh    app ID (default org.coinops.SteamDeck)
#
# Output: out/CoinOPS-Runtime-SteamDeck-<version>-x86_64.flatpak
# Logs:   build-logs/<date>/
# ============================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKFLOW="$REPO_ROOT/.github/workflows/coinops-flatpak-native.yml"
OUT_DIR="$REPO_ROOT/out"
WINDOWS_OUT="/mnt/e/CoinOPS_SD/builds"   # copy for easy access from Windows
BUNDLE_NAME="CoinOPS-Runtime-Native-x86_64.flatpak"

MAME_URL="https://github.com/CoinOPS-Official/MAME-FFMpeg.git"
SUPERMODEL_URL="https://github.com/inigomonyota/Supermodel.git"

cd "$REPO_ROOT"

# ------------------------------------------------------------
# Read branch names from the workflow so they stay in sync
# ------------------------------------------------------------
read_ref() {
  python3 - "$WORKFLOW" "$1" <<'PY'
import sys, yaml
wf = yaml.safe_load(open(sys.argv[1]))
for job in wf["jobs"].values():
    for step in job["steps"]:
        w = step.get("with") or {}
        if w.get("repository") == sys.argv[2]:
            print(w["ref"]); sys.exit(0)
sys.exit("ref for %s not found in workflow" % sys.argv[2])
PY
}
MAME_REF="$(read_ref CoinOPS-Official/MAME-FFMpeg)"
SUPERMODEL_REF="$(read_ref inigomonyota/Supermodel)"

# ------------------------------------------------------------
# Replacement for the actions/checkout steps
# ------------------------------------------------------------
fetch_source() {
  local dir="$1" url="$2" ref="$3"
  if [ ! -d "$dir/.git" ]; then
    echo ">>> Cloning $dir ($ref)"
    git clone --depth 1 --branch "$ref" "$url" "$dir"
  else
    echo ">>> Updating $dir ($ref)"
    git -C "$dir" fetch --depth 1 origin "$ref"
    git -C "$dir" checkout -B "$ref" FETCH_HEAD
  fi
}

if [ "${SKIP_FETCH:-0}" != "1" ] && [ "${LIST_STEPS:-0}" != "1" ]; then
  git submodule update --init --recursive
  fetch_source MAME "$MAME_URL" "$MAME_REF"
  fetch_source Supermodel "$SUPERMODEL_URL" "$SUPERMODEL_REF"
fi

# ------------------------------------------------------------
# Version string: <retrofe-describe>-sd.<date>
# ------------------------------------------------------------
VERSION="$(git describe --tags --always --dirty 2>/dev/null || git rev-parse --short HEAD)"
VERSION="${VERSION}-sd.$(date +%Y%m%d)"
echo ">>> Build version: $VERSION"

# ------------------------------------------------------------
# Run the workflow's "run:" steps
# ------------------------------------------------------------
LOG_DIR="$REPO_ROOT/build-logs/$(date +%Y%m%d-%H%M%S)"
STEP_DIR="$LOG_DIR/steps"
mkdir -p "$STEP_DIR"

# App ID: Inigo uses org.coinops.Runtime. Our builds get their own ID so
# they install side by side with his (his Steam shortcut doesn't pass
# --system, so a --user install with the same ID would take it over).
# The manifest *file name* org.coinops.Runtime.yml is left as-is.
APP_ID="${APP_ID:-org.coinops.SteamDeck}"
echo ">>> App ID: $APP_ID"

python3 - "$WORKFLOW" "$STEP_DIR" "$APP_ID" <<'PY'
import sys, yaml, os
wf = yaml.safe_load(open(sys.argv[1]))
out = sys.argv[2]
app_id = sys.argv[3]
def rename(s):
    keep = "\0MANIFEST\0"
    s = s.replace("org.coinops.Runtime.yml", keep)
    s = s.replace("org.coinops.Runtime", app_id)
    # GitHub runner expression -> local variable (exported below)
    s = s.replace("${{ runner.temp }}", "$RUNNER_TEMP")
    return s.replace(keep, "org.coinops.Runtime.yml")
# Steam Deck additions, run at the end of these workflow steps:
#  - our launcher (RetroFE -> System Menu loop) replaces the generated one
#  - the System Menu module is appended to the generated manifest
EXTRA = {
    "Create Flatpak metadata":
        "\n# --- Steam Deck (steamdeck/build.sh) ---\n"
        "cp steamdeck/coinops-launcher Packaging/Flatpak/coinops-launcher\n"
        "chmod +x Packaging/Flatpak/coinops-launcher\n"
        "echo 'Steam Deck: launcher with System Menu installed'\n",
    "Create native Flatpak manifest":
        "\n# --- Steam Deck (steamdeck/build.sh) ---\n"
        "cat steamdeck/manifest-additions.yml >> org.coinops.Runtime.yml\n"
        "echo 'Steam Deck: System Menu module appended to the manifest'\n",
}
found = set()
n = 0
for job in wf["jobs"].values():
    for step in job["steps"]:
        if "run" not in step:
            continue
        n += 1
        name = step.get("name", "step %d" % n)
        script = rename(step["run"])
        if name in EXTRA:
            script = script.rstrip("\n") + "\n" + EXTRA[name]
            found.add(name)
        with open(os.path.join(out, "%02d.sh" % n), "w") as f:
            f.write(script)
        with open(os.path.join(out, "%02d.name" % n), "w") as f:
            f.write(name)
missing = set(EXTRA) - found
if missing:
    sys.exit("Steam Deck additions: workflow step(s) not found (renamed upstream?): " + ", ".join(sorted(missing)))
PY

# Steps that may fail without stopping the build (they need a desktop
# session / D-Bus that WSL doesn't have). Matched against the step name.
WARN_ONLY_REGEX="${WARN_ONLY_REGEX:-^Smoke test}"

# Stand-ins for the GitHub runner's temp folder and step-output files.
export RUNNER_TEMP="$LOG_DIR/runner-temp"
export GITHUB_OUTPUT="$LOG_DIR/github-output"
export GITHUB_ENV="$LOG_DIR/github-env"
mkdir -p "$RUNNER_TEMP"; : > "$GITHUB_OUTPUT"; : > "$GITHUB_ENV"
if grep -q -F '${{' "$STEP_DIR"/*.sh; then
  echo ">>> WARNING: workflow uses GitHub expressions this script doesn't replace:"
  grep -n -F '${{' "$STEP_DIR"/*.sh || true
fi

FROM_STEP="${FROM_STEP:-1}"
for script in "$STEP_DIR"/*.sh; do
  num="$(basename "$script" .sh)"
  name="$(cat "$STEP_DIR/$num.name")"
  if [ "${LIST_STEPS:-0}" = "1" ]; then
    echo "$((10#$num)). $name"
    continue
  fi
  if [ "$((10#$num))" -lt "$FROM_STEP" ]; then
    echo ">>> [skip] $((10#$num)). $name"
    continue
  fi
  echo
  echo "################################################################"
  echo ">>> STEP $((10#$num)): $name   ($(date +%H:%M:%S))"
  echo "################################################################"
  # Same shell GitHub Actions uses for "run:" steps.
  if ! bash --noprofile --norc -eo pipefail "$script" 2>&1 | tee "$LOG_DIR/$num.log"; then
    if [[ "$name" =~ $WARN_ONLY_REGEX ]]; then
      echo ">>> WARNING: step '$name' failed (allowed). See $LOG_DIR/$num.log"
    else
      echo ">>> FAILED at step $((10#$num)): $name"
      echo ">>> Log: $LOG_DIR/$num.log"
      echo ">>> Resume with: FROM_STEP=$((10#$num)) SKIP_FETCH=1 steamdeck/build.sh"
      exit 1
    fi
  fi
done

[ "${LIST_STEPS:-0}" = "1" ] && exit 0

# ------------------------------------------------------------
# Versioned copy of the bundle
# ------------------------------------------------------------
mkdir -p "$OUT_DIR"
FINAL="$OUT_DIR/CoinOPS-Runtime-SteamDeck-${VERSION}-x86_64.flatpak"
cp -f "$BUNDLE_NAME" "$FINAL"
echo "$VERSION" > "$OUT_DIR/LATEST_VERSION"
if [ -d "$(dirname "$WINDOWS_OUT")" ]; then
  mkdir -p "$WINDOWS_OUT"
  cp -f "$FINAL" "$WINDOWS_OUT/"
fi

echo
echo "================================================================"
echo "BUILD COMPLETE"
echo "  Bundle:  $FINAL"
echo "  Windows: $WINDOWS_OUT/$(basename "$FINAL")"
echo "  Logs:    $LOG_DIR"
echo "================================================================"
