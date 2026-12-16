from __future__ import annotations

import contextlib
import os
import pty
import re
import select
import subprocess
import threading
import time

_ANSI = re.compile(r"\x1b\[[0-9;]*[mKABCDHJ]|\r")
_HEX_NAME = re.compile(r"^[0-9A-Fa-f:_\-]+$")

# Instax Square Link BLE address prefix (IOS personality)
_INSTAX_IOS_PREFIX = "FA:AB:BC:"
# Corresponding Classic BT address prefix (Android/RFCOMM personality)
_INSTAX_ANDROID_PREFIX = "88:B4:36:"


def is_instax(device: dict) -> bool:
    """Return True if device is an Instax printer (name starts with INSTAX-)."""
    return device.get("name", "").upper().startswith("INSTAX-")


def instax_classic_addr(ios_mac: str) -> str:
    """Derive the Classic BT (RFCOMM) address from the BLE IOS address.

    Fujifilm firmware convention: FA:AB:BC:xx:xx:xx → 88:B4:36:xx:xx:xx.
    The last three octets are the same across both personalities.
    """
    suffix = ios_mac.upper()[len(_INSTAX_IOS_PREFIX):]
    return _INSTAX_ANDROID_PREFIX + suffix


def _is_real_name(name: str, mac: str) -> bool:
    """Return True only for human-readable device names."""
    if not name or len(name) < 3:
        return False
    if name.upper() == mac:
        return False
    if name.startswith("(") and name.endswith(")"):  # BlueZ placeholders: (unknown), (random), etc.
        return False
    if _HEX_NAME.match(name):  # anonymous BLE devices broadcast hex strings as names
        return False
    return True


@contextlib.contextmanager
def auto_accept_agent():
    """Run a bluetoothctl agent that answers yes to pairing confirmations.

    The Instax asks to confirm a passkey whenever an RFCOMM connection opens.
    With no agent registered, BlueZ refuses ("No agent available") and connect()
    fails with EACCES. Scoped to the connection so the Pi isn't left accepting
    pairings from any nearby device.
    """
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"],
        stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)
    stop = threading.Event()

    def answer_prompts() -> None:
        buf = ""
        while not stop.is_set():
            try:
                ready, _, _ = select.select([master_fd], [], [], 0.2)
            except (ValueError, OSError):
                break
            if not ready:
                continue
            try:
                chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
            except OSError:
                break
            buf = (buf + _ANSI.sub("", chunk))[-512:]
            if "(yes/no)" in buf:
                os.write(master_fd, b"yes\n")
                buf = ""

    reader = threading.Thread(target=answer_prompts, daemon=True)
    reader.start()
    try:
        for cmd in ("agent NoInputNoOutput", "default-agent"):
            os.write(master_fd, (cmd + "\n").encode())
            time.sleep(0.5)
        yield
    finally:
        stop.set()
        try:
            os.write(master_fd, b"quit\n")
        except OSError:
            pass
        reader.join(timeout=1)
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        try:
            os.close(master_fd)
        except OSError:
            pass


def _pty_session(commands: list[str], read_duration: float = 0.0) -> str:
    """Run bluetoothctl in a PTY, send commands, collect output.

    Using a PTY makes bluetoothctl flush output line-by-line (as it would on a
    real terminal) instead of block-buffering into the pipe.
    """
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"],
        stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    output_parts: list[str] = []
    deadline = time.monotonic() + read_duration + len(commands) * 0.1

    try:
        for cmd in commands:
            os.write(master_fd, (cmd + "\n").encode())
            time.sleep(0.1)

        if read_duration > 0:
            deadline = time.monotonic() + read_duration
            while time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                try:
                    ready, _, _ = select.select([master_fd], [], [], min(remaining, 0.5))
                except (ValueError, OSError):
                    break
                if not ready:
                    continue
                try:
                    chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
                    output_parts.append(_ANSI.sub("", chunk))
                except OSError:
                    break

        os.write(master_fd, b"quit\n")
        time.sleep(0.2)
    except OSError:
        pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        try:
            os.close(master_fd)
        except OSError:
            pass

    return "".join(output_parts)


# Bluetooth Class of Device: major class Audio/Video (0x04), and its minor
# classes that are something to listen on (not a microphone, TV or camera).
_AV_MAJOR = 0x04
_AV_LISTEN_MINORS = {1, 2, 5, 6, 7, 8, 10}   # headset, hands-free, loudspeaker,
#                                             headphones, portable, car, HiFi


def is_audio_info(info: str) -> bool:
    """Whether `bluetoothctl info` output describes a speaker or headphones:
    an audio icon, an Audio Sink profile, or an audio Class of Device."""
    if re.search(r"^\s*Icon: audio-", info, re.M) or "Audio Sink" in info:
        return True
    m = re.search(r"^\s*Class: (0x[0-9A-Fa-f]+)", info, re.M)
    if m:
        cod = int(m.group(1), 16)
        return (cod >> 8) & 0x1F == _AV_MAJOR and (cod >> 2) & 0x3F in _AV_LISTEN_MINORS
    return False


def _info(mac: str) -> str:
    try:
        return subprocess.run(["bluetoothctl", "info", mac],
                              capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def scan_devices(timeout: int = 10, until=None, details: bool = False) -> list[dict]:
    """Scan for nearby Bluetooth devices actively advertising right now.

    until: called with each name as it's found; the scan stops early once it
    returns True (Pair Printer stops at the first INSTAX).
    details: also say whether each one is a speaker ("audio"), for Pair Speaker.
    """
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"],
        stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    found: dict[str, str] = {}
    non_connectable: set[str] = set()  # beacons: Connectable: no
    buf = ""
    deadline = time.monotonic() + timeout

    try:
        os.write(master_fd, b"power on\n")
        time.sleep(0.3)
        os.write(master_fd, b"scan on\n")

        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                ready, _, _ = select.select([master_fd], [], [], min(remaining, 0.5))
            except (ValueError, OSError):
                break
            if not ready:
                continue
            try:
                chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
            except OSError:
                break
            buf += _ANSI.sub("", chunk)
            *lines, buf = buf.split("\n")
            for line in lines:
                # [NEW] = first time seen; [CHG] = already known, actively advertising
                m = re.search(r"\[(?:NEW|CHG)\] Device ([0-9A-Fa-f:]{17})", line)
                if m:
                    mac = m.group(1).upper()
                    if mac not in found:
                        found[mac] = ""
                # [NEW] carries the name inline; [CHG] must say "Name:" or "Alias:" explicitly.
                # Accepting any [CHG] payload captures RSSI/TxPower/etc as fake names.
                m = re.search(r"\[NEW\] Device ([0-9A-Fa-f:]{17}) (.+)", line)
                if not m:
                    m = re.search(r"\[CHG\] Device ([0-9A-Fa-f:]{17}) (?:Name|Alias): (.+)", line)
                if m:
                    mac = m.group(1).upper()
                    name = m.group(2).strip()
                    if name:
                        found[mac] = name
                        if until is not None and until(name):
                            deadline = time.monotonic()      # got what we came for
                # Beacons advertise Connectable: no — exclude them regardless of name.
                # Classic BT devices (speakers etc.) don't emit this property at all,
                # so we only exclude on an explicit no rather than requiring yes.
                m = re.search(r"\[CHG\] Device ([0-9A-Fa-f:]{17}) Connectable: no", line)
                if m:
                    non_connectable.add(m.group(1).upper())

        os.write(master_fd, b"scan off\n")
        time.sleep(0.2)
        os.write(master_fd, b"quit\n")
        time.sleep(0.2)
    except OSError:
        pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        try:
            os.close(master_fd)
        except OSError:
            pass

    # For MACs with no resolved name yet (and for every one, with details),
    # query bluetoothctl info
    audio: dict[str, bool] = {}
    for mac in list(found):
        if mac in non_connectable:
            continue
        if not details and _is_real_name(found[mac], mac):
            continue
        info = _info(mac)
        if details:
            audio[mac] = is_audio_info(info)
        if not _is_real_name(found[mac], mac):
            for line in info.splitlines():
                m = re.search(r"Name: (.+)", line)
                if m:
                    candidate = m.group(1).strip()
                    if _is_real_name(candidate, mac):
                        found[mac] = candidate
                    break

    devices = []
    for mac, name in found.items():
        if not _is_real_name(name, mac) or mac in non_connectable:
            continue
        device = {"mac": mac, "name": name}
        if details:
            device["audio"] = audio.get(mac, False)
        devices.append(device)
    return devices


def pair_and_configure(mac: str, connect: bool = True) -> None:
    """Pair, trust, and (optionally) connect to a Bluetooth device.

    Scan must remain active during pairing so BlueZ can reach the device.
    Auto-confirms passkey prompts (numeric comparison pairing).
    Pass connect=False for devices with no BlueZ profile to connect, like the
    Instax printer — it's reached over a raw RFCOMM socket at print time, and
    `bluetoothctl connect` fails on it with NotAvailable.
    """
    pair_out = _pair_interactive(mac)
    print(f"[bluetooth] pair output:\n{pair_out}", flush=True)
    already_paired = "AlreadyExists" in pair_out
    if not already_paired and (
        "Failed to pair" in pair_out or "not available" in pair_out.lower()
    ):
        raise RuntimeError("Keep the device in pairing mode and try again")

    commands = [f"trust {mac}"] + ([f"connect {mac}"] if connect else [])
    conn_out = _pty_session(commands, read_duration=10.0 if connect else 1.0)
    print(f"[bluetooth] connect output:\n{conn_out}", flush=True)
    if connect and "Failed to connect" in conn_out:
        raise RuntimeError("Paired but could not connect — try again")


def _pair_interactive(mac: str, timeout: float = 25.0) -> str:
    """Run pairing in a PTY session, auto-responding yes to passkey prompts."""
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        ["bluetoothctl"],
        stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    output_parts: list[str] = []
    buf = ""
    deadline = time.monotonic() + timeout

    try:
        for cmd in ["power on", "agent NoInputNoOutput", "default-agent",
                    "scan on", f"pair {mac}"]:
            os.write(master_fd, (cmd + "\n").encode())
            time.sleep(0.1)

        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                ready, _, _ = select.select([master_fd], [], [], min(remaining, 0.3))
            except (ValueError, OSError):
                break
            if not ready:
                continue
            try:
                chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
            except OSError:
                break
            cleaned = _ANSI.sub("", chunk)
            output_parts.append(cleaned)
            buf += cleaned

            # Auto-confirm numeric comparison passkey
            if "(yes/no):" in buf:
                os.write(master_fd, b"yes\n")
                buf = ""

            # Pairing finished (success or failure)
            if "Pairing successful" in buf or "Failed to pair" in buf:
                break

        os.write(master_fd, b"quit\n")
        time.sleep(0.2)
    except OSError:
        pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        try:
            os.close(master_fd)
        except OSError:
            pass

    return "".join(output_parts)


def is_connected(mac: str) -> bool:
    """Return True if the Bluetooth device is currently connected."""
    result = subprocess.run(
        ["bluetoothctl", "info", mac],
        capture_output=True, text=True, timeout=5,
    )
    return "Connected: yes" in result.stdout


def reconnect(mac: str) -> None:
    """Attempt to connect to an already-trusted Bluetooth device. Does not raise."""
    try:
        _pty_session([f"connect {mac}"], read_duration=8.0)
    except Exception:
        pass


def set_bt_audio_output(mac: str) -> bool:
    """Set the paired BT speaker as the default PipeWire audio output.

    PipeWire names BT sinks as bluez_output.AA_BB_CC_DD_EE_FF.1.
    Uses pactl (PulseAudio compat layer) to set the default sink so
    Soloist's ALSA output routes to the speaker automatically.
    Returns False if pactl failed (sink not up yet, or PipeWire unreachable).
    """
    sink = "bluez_output." + mac.replace(":", "_") + ".1"
    try:
        result = subprocess.run(
            ["pactl", "set-default-sink", sink],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"[bluetooth] pactl set-default-sink: {e}", flush=True)
        return False
    if result.returncode != 0:
        print(f"[bluetooth] pactl set-default-sink: {result.stderr.strip()}", flush=True)
        return False
    return True


def move_sink_inputs(mac: str) -> None:
    """Move all active PipeWire sink inputs (e.g. Soloist) to the BT speaker.

    set_bt_audio_output() updates the default for new streams; this redirects
    any stream that is already running so Soloist switches without restarting.
    """
    sink = "bluez_output." + mac.replace(":", "_") + ".1"
    try:
        result = subprocess.run(
            ["pactl", "list", "sink-inputs", "short"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.splitlines():
            parts = line.split()
            if parts:
                subprocess.run(
                    ["pactl", "move-sink-input", parts[0], sink],
                    capture_output=True, timeout=5,
                )
    except Exception as e:
        print(f"[bluetooth] move-sink-input: {e}", flush=True)


def paired_devices() -> list[dict]:
    """Paired devices, each {"mac", "name", "connected", "audio"}; audio is
    True for speakers and headphones (they offer an Audio Sink)."""
    try:
        out = subprocess.run(["bluetoothctl", "devices", "Paired"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[bluetooth] paired list: {e}", flush=True)
        return []
    devices = []
    for line in out.splitlines():
        m = re.match(r"Device ([0-9A-Fa-f:]{17}) ?(.*)", line.strip())
        if not m:
            continue
        mac, name = m.group(1).upper(), m.group(2).strip() or m.group(1).upper()
        try:
            info = subprocess.run(["bluetoothctl", "info", mac],
                                  capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            info = ""
        devices.append({
            "mac": mac,
            "name": name,
            "connected": "Connected: yes" in info,
            "audio": is_audio_info(info),
        })
    return devices


def disconnect(mac: str) -> None:
    """Disconnect a device, keeping it paired. Does not raise."""
    try:
        subprocess.run(["bluetoothctl", "disconnect", mac], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[bluetooth] disconnect {mac}: {e}", flush=True)


def forget(mac: str) -> bool:
    """Unpair a device (bluetoothctl remove)."""
    try:
        result = subprocess.run(["bluetoothctl", "remove", mac],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[bluetooth] forget {mac}: {e}", flush=True)
        return False
    return result.returncode == 0
