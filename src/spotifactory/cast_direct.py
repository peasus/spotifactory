"""Google Cast speakers and groups, found and played by the box itself.

Spotify only lists a Cast speaker while one of its own apps is casting to it,
so the box plays the music itself (Soloist, as for its Bluetooth speaker)
and casts that audio:

    Soloist -> PipeWire sink "spotifactory_network" (owntone.py)
              (its monitor) -> head-start buffer (cast_buffer.py, WAV)
              -> http://<box>:3690/stream.wav <- Cast speaker or group
                 (Google's standard media player, started with pychromecast)

Speakers are found with a "legacy unicast" mDNS query: one sent from an
ordinary port, which speakers answer straight back to the sender (RFC 6762
section 6.7). Ordinary mDNS waits for multicast answers, and some networks
never deliver those to the Pi (a friend's Google Wifi: the 2.4 GHz-only Pi
Zero 2 W heard nothing, yet the same speakers answered a direct query).
Mesh routers can also keep multicast to one radio band, so the query is
sent to every address on the box's network as well (a few hundred tiny
packets). Nothing is announced on the network.
"""
from __future__ import annotations

import socket
import struct
import time
import uuid as uuidlib

MDNS_ADDR = ("224.0.0.251", 5353)
CAST_SERVICE = "_googlecast._tcp.local"
ID_PREFIX = "cast:"
START_SECS = 20.0               # how long a speaker gets to start playing before one retry

_PTR, _TXT, _SRV, _A = 12, 16, 33, 1


# --- A small DNS reader (only what mDNS answers need) ------------------------

def _query(name: str) -> bytes:
    header = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0)
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    return header + qname + struct.pack(">HH", _PTR, 1)


def _read_name(data: bytes, pos: int) -> tuple[str, int]:
    labels, jumped, end = [], False, pos
    for _ in range(64):                      # guard against pointer loops
        length = data[pos]
        if length & 0xC0 == 0xC0:
            if not jumped:
                end = pos + 2
            pos = ((length & 0x3F) << 8) | data[pos + 1]
            jumped = True
            continue
        if length == 0:
            if not jumped:
                end = pos + 1
            break
        labels.append(data[pos + 1:pos + 1 + length].decode("utf-8", "replace"))
        pos += 1 + length
    return ".".join(labels), end


def _records(data: bytes) -> list[tuple[str, int, bytes, int]]:
    """(name, type, rdata, rdata offset) for every record in an mDNS message."""
    _, _, qd, an, ns, ar = struct.unpack(">HHHHHH", data[:12])
    pos = 12
    for _ in range(qd):
        _, pos = _read_name(data, pos)
        pos += 4
    out = []
    for _ in range(an + ns + ar):
        name, pos = _read_name(data, pos)
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[pos:pos + 10])
        pos += 10
        out.append((name.lower(), rtype, data[pos:pos + rdlen], pos))
        pos += rdlen
    return out


def _txt(rdata: bytes) -> dict[str, str]:
    out, pos = {}, 0
    while pos < len(rdata):
        length = rdata[pos]
        item = rdata[pos + 1:pos + 1 + length].decode("utf-8", "replace")
        pos += 1 + length
        key, _, value = item.partition("=")
        out[key] = value
    return out


def parse_answer(data: bytes, sender_ip: str) -> list[dict]:
    """Cast speakers described in one mDNS answer."""
    try:
        records = _records(data)
    except (IndexError, struct.error):
        return []
    instances, srv, txt, addrs = [], {}, {}, {}
    for name, rtype, rdata, offset in records:
        if rtype == _PTR and name == CAST_SERVICE:
            instances.append(_read_name(data, offset)[0].lower())
        elif rtype == _SRV and len(rdata) >= 6:
            port = struct.unpack(">H", rdata[4:6])[0]
            srv[name] = (_read_name(data, offset + 6)[0].lower(), port)
        elif rtype == _TXT:
            txt[name] = _txt(rdata)
        elif rtype == _A and len(rdata) == 4:
            addrs[name] = socket.inet_ntoa(rdata)
    found = []
    for inst in instances:
        info = txt.get(inst, {})
        target, port = srv.get(inst, ("", 8009))
        if not info.get("id"):
            continue
        found.append({
            "uuid": info["id"],
            "name": info.get("fn") or inst.split(".")[0],
            "model": info.get("md") or "",
            "host": addrs.get(target) or sender_ip,
            "port": port,
        })
    return found


def _local_hosts(limit: int = 1024) -> list[str]:
    """Every other address on the box's own IPv4 networks (up to `limit`).
    Mesh routers often keep multicast to one radio, so speakers on another
    band never hear a multicast query; one sent to their address works."""
    import ipaddress
    import subprocess
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    hosts: list[str] = []
    for line in out.splitlines():
        parts = line.split()
        if "inet" not in parts:
            continue
        iface = ipaddress.ip_interface(parts[parts.index("inet") + 1])
        net = iface.network
        if net.num_addresses > limit + 2:          # too big to sweep: its /24
            net = ipaddress.ip_network(f"{iface.ip}/24", strict=False)
        hosts += [str(h) for h in net.hosts() if h != iface.ip]
    return hosts[:limit]


def _ask(sock: socket.socket, hosts: list[str]) -> None:
    query = _query(CAST_SERVICE)
    for target in [MDNS_ADDR] + [(h, 5353) for h in hosts]:
        try:
            sock.sendto(query, target)
        except OSError:
            pass                                    # e.g. a host route that's down


def discover(timeout: float = 3.0, sweep: bool = True) -> list[dict]:
    """Cast speakers and groups that answer a direct query, each once. The
    query goes to the multicast group and (sweep) to every address on the
    box's network, so speakers the multicast never reaches answer too."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.settimeout(0.2)
        hosts = _local_hosts() if sweep else []
        _ask(sock, hosts)
        found: dict[str, dict] = {}
        resent = False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not resent and time.monotonic() > end - timeout / 2:
                _ask(sock, hosts)                   # UDP: ask twice
                resent = True
            try:
                data, (ip, _) = sock.recvfrom(9000)
            except socket.timeout:
                continue
            for dev in parse_answer(data, ip):
                found.setdefault(dev["uuid"], dev)
        return sorted(found.values(), key=lambda d: d["name"].lower())
    except OSError as e:
        print(f"[cast] direct discovery failed: {e}", flush=True)
        return []
    finally:
        sock.close()


def available() -> bool:
    """pychromecast is installed (pyproject) and OwnTone is answering."""
    import importlib.util

    from spotifactory import owntone
    return importlib.util.find_spec("pychromecast") is not None and owntone.available()


def speakers(chosen_id: str | None = None) -> list[dict]:
    """Choose Speaker rows (Spotify's device shape) for the Cast speakers found."""
    chosen_uuid = parse_id(chosen_id)[2] if chosen_id and chosen_id.startswith(ID_PREFIX) else None
    rows = []
    for dev in discover():
        rows.append({
            "id": f"{ID_PREFIX}{dev['host']}:{dev['port']}:{dev['uuid']}",
            "name": dev["name"],
            "type": "Cast",
            "is_active": dev["uuid"] == chosen_uuid,
            "is_restricted": False,
        })
    return rows


def parse_id(device_id: str) -> tuple[str, int, str]:
    host, port, uuid = device_id[len(ID_PREFIX):].split(":", 2)
    return host, int(port), uuid


# --- The stream ----------------------------------------------------------------
# The box serves what it sends to network speakers as WAV (cast_buffer.py).
# OwnTone still plays, with no speaker of its own selected, so its pipe keeps
# draining.

def _box_ip(towards: str) -> str:
    """This box's address on the speaker's network."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((towards, 9))          # no packet is sent for UDP connect
        return probe.getsockname()[0]
    finally:
        probe.close()


def stream_url(host: str) -> str:
    """The stream a speaker is given: the box's audio through the head-start
    buffer (cast_buffer.py), so the speaker starts with seconds in hand."""
    from spotifactory import cast_buffer
    return cast_buffer.url(_box_ip(host))


# --- Casting -------------------------------------------------------------------

def _connect(host: str, port: int, uuid: str, name: str = ""):
    import pychromecast
    cc = pychromecast.get_chromecast_from_host(
        (host, port, uuidlib.UUID(uuid), None, name or None), tries=2, timeout=10)
    cc.wait(timeout=10)
    return cc


def _resolve(device_id: str, name: str) -> tuple[str, int, str]:
    """The speaker's address now: a group's leader, and so its address and
    port, can move, so it's looked up again by its id when it can be."""
    host, port, uuid = parse_id(device_id)
    for dev in discover(timeout=2.0):
        if dev["uuid"] == uuid:
            return dev["host"], dev["port"], uuid
    return host, port, uuid


_addresses: dict[str, tuple[str, int]] = {}     # uuid -> where it last answered


def _connect_quickly(device_id: str, name: str):
    """Connect where the speaker last answered (or its id says); only if that
    fails look it up again, which takes ~9 s on a mesh network."""
    host, port, uuid = parse_id(device_id)
    host, port = _addresses.get(uuid, (host, port))
    try:
        cc = _connect(host, port, uuid, name)
    except Exception as e:
        print(f"[cast] {name or host}: not at {host} ({e}), looking for it", flush=True)
        host, port, uuid = _resolve(device_id, name)
        cc = _connect(host, port, uuid, name)
    _addresses[uuid] = (host, port)
    return cc, host


def play(device_id: str, name: str = "", fresh: bool = False) -> None:
    """Have the Cast speaker or group play the box's stream (if it isn't
    already). OwnTone's player starts first, so its pipe keeps draining. A
    speaker that still isn't playing after START_SECS is asked once more.

    `fresh`: start over even if it's playing (a skip or a resume: the
    speaker's buffered audio is old), stopping it first so it goes quiet at
    once (cast_transport.py). The caller resets cast_buffer itself then."""
    from spotifactory import owntone
    if not owntone.route_audio():
        raise RuntimeError("couldn't route audio to OwnTone")
    from spotifactory import cast_buffer
    owntone.deselect_all()                 # OwnTone's own speakers stay quiet
    owntone.play()
    cast_buffer.start()
    # The head start (new audio only, not the end of whatever played before)
    # fills while the speaker is reached. For a fresh start the caller reset
    # it the moment the skip happened.
    if not fresh:
        cast_buffer.reset()
    cc, host = _connect_quickly(device_id, name)
    try:
        url = stream_url(host)
        mc = cc.media_controller
        if fresh:
            stop_media(mc)
        for attempt in (1, 2):
            if not fresh and _playing(mc, url):
                break
            fresh = False
            if attempt > 1:
                cast_buffer.reset()
            if not cast_buffer.wait_ready():
                print("[cast] the box's audio is slow to arrive; casting anyway", flush=True)
            print(f"[cast] {name or host}: playing {url}"
                  + (" (again)" if attempt > 1 else ""), flush=True)
            # A new address each time, so the speaker loads it anew.
            mc.play_media(f"{url}?t={int(time.time() * 1000)}", cast_buffer.CONTENT_TYPE, stream_type="LIVE",
                           title="Spotifactory")
            mc.block_until_active(timeout=10)
            if _wait_until_playing(mc, url, START_SECS):
                break
        else:
            print(f"[cast] {name or host}: still not playing", flush=True)
    finally:
        cc.disconnect(timeout=5)
    owntone.play()


def stop_media(mc, wait: float = 1.0) -> None:
    """Silence the speaker now (~0.05 s), without waiting out its buffer. On
    a connection just made the speaker's state isn't known yet (UNKNOWN), so
    it's asked first."""
    try:
        deadline = time.monotonic() + wait
        if not mc.status or mc.status.player_state in (None, "UNKNOWN"):
            mc.update_status()
            while (not mc.status or mc.status.player_state in (None, "UNKNOWN")) \
                    and time.monotonic() < deadline:
                time.sleep(0.05)
        if mc.status and mc.status.player_state in ("PLAYING", "BUFFERING", "PAUSED"):
            mc.stop()
    except Exception as e:
        print(f"[cast] stop: {e}", flush=True)


def _same_stream(content_id, url: str) -> bool:
    return str(content_id or "").split("?")[0] == url


def _playing(mc, url: str) -> bool:
    status = mc.status
    return bool(status and _same_stream(status.content_id, url)
                and status.player_state in ("PLAYING", "BUFFERING"))


def _wait_until_playing(mc, url: str, secs: float) -> bool:
    """True once the speaker reports PLAYING (BUFFERING isn't enough: it
    stays there when the stream has nothing in it)."""
    deadline = time.monotonic() + secs
    while True:
        status = mc.status
        if status and _same_stream(status.content_id, url) and status.player_state == "PLAYING":
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(1.0)
        try:
            mc.update_status()
        except Exception:
            pass


def stop(device_id: str) -> None:
    """Close the media player on the speaker."""
    try:
        host, port, uuid = parse_id(device_id)
        cc = _connect(host, port, uuid)
    except Exception as e:
        print(f"[cast] stop: {e}", flush=True)
        return
    try:
        cc.quit_app()
    except Exception as e:
        print(f"[cast] stop: {e}", flush=True)
    finally:
        cc.disconnect(timeout=5)
