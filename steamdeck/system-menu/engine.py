"""Options engine for the CoinOPS Steam Deck System Menu.

The options live in the content folder: <CoinOPS>/system-menu/options.json. Each choice is a
short list of file operations: the Linux version of what FW27's "- Advanced Configs" .bat files
do. The current choice is worked out from the files on disk, so the menu stays correct even if
a file was changed by hand or by an older script.

Operations (paths are relative to the CoinOPS folder; "{A}" repeats the operation for every
collection listed in "collections"):
  ["copy", src, dst]            copy one file
  ["delete", path]              delete one file (missing is fine)
  ["copydir", src, dst]         copy every file under src into dst (merge, overwrite)
  ["linkdir", src, dst]         like copydir, but each file becomes a relative symlink to src
                                (fast, no extra space; falls back to copying if links fail)
  ["write", path, text]         write a small text file
  ["replace", glob, old, new]   replace text in every file matching glob (detect: no file has old)
  ["ini", path, {key: value}]   set keys in a MAME-style ini ("key   value"), keeping the rest
  ["conf", path, {key: value}]  set keys in a RetroFE settings file ("key = value"); null removes
                                the key (file created if missing, deleted when empty)
Adding "nocheck" as the last item of an operation keeps it out of the detection.
  ["fixlay"]                    make MAME .lay bezel paths Linux-safe (after bezel copies)
  ["theme", script]             run a Themes-playlist script (collections/Themes/themes/*.sh)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

STATE_FILE = "user-settings/system-menu-deck.json"
MANIFEST = "system-menu/options.json"


class OptionError(Exception):
    pass


def deck_model():
    """'Galileo' = Steam Deck OLED (90 Hz), 'Jupiter' = Steam Deck LCD (60 Hz), '' = other PC."""
    try:
        return Path("/sys/class/dmi/id/product_name").read_text().strip()
    except OSError:
        return ""


def _same_file(a, b):
    try:
        sa, sb = a.stat(), b.stat()
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            ca, cb = fa.read(1 << 20), fb.read(1 << 20)
            if ca != cb:
                return False
            if not ca:
                return True


def _atomic_copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + dst.name + "-", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.chmod(tmp, 0o644)              # mkstemp makes 0600; keep normal file permissions
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _link_or_copy(src, dst):
    """Replace dst with a relative symlink to src; copy instead if the filesystem refuses links."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name("." + dst.name + ".link-tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    try:
        os.symlink(os.path.relpath(src, dst.parent), tmp)
        os.replace(tmp, dst)
        return True
    except OSError:
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        _atomic_copy(src, dst)
        return False


def _same_or_linked(src, dst):
    try:
        if dst.is_symlink():
            return dst.resolve() == src.resolve()
    except OSError:
        return False
    return _same_file(src, dst)


def _atomic_write(dst, data):
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + dst.name + "-", dir=dst.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# --- MAME bezel .lay fix (same rules as resources/fix-lay-paths.py) -----------------------
_LAY_ATTR = re.compile(rb'(\bfile\s*=\s*")([^"]+)(")')


def fix_lay(root):
    mame = root / "emulators" / "mame"
    changed = 0
    for art in sorted(d for d in os.listdir(mame) if re.fullmatch(r"artwork\d*", d)):
        art_dir = mame / art
        for game in os.listdir(art_dir):
            gdir = art_dir / game
            if not gdir.is_dir():
                continue
            files = {}
            for dp, _, fns in os.walk(gdir):
                for f in fns:
                    rel = os.path.relpath(os.path.join(dp, f), gdir).replace("\\", "/")
                    files[rel.lower()] = rel
            for lay in [v for v in files.values() if v.lower().endswith(".lay")]:
                path = gdir / lay
                data = path.read_bytes()

                def repl(m):
                    ref = m.group(2).decode("utf-8", "surrogateescape").replace("\\", "/")
                    if not ref.startswith("..") and ref not in files.values() and ref.lower() in files:
                        ref = files[ref.lower()]
                    return m.group(1) + ref.encode("utf-8", "surrogateescape") + m.group(3)

                new = _LAY_ATTR.sub(repl, data)
                if new != data:
                    _atomic_write(path, new)
                    changed += 1
    return changed


# --- MAME-style ini files: "key<spaces>value" ---------------------------------------------
def ini_values(path):
    values = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                key, _, value = line.partition(" ")
                values[key] = value.strip()
    except OSError:
        pass
    return values


def ini_set(path, settings):
    lines = path.read_bytes().decode("utf-8", "surrogateescape").splitlines(keepends=True)
    todo = dict(settings)
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        key = body.strip().partition(" ")[0]
        if key in todo and not body.lstrip().startswith("#"):
            ending = line[len(body):] or "\n"
            lines[n] = f"{key:<25} {todo.pop(key)}".rstrip() + ending
    ending = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    for key, value in todo.items():
        lines.append(f"{key:<25} {value}".rstrip() + ending)
    _atomic_write(path, "".join(lines).encode("utf-8", "surrogateescape"))


def conf_values(path):
    """Keys of a RetroFE settings file ("key = value"; '#' starts a comment). Missing file = {}."""
    values = {}
    try:
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def conf_set(path, settings):
    """Set keys in a RetroFE settings file (created if missing); a None value removes the key.
    The file is deleted when no settings are left, so RetroFE falls back to settings.conf."""
    try:
        lines = path.read_bytes().decode("utf-8", "surrogateescape").splitlines()
    except FileNotFoundError:
        lines = []
    todo = dict(settings)
    out = []
    for line in lines:
        key = line.split("#", 1)[0].partition("=")[0].strip() if "=" in line.split("#", 1)[0] else None
        if key in todo:
            value = todo.pop(key)
            if value is not None:
                out.append(f"{key} = {value}")
        else:
            out.append(line)
    out += [f"{k} = {v}" for k, v in todo.items() if v is not None]
    if any(l.split("#", 1)[0].strip() for l in out):
        _atomic_write(path, ("\n".join(out) + "\n").encode("utf-8", "surrogateescape"))
    elif path.exists():
        path.unlink()


# --- Themes-playlist scripts (cp/rm lines written by stage-fw27sd.py) ---------------------
_SH_WORD = re.compile(r"'([^']*)'|\"([^\"]*)\"|(\S+)")


def parse_theme_script(path):
    """Turn a theme .sh (only 'cp -f a b' and 'rm -f a' lines) into copy/delete operations."""
    ops = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        words = [a or b or c for a, b, c in _SH_WORD.findall(line)]
        if words[:2] == ["cp", "-f"] and len(words) == 4:
            ops.append(["copy", words[2], words[3]])
        elif words[:2] == ["rm", "-f"] and len(words) == 3:
            ops.append(["delete", words[2]])
    return ops


class Engine:
    def __init__(self, root, model=None):
        self.root = Path(root).resolve()
        self.model = deck_model() if model is None else model
        path = self.root / MANIFEST
        if not path.is_file():
            raise OptionError(f"Menu options not found: {MANIFEST}")
        self.manifest = json.loads(path.read_text(encoding="utf-8"))
        if self.manifest.get("schema") != 1:
            raise OptionError("Unsupported options.json schema.")
        self.collections = [c for c in self.manifest.get("collections", [])
                            if (self.root / "collections" / c).is_dir()]
        self.sections = []
        for section in self.manifest["sections"]:
            section = dict(section)
            if section.get("kind") == "themes":
                section["options"] = [self._theme_option(section)]
            options = []
            for opt in section.get("options", []):
                opt = dict(opt)
                opt["choices"] = [c for c in opt["choices"] if self._available(c)]
                if opt["choices"]:
                    options.append(opt)
            section["options"] = options
            self.sections.append(section)
        self.actions = {a["id"]: a for a in self.manifest.get("actions", [])}
        self.state = self._load_state()

    # --- reading ---------------------------------------------------------------------------
    def _theme_option(self, section):
        folder = self.root / section.get("folder", "collections/Themes/themes")
        # Names as written on the Themes playlist artwork (options.json "titles", e.g. qsAeon ->
        # "Quick Spin Aeon"); any theme not listed shows its item name, which is what its logo says.
        # "titles": ordered [item name, menu name] pairs (PixelFreak's names and order, 2026-12-08). Themes
        # not listed keep their item name and come after the listed ones, alphabetically.
        listed = [tuple(x) for x in section.get("titles", [])]
        titles = dict(listed)
        rank = {item: n for n, (item, _) in enumerate(listed)}
        choices = []
        for script in folder.glob("*.sh"):
            choices.append({"label": titles.get(script.stem) or script.stem, "name": script.stem,
                            "ops": [["theme", str(script.relative_to(self.root))]]})
        choices.sort(key=lambda c: (rank.get(c["name"], len(rank)), c["label"].lower()))
        return {"id": section["id"], "label": "Theme", "choices": choices, "list": True}

    def _available(self, choice):
        models = choice.get("models")
        return not models or self.model in models

    def _load_state(self):
        try:
            return json.loads((self.root / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def path(self, rel):
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise OptionError(f"Path outside the CoinOPS folder: {rel}")
        if not p.exists():
            p = self._case_insensitive(p)
        return p

    def _case_insensitive(self, p):
        """FW27 comes from Windows, where 'VBlur.png' finds 'Vblur.png'. Do the same for existing
        files; a path that really does not exist is returned unchanged."""
        parts = p.relative_to(self.root).parts
        cur = self.root
        for n, part in enumerate(parts):
            nxt = cur / part
            if not nxt.exists():
                try:
                    match = next((c for c in os.listdir(cur) if c.lower() == part.lower()), None)
                except OSError:
                    match = None
                if match is None:
                    return p
                nxt = cur / match
            cur = nxt
        return cur

    def ops_for(self, choice):
        ops = choice.get("ops_by_model", {}).get(self.model) or choice.get("ops_by_model", {}).get("default") \
            if "ops_by_model" in choice else choice.get("ops", [])
        out = []
        for op in ops:
            if op[0] == "theme":
                out.extend(parse_theme_script(self.path(op[1])))
                continue
            if any("{A}" in str(x) for x in op):
                for c in self.collections:
                    expanded = [str(x).replace("{A}", c) for x in op]
                    # Not every collection has every file (e.g. ArcadeMicroscopic has no
                    # favoritesbackup.txt): skip that collection instead of failing.
                    if expanded[0] in ("copy", "copydir") and not self.path(expanded[1]).exists():
                        continue
                    if expanded[0] in ("delete", "write") and not self.path(expanded[1]).parent.is_dir():
                        continue
                    out.append(expanded)
            else:
                out.append(list(op))
        return out

    def _matches(self, ops):
        checked = 0
        for op in ops:
            kind = op[0]
            if op[-1] == "nocheck":
                continue
            if kind == "ini":
                current = ini_values(self.path(op[1]))
                if any(current.get(k) != str(v) for k, v in op[2].items()):
                    return False
                checked += 1
            elif kind == "conf":
                current = conf_values(self.path(op[1]))
                for k, v in op[2].items():
                    if (k in current) if v is None else (current.get(k) != str(v)):
                        return False
                checked += 1
            elif kind == "copy":
                if not _same_file(self.path(op[1]), self.path(op[2])):
                    return False
                checked += 1
            elif kind == "delete":
                if self.path(op[1]).exists():
                    return False
                checked += 1
            elif kind == "write":
                p = self.path(op[1])
                if not p.is_file() or p.read_bytes() != op[2].encode("utf-8"):
                    return False
                checked += 1
            elif kind == "replace":
                # Active only if no matching file still contains the old text (e.g. per-game MAME
                # cfg files that override the starting bezel in mame.ini).
                old = op[2].encode("utf-8")
                for p in self.root.glob(op[1]):
                    try:
                        if p.is_file() and old in p.read_bytes():
                            return False
                    except OSError:
                        pass
                checked += 1
            elif kind in ("copydir", "linkdir"):
                src, dst = self.path(op[1]), self.path(op[2])
                files = sorted(p for p in src.rglob("*") if p.is_file() and p.suffix.lower() != ".lay")
                if not files:
                    continue
                step = max(1, len(files) // 24)   # sample: big bezel sets have ~2000 files
                for f in files[::step]:
                    if not _same_or_linked(f, dst / f.relative_to(src)):
                        return False
                checked += 1
        return checked > 0

    def current(self, option):
        """Index of the active choice, or None when the files match no choice ("Custom")."""
        choices = option["choices"]
        saved = self.state.get(option["id"])
        matching = [n for n, c in enumerate(choices) if self._matches(self.ops_for(c))]
        for n in matching:
            if choices[n]["label"] == saved:
                return n
        return matching[0] if matching else None

    def option(self, option_id):
        for s in self.sections:
            for o in s["options"]:
                if o["id"] == option_id:
                    return o
        raise KeyError(option_id)

    # --- writing ---------------------------------------------------------------------------
    def _run(self, op, progress):
        kind = op[0]
        if op[-1] == "nocheck":
            op = op[:-1]
        if kind == "ini":
            p = self.path(op[1])
            if not p.is_file():
                raise OptionError(f"Missing file: {op[1]}")
            ini_set(p, {k: str(v) for k, v in op[2].items()})
        elif kind == "conf":
            conf_set(self.path(op[1]), op[2])
        elif kind == "copy":
            src = self.path(op[1])
            if not src.is_file():
                raise OptionError(f"Missing file: {op[1]}")
            _atomic_copy(src, self.path(op[2]))
        elif kind == "delete":
            p = self.path(op[1])
            if p.is_file():
                p.unlink()
        elif kind == "write":
            _atomic_write(self.path(op[1]), op[2].encode("utf-8"))
        elif kind == "copydir":
            src, dst = self.path(op[1]), self.path(op[2])
            if not src.is_dir():
                raise OptionError(f"Missing folder: {op[1]}")
            files = [p for p in src.rglob("*") if p.is_file()]
            for n, f in enumerate(files, 1):
                _atomic_copy(f, dst / f.relative_to(src))
                if progress and n % 50 == 0:
                    progress(f"Copying {op[1].split('/')[-1]}: {n} of {len(files)} files")
        elif kind == "linkdir":
            src, dst = self.path(op[1]), self.path(op[2])
            if not src.is_dir():
                raise OptionError(f"Missing folder: {op[1]}")
            files = [p for p in src.rglob("*") if p.is_file()]
            for n, f in enumerate(files, 1):
                target = dst / f.relative_to(src)
                if f.suffix.lower() == ".lay":
                    _atomic_copy(f, target)       # .lay files get edited by fixlay: keep real copies
                else:
                    _link_or_copy(f, target)
                if progress and n % 200 == 0:
                    progress(f"Linking {op[1].split('/')[-1]}: {n} of {len(files)} files")
        elif kind == "replace":
            for p in sorted(self.root.glob(op[1])):
                if p.is_file():
                    data = p.read_bytes()
                    new = data.replace(op[2].encode("utf-8"), op[3].encode("utf-8"))
                    if new != data:
                        _atomic_write(p, new)
        elif kind == "fixlay":
            if progress:
                progress("Checking bezel layouts…")
            fix_lay(self.root)
        elif kind == "run":
            subprocess.run(["/bin/sh", str(self.path(op[1]))], cwd=self.root, check=True, timeout=600)
        else:
            raise OptionError(f"Unknown operation: {kind}")

    def apply(self, changes, progress=None):
        """changes: {option_id: choice index}. Applies in manifest order; saves the state file."""
        state = dict(self.state)
        order = [o["id"] for s in self.sections for o in s["options"]]
        for option_id in sorted(changes, key=order.index):
            option = self.option(option_id)
            choice = option["choices"][changes[option_id]]
            if progress:
                progress(f"{option['label']}: {choice['label']}")
            print(f"apply {option_id} = {choice['label']}", file=sys.stderr, flush=True)
            for op in self.ops_for(choice):
                self._run(op, progress)
            state[option_id] = choice["label"]
        _atomic_write(self.root / STATE_FILE, (json.dumps(state, indent=2) + "\n").encode("utf-8"))
        self.state = state

    def reapply(self, progress=None):
        """Write the files of every setting's current choice again (fixes files changed outside the
        menu, e.g. by MAME or a content update). Settings that match no choice ("Custom") are left
        alone. Returns how many settings were re-applied."""
        changes = {}
        for s in self.sections:
            for o in s["options"]:
                n = self.current(o)
                if n is not None:
                    changes[o["id"]] = n
        self.apply(changes, progress)
        return len(changes)

    def run_action(self, action_id, progress=None):
        action = self.actions[action_id]
        for op in self.ops_for(action):
            self._run(op, progress)


def main():
    """Command line check: python3 engine.py <CoinOPS folder>  (prints the detected choices)."""
    import sys
    eng = Engine(sys.argv[1], model=sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"model={eng.model or '?'}  collections={','.join(eng.collections)}")
    for s in eng.sections:
        print(f"[{s['title']}]")
        for o in s["options"]:
            n = eng.current(o)
            print(f"  {o['label']:<34} {o['choices'][n]['label'] if n is not None else 'Inconsistent (matches no choice)'}")


if __name__ == "__main__":
    main()
