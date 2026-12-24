#!/usr/bin/env bash
# ============================================================
# CoinOPS Steam Deck - local emulator bundle build
#
# Runs Inigo's GitHub workflow (.github/workflows/CoinOPS-Emulators-x86_64.yml)
# on this machine. Like steamdeck/build.sh, the workflow file is read and its
# "run:" steps are executed in order; only the GitHub-only "uses:" steps are
# replaced (actions/checkout -> git fetch of the pinned ref; upload -> copy).
#
# Usage:
#   steamdeck/build-emulators.sh                    all cores
#   CORES="swanstation" steamdeck/build-emulators.sh   only these cores
#                                                   (names as in the step titles:
#                                                   flycast lrps2 ppsspp swanstation
#                                                   mupen64plus-next dolphin)
#   LIST_STEPS=1 steamdeck/build-emulators.sh       print the steps (after CORES filter)
#   FROM_STEP=N  steamdeck/build-emulators.sh       start at step N (keeps the workspace)
#
# Workspace: ~/CoinOPS_SD/emu-build   (the workflow's $GITHUB_WORKSPACE)
# Output:    out/CoinOPS-Emulators-x86_64-<date>[-<cores>].tar.zst
# ============================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKFLOW="$REPO_ROOT/.github/workflows/CoinOPS-Emulators-x86_64.yml"
WORKSPACE="${EMU_WORKSPACE:-$(dirname "$REPO_ROOT")/emu-build}"
OUT_DIR="$REPO_ROOT/out"
WINDOWS_OUT="/mnt/e/CoinOPS_SD/builds"
CORES="${CORES:-}"

LOG_DIR="$REPO_ROOT/build-logs/emu-$(date +%Y%m%d-%H%M%S)"
STEP_DIR="$LOG_DIR/steps"
mkdir -p "$STEP_DIR" "$WORKSPACE"

# Each workflow step becomes NN.sh (+ NN.name). Checkout steps become git fetches.
python3 - "$WORKFLOW" "$STEP_DIR" "$CORES" <<'PY'
import sys, yaml, os, shlex
wf = yaml.safe_load(open(sys.argv[1]))
out, cores = sys.argv[2], sys.argv[3].lower().split()
ALL = ["flycast", "lrps2", "ppsspp", "swanstation", "mupen64plus-next", "dolphin"]
bad = [c for c in cores if c not in ALL]
if bad:
    sys.exit("unknown core(s): %s (known: %s)" % (" ".join(bad), " ".join(ALL)))
def wanted(name):
    lname = name.lower()
    hit = [c for c in ALL if c in lname]
    return not cores or not hit or any(c in cores for c in hit)
n = 0
for job in wf["jobs"].values():
    for step in job["steps"]:
        name = step.get("name", "")
        uses = step.get("uses", "")
        w = step.get("with") or {}
        if uses.startswith("actions/upload-artifact"):
            continue                       # replaced by the copy at the end
        if not wanted(name):
            continue
        if uses.startswith("actions/checkout"):
            path = w.get("path", ".")
            repo = w.get("repository")
            if not repo:
                # The CoinOPS repo itself: only Package/ is used by this workflow.
                script = ("rm -rf %s && mkdir -p %s\n"
                          "cp -a \"$REPO_ROOT/Package\" %s/Package\n" % ((shlex.quote(path),) * 3))
            else:
                ref = w.get("ref", "HEAD")
                p, r = shlex.quote(path), shlex.quote(ref)
                script = ("if [ ! -d %s/.git ]; then rm -rf %s; git init -q %s; "
                          "git -C %s remote add origin https://github.com/%s.git; fi\n"
                          "git -C %s fetch -q --depth 1 origin %s\n"
                          "git -C %s checkout -q --force FETCH_HEAD\n"
                          "git -C %s clean -qfdx\n" % (p, p, p, p, repo, p, r, p, p))
                if w.get("submodules"):
                    script += "git -C %s submodule update -q --init --recursive --depth 1\n" % p
        elif "run" in step:
            script = step["run"]
        else:
            sys.exit("unsupported step: %r (%s)" % (name, uses))
        n += 1
        with open(os.path.join(out, "%02d.sh" % n), "w") as f:
            f.write(script)
        with open(os.path.join(out, "%02d.name" % n), "w") as f:
            f.write(name or uses)
PY

if grep -q -F '${{' "$STEP_DIR"/*.sh; then
  echo ">>> WARNING: workflow uses GitHub expressions this script doesn't replace:"
  grep -n -F '${{' "$STEP_DIR"/*.sh || true
fi

export REPO_ROOT
export GITHUB_WORKSPACE="$WORKSPACE"
export RUNNER_TEMP="$LOG_DIR/runner-temp"
export GITHUB_OUTPUT="$LOG_DIR/github-output"
export GITHUB_ENV="$LOG_DIR/github-env"
mkdir -p "$RUNNER_TEMP"; : > "$GITHUB_OUTPUT"; : > "$GITHUB_ENV"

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
  if ! (cd "$WORKSPACE" && bash --noprofile --norc -eo pipefail "$script") 2>&1 | tee "$LOG_DIR/$num.log"; then
    echo ">>> FAILED at step $((10#$num)): $name"
    echo ">>> Log: $LOG_DIR/$num.log"
    echo ">>> Resume with: FROM_STEP=$((10#$num)) CORES=\"$CORES\" steamdeck/build-emulators.sh"
    exit 1
  fi
done

[ "${LIST_STEPS:-0}" = "1" ] && exit 0

SUFFIX="$(date +%Y%m%d)"
[ -n "$CORES" ] && SUFFIX="$SUFFIX-$(echo "$CORES" | tr ' ' '+')"
mkdir -p "$OUT_DIR"
FINAL="$OUT_DIR/CoinOPS-Emulators-x86_64-$SUFFIX.tar.zst"
cp -f "$WORKSPACE/CoinOPS-Emulators-x86_64.tar.zst" "$FINAL"
if [ -d "$(dirname "$WINDOWS_OUT")" ]; then
  mkdir -p "$WINDOWS_OUT"
  cp -f "$FINAL" "$WINDOWS_OUT/"
fi

echo
echo "================================================================"
echo "EMULATOR BUNDLE COMPLETE"
echo "  Bundle:  $FINAL"
echo "  Windows: $WINDOWS_OUT/$(basename "$FINAL")"
echo "  Logs:    $LOG_DIR"
echo "================================================================"
