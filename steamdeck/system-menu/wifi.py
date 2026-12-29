"""Wi-Fi for the CoinOPS System Menu on Anbernic handhelds (ROCKNIX base, task 5.12).

ROCKNIX runs NetworkManager (iwd backend); its old EmulationStation Wi-Fi screen is gone, so the
System Menu does the job. Same approach as Inigo's ARISE Micro network screen (nmcli, terse output,
passwords never in command arguments), written for a root session:
  - a new network is saved as a NetworkManager keyfile (mode 600) and loaded with nmcli;
  - Wi-Fi on/off uses ROCKNIX's own wifictl + the wifi.enabled setting, so a reboot keeps it.
"""
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

CONNECTIONS = Path("/storage/.config/NetworkManager/system-connections")


def available():
    """Only on the handheld image: needs nmcli and root (not in the Steam Deck Flatpak)."""
    return bool(shutil.which("nmcli")) and not os.environ.get("FLATPAK_ID") and os.geteuid() == 0


def device():
    for name in sorted(os.listdir("/sys/class/net")):
        if name.startswith("wlan"):
            return name
    return None


def _fields(line):
    """Split one line of `nmcli -t --escape yes` output on unescaped colons."""
    out, value, esc = [], "", False
    for ch in line:
        if esc:
            value += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(value)
            value = ""
        else:
            value += ch
    return out + [value]


def nm(*args, timeout=20):
    r = subprocess.run(["nmcli", *args], capture_output=True, text=True, errors="replace",
                       timeout=timeout, env=dict(os.environ, LC_ALL="C"))
    if r.returncode:
        raise RuntimeError(_friendly(r.stderr.strip()) or "NetworkManager could not do that.")
    return r.stdout.strip()


def _friendly(err):
    low = err.lower()
    if "secrets were required" in low or "802-1x" in low or "psk" in low and "invalid" in low:
        return "Wrong password, or the network refused it."
    if "no network with ssid" in low:
        return "That network is out of range now. Scan again."
    if "timeout" in low or "timed out" in low:
        return "The network did not answer in time. Try again."
    return err.splitlines()[-1] if err else ""


def radio_on():
    for r in Path("/sys/class/rfkill").glob("rfkill*"):
        try:
            if (r / "type").read_text().strip() == "wlan":
                return (r / "soft").read_text().strip() == "0" and (r / "hard").read_text().strip() == "0"
        except OSError:
            pass
    return True


def set_radio(on):
    """Like ROCKNIX's old Wi-Fi switch: store wifi.enabled (read at boot) and switch the radio."""
    value = "1" if on else "0"
    subprocess.run(["bash", "-c", '. /etc/profile; set_setting wifi.enabled "$1"', "_", value],
                   capture_output=True, timeout=10)
    subprocess.run(["wifictl", "enable" if on else "disable"], capture_output=True, timeout=30)


def status():
    """(state, connection name, IPv4 address) of the Wi-Fi device."""
    dev = device()
    if not dev:
        return ("No Wi-Fi hardware", "", "")
    state = name = ip = ""
    for line in nm("-t", "--escape", "yes", "-f", "GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS",
                   "device", "show", dev).splitlines():
        key, _, value = line.partition(":")
        value = "".join(_fields(value)) if "\\" in value else value
        if key == "GENERAL.STATE":
            state = re.sub(r"^\d+\s*\((.*)\)$", r"\1", value)
        elif key == "GENERAL.CONNECTION":
            name = value
        elif key.startswith("IP4.ADDRESS") and not ip:
            ip = value.split("/")[0]
    return (state, name, ip)


def saved_profiles():
    """SSID -> list of saved connection UUIDs."""
    out = {}
    for line in nm("-t", "--escape", "yes", "-f", "UUID,TYPE", "connection", "show").splitlines():
        row = _fields(line)
        if len(row) == 2 and row[1] == "802-11-wireless":
            ssid = nm("--escape", "no", "-g", "802-11-wireless.ssid", "connection", "show", "uuid", row[0])
            out.setdefault(ssid, []).append(row[0])
    return out


def scan(rescan=True):
    """Visible networks, connected first, then strongest. One entry per name."""
    dev = device()
    if not dev:
        return []
    saved = saved_profiles()
    nets = {}
    out = nm("-t", "--escape", "yes", "-f", "SSID,SIGNAL,SECURITY,IN-USE", "device", "wifi", "list",
             "ifname", dev, "--rescan", "yes" if rescan else "no", timeout=30)
    for line in out.splitlines():
        row = _fields(line)
        if len(row) != 4 or not row[0] or not row[1].isdigit():
            continue
        ssid, signal, security, in_use = row
        enterprise = "802.1X" in security or "EAP" in security
        key = ("sae" if "WPA3" in security and "WPA2" not in security and "WPA1" not in security
               else "wpa-psk" if "WPA" in security else "")
        entry = dict(ssid=ssid, signal=int(signal), security=security or "Open", key=key,
                     connected=in_use == "*", saved=saved.get(ssid, []),
                     unsupported=enterprise or "WEP" in security)
        old = nets.get(ssid)
        if old is None or entry["connected"] or (not old["connected"] and entry["signal"] > old["signal"]):
            nets[ssid] = entry
    return sorted(nets.values(), key=lambda n: (not n["connected"], -n["signal"], n["ssid"].lower()))


def _active_uuid(dev):
    for line in nm("-t", "--escape", "yes", "-f", "UUID,DEVICE", "connection", "show", "--active").splitlines():
        row = _fields(line)
        if len(row) == 2 and row[1] == dev:
            return row[0]
    return None


def _keyfile_value(text):
    """Escape a string for a GKeyFile (NetworkManager keyfile) value."""
    text = text.replace("\\", "\\\\").replace("\t", "\\t")
    if text.startswith(" "):
        text = "\\s" + text[1:]
    return text


def _write_profile(ssid, key, password):
    """Save a new Wi-Fi profile as a root-only keyfile; return (uuid, path). No secrets in argv."""
    cid = str(uuid.uuid4())
    CONNECTIONS.mkdir(parents=True, exist_ok=True)
    path = CONNECTIONS / f"coinops-{cid}.nmconnection"
    ssid_bytes = "".join(f"{b};" for b in ssid.encode("utf-8"))      # byte list: safe for any name
    lines = ["[connection]", f"id=CoinOPS - {_keyfile_value(ssid)}", f"uuid={cid}", "type=wifi",
             "autoconnect=true", "", "[wifi]", "mode=infrastructure", f"ssid={ssid_bytes}", ""]
    if key:
        lines += ["[wifi-security]", f"key-mgmt={key}", f"psk={_keyfile_value(password)}", ""]
    lines += ["[ipv4]", "method=auto", "", "[ipv6]", "addr-gen-mode=default", "method=auto", ""]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return cid, path


def connect(net, password=None):
    """Connect to a scanned network. Saved network + no password: use the saved profile.

    A new password makes a new profile; it replaces older profiles for the same name only after
    the connection works. On failure the new profile is removed and the old network comes back.
    """
    dev = device()
    ssid = net["ssid"]
    if net.get("unsupported"):
        raise RuntimeError("This network needs enterprise or WEP security; not supported here.")
    if password is not None and (any(c in password for c in "\r\n\0") or
                                 net["key"] and not 8 <= len(password.encode("utf-8")) <= 63):
        raise RuntimeError("Wi-Fi passwords are 8 to 63 characters long.")
    previous = _active_uuid(dev)
    if password is None:
        last = None
        for cid in net.get("saved", []):
            try:
                nm("--wait", "45", "connection", "up", "uuid", cid, "ifname", dev, timeout=55)
                _pin()
                return f"Connected to {ssid}."
            except Exception as exc:
                last = exc
        raise last or RuntimeError("No saved password for this network.")
    cid, path = _write_profile(ssid, net["key"], password)
    try:
        nm("connection", "load", str(path))
        nm("--wait", "45", "connection", "up", "uuid", cid, "ifname", dev, timeout=55)
    except Exception as exc:
        try:
            nm("connection", "delete", "uuid", cid)
        except Exception:
            path.unlink(missing_ok=True)
        if previous and previous != cid:
            try:
                nm("--wait", "20", "connection", "up", "uuid", previous, timeout=30)
            except Exception:
                pass
        msg = str(exc).replace(password, "[hidden]") if password else str(exc)
        raise RuntimeError(msg) from None
    for old in net.get("saved", []):            # the new password works: drop the old profiles
        try:
            nm("connection", "delete", "uuid", old)
        except Exception:
            pass
    _pin()
    return f"Connected to {ssid}."


def _pin():
    """ROCKNIX: prefer the network in use after sleep/resume."""
    subprocess.run(["wifictl", "pin"], capture_output=True, timeout=30)


def disconnect():
    dev = device()
    if dev:
        nm("device", "disconnect", dev)


def forget(net):
    for cid in net.get("saved", []):
        nm("connection", "delete", "uuid", cid)
