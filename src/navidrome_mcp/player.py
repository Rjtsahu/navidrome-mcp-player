"""Cross-platform mpv JSON IPC player and queue manager."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import shutil
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .navidrome import Track
from .youtube import resolve_yt_dlp_path

logger = logging.getLogger(__name__)


class PlayerStatus(BaseModel):
    """Public snapshot of current playback state."""

    state: str = "stopped"  # "playing" | "paused" | "stopped"
    current_track: Track | None = None
    queue: list[Track] = []
    queue_index: int = -1
    position_sec: float = 0.0
    duration_sec: float = 0.0
    volume: int = 80
    repeat_mode: str = "off"  # "off" | "one" | "all"


def default_ipc_path() -> str:
    """Return a platform-appropriate mpv IPC socket/pipe path."""
    pid = os.getpid()
    if sys.platform == "win32":
        return f"\\\\.\\pipe\\navidrome-mpv-{pid}"
    return str(Path(tempfile.gettempdir()) / f"navidrome-mpv-{pid}.sock")


class MpvPlayer:
    """Manages an idle mpv subprocess and in-memory track queue via JSON IPC."""

    def __init__(
        self,
        mpv_path: str = "mpv",
        initial_volume: int = 80,
        stream_url_builder: Callable[[str], str] | None = None,
        on_track_start: Callable[[Track], Awaitable[None]] | None = None,
        on_track_finish: Callable[[Track], Awaitable[None]] | None = None,
        state_file: str | Path | None = None,
    ) -> None:
        self._mpv_path = mpv_path
        self._volume = max(0, min(100, initial_volume))
        self._stream_url_builder = stream_url_builder
        self._on_track_start = on_track_start
        self._on_track_finish = on_track_finish
        self._state_file = Path(state_file) if state_file else None

        self._ipc_path = default_ipc_path()
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._watcher_task: asyncio.Task[None] | None = None

        self._queue: list[Track] = []
        self._queue_index: int = -1
        self._state: str = "stopped"
        self._manual_stop: bool = False
        self._repeat_mode: str = "off"
        self._saved_position_sec: float = 0.0

        if self._state_file:
            self._load_state()

    def _load_state(self) -> None:
        """Restore queue and playback metadata from disk in paused state."""
        if not self._state_file or not self._state_file.exists():
            return
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            tracks = [Track.model_validate(item) for item in raw.get("queue", [])]
            idx = int(raw.get("queue_index", -1))
            vol = int(raw.get("volume", self._volume))
            repeat = str(raw.get("repeat_mode", "off"))
            pos = max(0.0, float(raw.get("position_sec", 0.0)))
        except Exception as exc:
            logger.warning("Failed to load player state from %s: %s", self._state_file, exc)
            return

        self._volume = max(0, min(100, vol))
        self._repeat_mode = repeat if repeat in ("off", "one", "all") else "off"
        if tracks and 0 <= idx < len(tracks):
            self._queue = tracks
            self._queue_index = idx
            self._saved_position_sec = pos
            self._state = "paused"
            logger.info("Restored %d track(s) from %s (paused at %.1fs)", len(tracks), self._state_file, pos)

    def _save_state(self, position_sec: float | None = None) -> None:
        """Atomically persist current queue, index, volume, repeat mode, and position."""
        if not self._state_file:
            return
        pos = self._saved_position_sec if position_sec is None else max(0.0, float(position_sec))
        self._saved_position_sec = pos
        payload = {
            "queue": [t.model_dump() for t in self._queue],
            "queue_index": self._queue_index,
            "position_sec": round(pos, 1),
            "volume": self._volume,
            "repeat_mode": self._repeat_mode,
        }
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=f".{self._state_file.name}.",
                dir=str(self._state_file.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh)
                os.replace(tmp_path, self._state_file)
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)
                raise
        except Exception as exc:
            logger.warning("Failed to save player state to %s: %s", self._state_file, exc)

    @property
    def ipc_path(self) -> str:
        return self._ipc_path

    def _resolve_mpv_binary(self) -> str:
        resolved = shutil.which(self._mpv_path)
        if not resolved:
            raise FileNotFoundError(
                f"mpv binary '{self._mpv_path}' not found on PATH. "
                "Install mpv (brew install mpv / apt install mpv / winget install mpv)."
            )
        return resolved

    async def ensure_running(self) -> None:
        """Start idle mpv subprocess if not already running."""
        if self._process is not None and self._process.returncode is None:
            return

        binary = self._resolve_mpv_binary()
        if sys.platform != "win32":
            sock = Path(self._ipc_path)
            if sock.exists():
                sock.unlink(missing_ok=True)

        args = [
            binary,
            "--no-video",
            "--idle=yes",
            "--really-quiet",
            f"--input-ipc-server={self._ipc_path}",
            f"--volume={self._volume}",
        ]
        yt_dlp = resolve_yt_dlp_path()
        if yt_dlp:
            args.append(f"--script-opts=ytdl_hook-ytdl_path={yt_dlp}")
        if shutil.which("node"):
            args.append("--ytdl-raw-options=js-runtimes=node")
        self._process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

        # Wait briefly for IPC socket/pipe to become ready
        for _ in range(30):
            if self._process.returncode is not None:
                raise RuntimeError(f"mpv exited unexpectedly with code {self._process.returncode}")
            if await self._ipc_ping():
                break
            await asyncio.sleep(0.1)

        if self._watcher_task is None or self._watcher_task.done():
            self._watcher_task = asyncio.create_task(self._watch_playback())

    async def _ipc_ping(self) -> bool:
        try:
            await self._send_ipc(["get_property", "mpv-version"])
            return True
        except Exception:
            return False

    async def _send_ipc(self, command: list[Any]) -> Any:
        payload = (json.dumps({"command": command}) + "\n").encode("utf-8")

        if sys.platform == "win32":
            return await asyncio.to_thread(self._send_ipc_windows, payload)

        reader, writer = await asyncio.open_unix_connection(self._ipc_path)
        try:
            writer.write(payload)
            await writer.drain()
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not line:
                    return None
                msg = json.loads(line.decode("utf-8"))
                if "error" in msg:
                    if msg["error"] != "success":
                        raise RuntimeError(f"mpv IPC error: {msg['error']}")
                    return msg.get("data")
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _send_ipc_windows(self, payload: bytes) -> Any:
        with open(self._ipc_path, "r+b", buffering=0) as pipe:
            pipe.write(payload)
            pipe.flush()
            while True:
                line = pipe.readline()
                if not line:
                    return None
                msg = json.loads(line.decode("utf-8"))
                if "error" in msg:
                    if msg["error"] != "success":
                        raise RuntimeError(f"mpv IPC error: {msg['error']}")
                    return msg.get("data")

    async def _play_current_index(self, start_position: float = 0.0) -> Track | None:
        if not (0 <= self._queue_index < len(self._queue)):
            self._state = "stopped"
            self._save_state(0.0)
            return None

        track = self._queue[self._queue_index]
        if track.source_url:
            stream_url = track.source_url
        else:
            if self._stream_url_builder is None:
                raise RuntimeError("stream_url_builder is not configured")
            stream_url = self._stream_url_builder(track.id)

        await self.ensure_running()
        self._manual_stop = False
        if start_position > 0:
            with contextlib.suppress(Exception):
                await self._send_ipc(["set_property", "start", start_position])
        await self._send_ipc(["loadfile", stream_url, "replace"])
        if start_position > 0:
            with contextlib.suppress(Exception):
                await self._send_ipc(["set_property", "start", "none"])
        await self._send_ipc(["set_property", "pause", False])
        self._state = "playing"
        self._save_state(start_position)
        if self._on_track_start:
            with contextlib.suppress(Exception):
                await self._on_track_start(track)
        return track

    async def play_tracks(self, tracks: list[Track], shuffle: bool = False) -> Track | None:
        """Replace the queue with the provided tracks and start playing."""
        if not tracks:
            return None
        async with self._lock:
            items = list(tracks)
            if shuffle:
                random.shuffle(items)
            self._queue = items
            self._queue_index = 0
            return await self._play_current_index()

    async def enqueue_tracks(self, tracks: list[Track], play_next: bool = False) -> Track | None:
        """Append tracks to the queue or insert them right after the current track."""
        if not tracks:
            return None
        async with self._lock:
            if not self._queue or self._state == "stopped" or self._queue_index < 0:
                self._queue = list(tracks)
                self._queue_index = 0
                return await self._play_current_index()
            if play_next:
                insert_at = self._queue_index + 1
                self._queue[insert_at:insert_at] = list(tracks)
            else:
                self._queue.extend(tracks)
            self._save_state()
            return tracks[0]

    async def jump_to(self, index: int) -> Track | None:
        """Jump directly to a 0-based index in the current queue and play it."""
        async with self._lock:
            if not (0 <= index < len(self._queue)):
                return None
            self._queue_index = index
            return await self._play_current_index()

    async def remove_from_queue(self, index: int) -> Track | None:
        """Remove a track at the given 0-based queue index."""
        async with self._lock:
            if not (0 <= index < len(self._queue)):
                return None
            removed = self._queue.pop(index)
            if not self._queue:
                await self._stop_playback_locked()
                self._queue_index = -1
                self._save_state(0.0)
                return removed
            if index < self._queue_index:
                self._queue_index -= 1
                self._save_state()
            elif index == self._queue_index:
                if self._queue_index >= len(self._queue):
                    if self._repeat_mode == "all":
                        self._queue_index = 0
                        await self._play_current_index()
                    else:
                        await self._stop_playback_locked()
                        self._queue_index = -1
                        self._save_state(0.0)
                else:
                    await self._play_current_index()
            else:
                self._save_state()
            return removed

    async def clear_upcoming(self) -> int:
        """Remove all tracks after the currently playing track."""
        async with self._lock:
            if not (0 <= self._queue_index < len(self._queue)):
                return 0
            removed_count = len(self._queue) - (self._queue_index + 1)
            self._queue = self._queue[: self._queue_index + 1]
            self._save_state()
            return max(0, removed_count)

    async def shuffle_upcoming(self) -> int:
        """Shuffle all tracks after the currently playing track."""
        async with self._lock:
            start = self._queue_index + 1
            if start >= len(self._queue):
                return 0
            tail = self._queue[start:]
            random.shuffle(tail)
            self._queue[start:] = tail
            self._save_state()
            return len(tail)

    async def set_repeat_mode(self, mode: str) -> str:
        """Set repeat mode: 'off', 'one', or 'all'."""
        normalized = mode.strip().lower()
        if normalized not in ("off", "one", "all"):
            raise ValueError("Repeat mode must be 'off', 'one', or 'all'")
        async with self._lock:
            self._repeat_mode = normalized
            self._save_state()
            return self._repeat_mode

    async def _stop_playback_locked(self) -> None:
        self._manual_stop = True
        if self._process is not None and self._process.returncode is None:
            with contextlib.suppress(Exception):
                await self._send_ipc(["stop"])
        self._state = "stopped"

    async def pause_resume(self) -> str:
        """Toggle pause/resume on the active track and return the new state."""
        async with self._lock:
            if self._state == "stopped" or self._queue_index < 0:
                return "stopped"
            if self._state == "paused" and (self._process is None or self._process.returncode is not None):
                started = await self._play_current_index(start_position=self._saved_position_sec)
                return "playing" if started else "stopped"
            paused = self._state == "playing"
            await self._send_ipc(["set_property", "pause", paused])
            self._state = "paused" if paused else "playing"
            if paused and self._process is not None and self._process.returncode is None:
                with contextlib.suppress(Exception):
                    raw_pos = await self._send_ipc(["get_property", "time-pos"])
                    if raw_pos is not None:
                        self._saved_position_sec = max(0.0, float(raw_pos))
            self._save_state()
            return self._state

    async def stop(self) -> None:
        """Stop playback and reset queue position."""
        async with self._lock:
            await self._stop_playback_locked()
            self._queue = []
            self._queue_index = -1
            self._save_state(0.0)

    async def next_track(self, *, auto_advance: bool = False) -> Track | None:
        """Advance to the next track in the queue, respecting repeat mode."""
        async with self._lock:
            if auto_advance and self._repeat_mode == "one" and 0 <= self._queue_index < len(self._queue):
                return await self._play_current_index()
            if self._queue_index + 1 < len(self._queue):
                self._queue_index += 1
                return await self._play_current_index()
            if self._repeat_mode == "all" and self._queue:
                self._queue_index = 0
                return await self._play_current_index()
            await self._stop_playback_locked()
            self._save_state(0.0)
            return None

    async def previous_track(self) -> Track | None:
        """Go back to the previous track in the queue."""
        async with self._lock:
            if self._queue_index > 0:
                self._queue_index -= 1
                return await self._play_current_index()
            if self._queue:
                return await self._play_current_index()
            return None

    async def set_volume(self, level: int) -> int:
        """Set player volume (0-100)."""
        clamped = max(0, min(100, int(level)))
        async with self._lock:
            self._volume = clamped
            if self._process is not None and self._process.returncode is None:
                with contextlib.suppress(Exception):
                    await self._send_ipc(["set_property", "volume", clamped])
            self._save_state()
            return self._volume

    async def get_status(self) -> PlayerStatus:
        """Return current playback state, track, queue, and position."""
        current = self._queue[self._queue_index] if 0 <= self._queue_index < len(self._queue) else None
        pos = self._saved_position_sec if (current and self._state == "paused") else 0.0
        dur = float(current.duration) if current else 0.0

        if self._state in ("playing", "paused") and self._process and self._process.returncode is None:
            with contextlib.suppress(Exception):
                raw_pos = await self._send_ipc(["get_property", "time-pos"])
                if raw_pos is not None:
                    pos = float(raw_pos)
                    self._saved_position_sec = max(0.0, pos)
            with contextlib.suppress(Exception):
                raw_dur = await self._send_ipc(["get_property", "duration"])
                if raw_dur is not None:
                    dur = float(raw_dur)

        return PlayerStatus(
            state=self._state,
            current_track=current,
            queue=list(self._queue),
            queue_index=self._queue_index,
            position_sec=round(pos, 1),
            duration_sec=round(dur, 1),
            volume=self._volume,
            repeat_mode=self._repeat_mode,
        )

    async def _watch_playback(self) -> None:
        """Poll mpv idle state to auto-advance queue, persist position, and scrobble."""
        ticks = 0
        while True:
            await asyncio.sleep(1.0)
            ticks += 1
            if self._state != "playing" or self._manual_stop:
                continue
            if self._process is None or self._process.returncode is not None:
                continue
            try:
                idle = await self._send_ipc(["get_property", "idle-active"])
            except Exception:
                continue

            if idle:
                finished_track = (
                    self._queue[self._queue_index]
                    if 0 <= self._queue_index < len(self._queue)
                    else None
                )
                if finished_track and self._on_track_finish:
                    with contextlib.suppress(Exception):
                        await self._on_track_finish(finished_track)
                await self.next_track(auto_advance=True)
            elif ticks % 5 == 0:
                with contextlib.suppress(Exception):
                    raw_pos = await self._send_ipc(["get_property", "time-pos"])
                    if raw_pos is not None:
                        self._save_state(float(raw_pos))

    async def shutdown(self) -> None:
        """Persist state, terminate mpv subprocess, and cleanup IPC socket."""
        if self._watcher_task and not self._watcher_task.done():
            self._watcher_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watcher_task

        if self._process is not None and self._process.returncode is None:
            if self._state in ("playing", "paused") and 0 <= self._queue_index < len(self._queue):
                with contextlib.suppress(Exception):
                    raw_pos = await self._send_ipc(["get_property", "time-pos"])
                    if raw_pos is not None:
                        self._saved_position_sec = max(0.0, float(raw_pos))
            with contextlib.suppress(Exception):
                await self._send_ipc(["quit"])
            try:
                await asyncio.wait_for(self._process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                self._process.kill()

        self._save_state()
        if sys.platform != "win32":
            Path(self._ipc_path).unlink(missing_ok=True)
