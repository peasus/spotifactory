"""A head start for Cast speakers: OwnTone's MP3 stream, served with the
last few seconds already in hand.

OwnTone's /stream.mp3 is live: a speaker that connects gets audio only as fast
as it's played. A Chromecast Audio at a friend's house then sat buffering for
~20 s before making a sound, and ran ~24 s behind the box (2026-12-15). With
8 s of audio handed over at once it played in 2.5 s, ~10 s behind, and rode
out wifi stalls: with a 2 s outage every 30 s its buffer never fell below
4.4 s, where the live stream came up 6.8 s short.

    OwnTone http://localhost:3689/stream.mp3 -> this (keeps HEAD_START_SECS)
        -> http://<box>:3690/stream.mp3 <- Cast speaker

reset() forgets what's kept, so a new song isn't preceded by the tail of the
old one; wait_ready() then waits until HEAD_START_SECS of new audio are in.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 3690
PATH = "/stream.mp3"
HEAD_START_SECS = 8.0
BYTES_PER_SEC = 192_000 // 8    # OwnTone's default MP3 bit rate (deploy/owntone.conf)
_UPSTREAM = "http://localhost:3689/stream.mp3"
_CHUNK = 4096


def _frame_start(data: bytes | bytearray, start: int) -> int:
    """The first MPEG audio frame sync at or after `start` (so a speaker that
    joins part way through gets whole frames), or `start` if none."""
    i = start
    while 0 <= i < len(data) - 1:
        i = data.find(b"\xff", i)
        if i < 0 or i >= len(data) - 1:
            break
        if data[i + 1] & 0xE0 == 0xE0:
            return i
        i += 1
    return start


class StreamBuffer:
    """Bytes from the upstream stream, numbered from the start, with only the
    last `keep` bytes held. Readers follow along by position."""

    def __init__(self, keep: int):
        self.keep = keep
        self.data = bytearray()
        self.start = 0                  # position of data[0]
        self.since_reset = 0            # bytes added since reset()
        self.cond = threading.Condition()

    @property
    def end(self) -> int:
        return self.start + len(self.data)

    def add(self, chunk: bytes) -> None:
        with self.cond:
            self.data += chunk
            self.since_reset += len(chunk)
            extra = len(self.data) - self.keep
            if extra > 0:
                del self.data[:extra]
                self.start += extra
            self.cond.notify_all()

    def reset(self) -> None:
        with self.cond:
            self.start += len(self.data)
            self.data = bytearray()
            self.since_reset = 0

    def wait_for(self, nbytes: int, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self.cond:
            while self.since_reset < nbytes:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
            return True

    def oldest(self) -> int:
        """Where a new reader starts: the oldest whole frame kept."""
        with self.cond:
            return self.start + _frame_start(self.data, 0)

    def read_from(self, pos: int, timeout: float = 5.0) -> tuple[bytes, int]:
        """Bytes from `pos` on (waiting for some), and the next position. A
        reader that fell behind what's kept skips ahead to the oldest frame."""
        with self.cond:
            if pos < self.start:
                pos = self.start + _frame_start(self.data, 0)
            if pos >= self.end:
                self.cond.wait_for(lambda: self.end > pos, timeout)
                if pos < self.start:            # reset() while waiting
                    pos = self.start + _frame_start(self.data, 0)
            chunk = bytes(self.data[pos - self.start:])
            return chunk, pos + len(chunk)


_buffer = StreamBuffer(int(HEAD_START_SECS * BYTES_PER_SEC))
_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None


def _upstream_url() -> str:
    return os.environ.get("SPOTIFACTORY_OWNTONE_URL", "http://localhost:3689").rstrip("/") + PATH


def _pull() -> None:
    """Read OwnTone's stream for good, reconnecting when it ends (OwnTone
    restarted, or closed it while stopped)."""
    while True:
        try:
            with urllib.request.urlopen(_upstream_url(), timeout=30) as resp:
                while True:
                    chunk = resp.read1(_CHUNK) if hasattr(resp, "read1") else resp.read(_CHUNK)
                    if not chunk:
                        break
                    _buffer.add(chunk)
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"[cast-buffer] OwnTone stream: {e}", flush=True)
        time.sleep(1.0)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server's name)
        if self.path.split("?")[0] != PATH:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        pos = _buffer.oldest()
        try:
            while True:
                chunk, pos = _buffer.read_from(pos)
                if chunk:
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
            pass                        # the speaker hung up

    def log_message(self, *args):       # quiet: the journal gets enough
        pass


def start() -> None:
    """Serve the buffered stream (once; later calls do nothing)."""
    global _server
    with _lock:
        if _server is not None:
            return
        server = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, name="cast-buffer", daemon=True).start()
        threading.Thread(target=_pull, name="cast-buffer-pull", daemon=True).start()
        _server = server
        print(f"[cast-buffer] serving OwnTone's stream on :{PORT} with "
              f"{HEAD_START_SECS:.0f} s head start", flush=True)


def reset() -> None:
    """Forget the audio kept so far (a new song is about to start)."""
    _buffer.reset()


def wait_ready(timeout: float = HEAD_START_SECS + 6.0) -> bool:
    """Wait until a full head start of audio has come in since reset()."""
    return _buffer.wait_for(_buffer.keep, timeout)


def url(box_ip: str) -> str:
    return f"http://{box_ip}:{PORT}{PATH}"
