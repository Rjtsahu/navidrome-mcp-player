"""FastAPI application hosting the MCP Streamable HTTP server, REST API, and Web UI."""

from __future__ import annotations

import contextlib
import hmac
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import RuntimeSettings, RuntimeSettingsUpdate, Settings
from .mcp_server import AppContext, create_mcp_server
from .navidrome import NavidromeClient, NavidromeError, Track
from .player import MpvPlayer
from .youtube import fetch_youtube_track, is_youtube_url

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE_NAME = "mcp_session"


class LoginRequest(BaseModel):
    token: str


class PlayRequest(BaseModel):
    query: str = ""
    song_id: str = ""


class PlaylistPlayRequest(BaseModel):
    playlist_id: str
    shuffle: bool = False


class VolumeRequest(BaseModel):
    level: int


class QueueAddRequest(BaseModel):
    query: str = ""
    song_id: str = ""
    play_next: bool = False


class QueueIndexRequest(BaseModel):
    index: int


class RepeatModeRequest(BaseModel):
    mode: str


class StarRequest(BaseModel):
    song_id: str = ""
    unstar: bool = False


class SimilarPlayRequest(BaseModel):
    song_id: str = ""
    count: int = 10


class RandomPlayRequest(BaseModel):
    count: int = 10
    genre: str = ""


class StarredPlayRequest(BaseModel):
    shuffle: bool = True


class YouTubePlayRequest(BaseModel):
    url: str
    queue: bool = False
    play_next: bool = False


def _token_matches(provided: str, expected: str) -> bool:
    return bool(provided and expected and hmac.compare_digest(provided, expected))


def create_app(
    settings: Settings | None = None,
    navidrome_client: NavidromeClient | None = None,
    player_instance: MpvPlayer | None = None,
) -> FastAPI:
    """Build the FastAPI app with MCP mount, REST endpoints, and static Web UI."""
    cfg = settings or Settings()
    auth_token = cfg.resolve_auth_token()
    runtime_settings = RuntimeSettings.from_settings(cfg)

    navidrome = navidrome_client or NavidromeClient(
        base_url=cfg.navidrome_url,
        username=cfg.navidrome_user,
        password=cfg.navidrome_password,
    )

    async def _on_track_start(track: Track) -> None:
        if runtime_settings.auto_scrobble and track.source == "navidrome":
            with contextlib.suppress(Exception):
                await navidrome.scrobble(track.id, submission=False)

    async def _on_track_finish(track: Track) -> None:
        if runtime_settings.auto_scrobble and track.source == "navidrome":
            with contextlib.suppress(Exception):
                await navidrome.scrobble(track.id, submission=True)

    player = player_instance or MpvPlayer(
        mpv_path=cfg.mpv_path,
        initial_volume=runtime_settings.default_volume,
        stream_url_builder=navidrome.build_stream_url,
        on_track_start=_on_track_start,
        on_track_finish=_on_track_finish,
        state_file=cfg.state_file or None,
    )

    ctx = AppContext(navidrome=navidrome, player=player, runtime_settings=runtime_settings)
    mcp_server = create_mcp_server(ctx)
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        host=cfg.host,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield
        await player.shutdown()
        await navidrome.close()

    app = FastAPI(title="Navidrome MCP Player", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def security_and_mcp_auth_middleware(request: Request, call_next):
        if request.url.path.startswith("/mcp"):
            auth_header = request.headers.get("Authorization", "")
            bearer = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
            cookie_tok = request.cookies.get(SESSION_COOKIE_NAME, "")
            if not (_token_matches(bearer, auth_token) or _token_matches(cookie_tok, auth_token)):
                return JSONResponse({"detail": "Unauthorized"}, status_code=status.HTTP_401_UNAUTHORIZED)

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "object-src 'none'; frame-ancestors 'none';"
        )
        return response

    def require_auth(request: Request) -> None:
        auth_header = request.headers.get("Authorization", "")
        bearer = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
        cookie_tok = request.cookies.get(SESSION_COOKIE_NAME, "")
        if not (_token_matches(bearer, auth_token) or _token_matches(cookie_tok, auth_token)):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/auth/login")
    async def login(payload: LoginRequest, response: Response) -> dict[str, str]:
        if not _token_matches(payload.token, auth_token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=auth_token,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"status": "authenticated"}

    @app.post("/auth/logout")
    async def logout(response: Response) -> dict[str, str]:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return {"status": "logged_out"}

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    async def api_status():
        return await player.get_status()

    @app.post("/api/play", dependencies=[Depends(require_auth)])
    async def api_play(payload: PlayRequest):
        try:
            if payload.song_id.strip():
                tracks = [await navidrome.get_song(payload.song_id.strip())]
            elif payload.query.strip() and is_youtube_url(payload.query):
                tracks = [await fetch_youtube_track(payload.query)]
            elif payload.query.strip():
                limit = runtime_settings.search_limit if runtime_settings.queue_search_matches else 1
                res = await navidrome.search(query=payload.query.strip(), song_count=limit, album_count=0, artist_count=0)
                tracks = res.songs
            else:
                raise HTTPException(status_code=400, detail="Provide query or song_id")
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not tracks:
            raise HTTPException(status_code=404, detail="No matching songs found")
        started = await player.play_tracks(tracks)
        return {"playing": started}

    @app.post("/api/play-playlist", dependencies=[Depends(require_auth)])
    async def api_play_playlist(payload: PlaylistPlayRequest):
        try:
            tracks = await navidrome.get_playlist_tracks(payload.playlist_id)
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not tracks:
            raise HTTPException(status_code=404, detail="Playlist has no tracks")
        started = await player.play_tracks(tracks, shuffle=payload.shuffle)
        return {"playing": started, "count": len(tracks)}

    @app.post("/api/pause", dependencies=[Depends(require_auth)])
    async def api_pause():
        state = await player.pause_resume()
        return {"state": state}

    @app.post("/api/stop", dependencies=[Depends(require_auth)])
    async def api_stop():
        await player.stop()
        return {"state": "stopped"}

    @app.post("/api/next", dependencies=[Depends(require_auth)])
    async def api_next():
        track = await player.next_track()
        return {"playing": track}

    @app.post("/api/prev", dependencies=[Depends(require_auth)])
    async def api_prev():
        track = await player.previous_track()
        return {"playing": track}

    @app.post("/api/volume", dependencies=[Depends(require_auth)])
    async def api_volume(payload: VolumeRequest):
        applied = await player.set_volume(payload.level)
        return {"volume": applied}

    @app.post("/api/queue/add", dependencies=[Depends(require_auth)])
    async def api_queue_add(payload: QueueAddRequest):
        try:
            if payload.song_id.strip():
                tracks = [await navidrome.get_song(payload.song_id.strip())]
            elif payload.query.strip() and is_youtube_url(payload.query):
                tracks = [await fetch_youtube_track(payload.query)]
            elif payload.query.strip():
                res = await navidrome.search(query=payload.query.strip(), song_count=1, album_count=0, artist_count=0)
                tracks = res.songs
            else:
                raise HTTPException(status_code=400, detail="Provide query or song_id")
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not tracks:
            raise HTTPException(status_code=404, detail="No matching songs found")
        added = await player.enqueue_tracks(tracks, play_next=payload.play_next)
        return {"queued": added, "play_next": payload.play_next}

    @app.post("/api/queue/jump", dependencies=[Depends(require_auth)])
    async def api_queue_jump(payload: QueueIndexRequest):
        track = await player.jump_to(payload.index)
        if not track:
            raise HTTPException(status_code=404, detail="Queue index out of range")
        return {"playing": track}

    @app.post("/api/queue/remove", dependencies=[Depends(require_auth)])
    async def api_queue_remove(payload: QueueIndexRequest):
        removed = await player.remove_from_queue(payload.index)
        if not removed:
            raise HTTPException(status_code=404, detail="Queue index out of range")
        return {"removed": removed}

    @app.post("/api/queue/clear", dependencies=[Depends(require_auth)])
    async def api_queue_clear():
        cleared = await player.clear_upcoming()
        return {"cleared": cleared}

    @app.post("/api/queue/shuffle", dependencies=[Depends(require_auth)])
    async def api_queue_shuffle():
        shuffled = await player.shuffle_upcoming()
        return {"shuffled": shuffled}

    @app.post("/api/repeat", dependencies=[Depends(require_auth)])
    async def api_repeat(payload: RepeatModeRequest):
        try:
            mode = await player.set_repeat_mode(payload.mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"repeat_mode": mode}

    @app.post("/api/star", dependencies=[Depends(require_auth)])
    async def api_star(payload: StarRequest):
        target_id = payload.song_id.strip()
        if not target_id:
            status_obj = await player.get_status()
            if not status_obj.current_track:
                raise HTTPException(status_code=400, detail="No active track and no song_id provided")
            target_id = status_obj.current_track.id
        try:
            if payload.unstar:
                await navidrome.unstar_song(target_id)
            else:
                await navidrome.star_song(target_id)
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"song_id": target_id, "starred": not payload.unstar}

    @app.post("/api/play-similar", dependencies=[Depends(require_auth)])
    async def api_play_similar(payload: SimilarPlayRequest):
        target_id = payload.song_id.strip()
        if not target_id:
            status_obj = await player.get_status()
            if not status_obj.current_track:
                raise HTTPException(status_code=400, detail="No active track and no song_id provided")
            target_id = status_obj.current_track.id
        try:
            tracks = await navidrome.get_similar_songs(target_id, count=max(1, min(50, payload.count)))
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not tracks:
            raise HTTPException(status_code=404, detail="No similar songs found")
        started = await player.play_tracks(tracks)
        return {"playing": started, "count": len(tracks)}

    @app.post("/api/play-random", dependencies=[Depends(require_auth)])
    async def api_play_random(payload: RandomPlayRequest):
        try:
            tracks = await navidrome.get_random_songs(size=max(1, min(50, payload.count)), genre=payload.genre)
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not tracks:
            raise HTTPException(status_code=404, detail="No random songs found")
        started = await player.play_tracks(tracks)
        return {"playing": started, "count": len(tracks)}

    @app.post("/api/play-starred", dependencies=[Depends(require_auth)])
    async def api_play_starred(payload: StarredPlayRequest):
        try:
            tracks = await navidrome.get_starred_songs()
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not tracks:
            raise HTTPException(status_code=404, detail="No starred songs found")
        started = await player.play_tracks(tracks, shuffle=payload.shuffle)
        return {"playing": started, "count": len(tracks)}

    @app.post("/api/play-youtube", dependencies=[Depends(require_auth)])
    async def api_play_youtube(payload: YouTubePlayRequest):
        try:
            track = await fetch_youtube_track(payload.url)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.queue or payload.play_next:
            added = await player.enqueue_tracks([track], play_next=payload.play_next)
            return {"queued": added, "play_next": payload.play_next}
        started = await player.play_tracks([track])
        return {"playing": started}

    @app.get("/api/lyrics", dependencies=[Depends(require_auth)])
    async def api_lyrics(song_id: str = ""):
        target_id = song_id.strip()
        artist = ""
        title = ""
        if not target_id:
            status_obj = await player.get_status()
            if not status_obj.current_track:
                raise HTTPException(status_code=400, detail="No active track and no song_id provided")
            target_id = status_obj.current_track.id
            artist = status_obj.current_track.artist
            title = status_obj.current_track.title
        try:
            lyrics = await navidrome.get_lyrics(artist=artist, title=title, song_id=target_id)
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"song_id": target_id, "lyrics": lyrics}

    @app.get("/api/playlists", dependencies=[Depends(require_auth)])
    async def api_playlists():
        try:
            return {"playlists": await navidrome.get_playlists()}
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/search", dependencies=[Depends(require_auth)])
    async def api_search(q: str):
        if not q.strip():
            return {"songs": []}
        try:
            res = await navidrome.search(query=q.strip(), song_count=runtime_settings.search_limit)
            return {"songs": res.songs}
        except NavidromeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/settings", dependencies=[Depends(require_auth)])
    async def api_get_settings():
        return runtime_settings

    @app.post("/api/settings", dependencies=[Depends(require_auth)])
    async def api_update_settings(patch: RuntimeSettingsUpdate):
        if patch.default_volume is not None:
            runtime_settings.default_volume = patch.default_volume
            await player.set_volume(patch.default_volume)
        if patch.auto_scrobble is not None:
            runtime_settings.auto_scrobble = patch.auto_scrobble
        if patch.search_limit is not None:
            runtime_settings.search_limit = patch.search_limit
        if patch.queue_search_matches is not None:
            runtime_settings.queue_search_matches = patch.queue_search_matches
        return runtime_settings

    @app.get("/")
    async def ui_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.mount("/mcp", mcp_http_app)
    return app


def main() -> None:
    """CLI entrypoint to run the server."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = Settings()
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
