"""YouTube URL validation and metadata extraction via yt-dlp."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import urlparse

from .navidrome import Track

YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
    }
)


def is_youtube_url(text: str) -> bool:
    """Return True if text is an http(s) URL pointing to a known YouTube host."""
    candidate = text.strip()
    if not candidate:
        return False
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in YOUTUBE_HOSTS


def validate_youtube_url(url: str) -> str:
    """Validate and normalize a YouTube URL, raising ValueError if disallowed."""
    clean = url.strip()
    if not is_youtube_url(clean):
        raise ValueError("URL must be an http(s) link from youtube.com, music.youtube.com, or youtu.be")
    return clean


def resolve_yt_dlp_path(yt_dlp_path: str = "yt-dlp") -> str | None:
    """Resolve yt-dlp binary, preferring the active Python environment's bin directory."""
    if yt_dlp_path == "yt-dlp":
        exe_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
        venv_candidate = Path(sys.executable).parent / exe_name
        if venv_candidate.is_file():
            return str(venv_candidate)
    return shutil.which(yt_dlp_path)


async def fetch_youtube_track(url: str, yt_dlp_path: str = "yt-dlp", timeout: float = 15.0) -> Track:
    """Resolve YouTube track metadata via yt-dlp without downloading media."""
    clean_url = validate_youtube_url(url)
    binary = resolve_yt_dlp_path(yt_dlp_path)
    if not binary:
        fallback_id = hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:12]
        return Track(
            id=f"yt:{fallback_id}",
            title=clean_url,
            artist="YouTube",
            album="YouTube",
            duration=0,
            source="youtube",
            source_url=clean_url,
        )

    cmd = [
        binary,
        "--dump-single-json",
        "--no-download",
        "--no-playlist",
        "--no-warnings",
    ]
    if shutil.which("node"):
        cmd.extend(["--js-runtimes", "node"])
    cmd.extend(["--", clean_url])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        raise RuntimeError("Timed out fetching YouTube metadata") from exc

    if proc.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip() or "yt-dlp failed"
        raise RuntimeError(f"Unable to load YouTube URL: {err_msg.splitlines()[-1]}")

    info = json.loads(stdout.decode("utf-8"))
    vid = str(info.get("id") or hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:12])
    title = str(info.get("title") or clean_url)
    artist = str(info.get("artist") or info.get("uploader") or info.get("channel") or "YouTube")
    album = str(info.get("album") or "YouTube")
    duration = int(info.get("duration") or 0)
    webpage_url = str(info.get("webpage_url") or clean_url)

    return Track(
        id=f"yt:{vid}",
        title=title,
        artist=artist,
        album=album,
        duration=duration,
        source="youtube",
        source_url=webpage_url,
    )
