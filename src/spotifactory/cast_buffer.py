"""A head start for Cast speakers: the box's audio as an endless WAV
stream, handed over with 9 s already in hand.

A Chromecast Audio at a friend's house won't play smoothly until it holds
~8.6 s of audio (2026-12-15). Casting OwnTone's live MP3 stream it sat
buffering ~20 s first; given less up front (2-4 s) it played that, then
stalled until it had ~8.6 s. The box only makes audio in real time, so it
waits for HEAD_START_SECS of new audio and sends it at once: 15 of 15 starts
and skips then played without a stall, ~9.5 s from a skip to the new song.
WAV (~1.4 Mbit/s) rather than MP3: with MP3 the speaker stalled more.

    Soloist -> PipeWire sink "spotifactory_network" -> its monitor
        -> parec -> this (keeps HEAD_START_SECS)
        -> http://<box>:3690/stream.wav <- Cast speaker

reset() forgets what's kept, so a new song isn't preceded by the tail of the
old one; wait_ready() then waits until HEAD_START_SECS of new audio are in.
"""
from __future__ import annotations

import socket
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 3690
PATH = "/stream.wav"
CONTENT_TYPE = "audio/wav"
HEAD_START_SECS = 9.0
RATE, CHANNELS, SAMPLE_BYTES = 44100, 2, 2
FRAME = CHANNELS * SAMPLE_BYTES                 # bytes per sample frame
BYTES_PER_SEC = RATE * FRAME
_CHUNK = 4096


def wav_header() -> bytes:
    """A WAV header for a stream with no end (sizes at their maximum)."""
    endless = 0x7FFFFFF0             # what the tested stream used; some players
                                     # reject a size with the top bit set
    return (b"RIFF" + struct.pack("<I", endless) + b"WAVE"
            + b"fmt " + struct.pack("<IHHIIHH", 16, 1, CHANNELS, RATE,
                                    BYTES_PER_SEC, FRAME, SAMPLE_BYTES * 8)
            + b"data" + struct.pack("<I", endless - 36))


def _align(pos: int) -> int:
    """`pos` moved on to the next whole sample frame (so left stays left)."""
    return -(-pos // FRAME) * FRAME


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
            partial = self.end % FRAME          # keep a half-written sample frame
            self.start = self.end - partial
            self.data = self.data[len(self.data) - partial:]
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
        """Where a new reader starts: the oldest whole sample frame kept."""
        with self.cond:
            return _align(self.start)

    def read_from(self, pos: int, timeout: float = 5.0) -> tuple[bytes, int]:
        """Bytes from `pos` on (waiting for some), and the next position. A
        reader that fell behind what's kept skips ahead to the oldest frame."""
        with self.cond:
            if pos < self.start:
                pos = _align(self.start)
            if pos >= self.end:
                self.cond.wait_for(lambda: self.end > pos, timeout)
                if pos < self.start:            # reset() while waiting
                    pos = _align(self.start)
            chunk = bytes(self.data[pos - self.start:])
            return chunk, pos + len(chunk)


_buffer = StreamBuffer(int(HEAD_START_SECS * BYTES_PER_SEC))
_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None


def _source() -> list[str]:
    from spotifactory import owntone
    return ["parec", f"--device={owntone.SINK}.monitor", "--raw",
            "--format=s16le", f"--rate={RATE}", f"--channels={CHANNELS}",
            "--latency-msec=100"]


def _pull() -> None:
    """Record what the box sends to network speakers, for good, starting
    again if the recorder stops (PipeWire restarted, or the sink was
    reloaded)."""
    while True:
        try:
            proc = subprocess.Popen(_source(), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read1(_CHUNK)
                if not chunk:
                    break
                _buffer.add(chunk)
            proc.wait()
        except OSError as e:
            print(f"[cast-buffer] recorder: {e}", flush=True)
        time.sleep(1.0)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server's name)
        if self.path.split("?")[0] != PATH:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPE)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        pos = _buffer.oldest()
        try:
            self.wfile.write(wav_header())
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
        print(f"[cast-buffer] serving the box's audio (WAV) on :{PORT} with "
              f"{HEAD_START_SECS:.0f} s head start", flush=True)


def reset() -> None:
    """Forget the audio kept so far (a new song is about to start)."""
    _buffer.reset()


def wait_ready(timeout: float = HEAD_START_SECS + 6.0) -> bool:
    """Wait until a full head start of audio has come in since reset()."""
    return _buffer.wait_for(_buffer.keep, timeout)


def url(box_ip: str) -> str:
    return f"http://{box_ip}:{PORT}{PATH}"
