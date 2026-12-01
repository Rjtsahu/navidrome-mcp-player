"""FastMCP tool definitions for Navidrome playback control."""

from __future__ import annotations

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer

from .config import RuntimeSettings
from .navidrome import NavidromeClient, NavidromeError
from .player import MpvPlayer
from .youtube import fetch_youtube_track, is_youtube_url


@dataclass
class AppContext:
    """Shared runtime dependencies injected into MCP tools."""

    navidrome: NavidromeClient
    player: MpvPlayer
    runtime_settings: RuntimeSettings


def create_mcp_server(ctx: AppContext) -> MCPServer:
    """Create and configure the MCPServer with music player tools."""
    mcp = MCPServer(name="navidrome-mcp-player")

    @mcp.tool()
    async def search_music(query: str, search_type: str = "song") -> dict:
        """Search the Navidrome library for songs, albums, or artists."""
        if not query.strip():
            return {"error": "Provide a non-empty search query."}
        limit = ctx.runtime_settings.search_limit
        try:
            results = await ctx.navidrome.search(
                query=query.strip(),
                song_count=limit,
                album_count=limit,
                artist_count=limit,
            )
        except NavidromeError as exc:
            return {"error": str(exc)}
        kind = search_type.strip().lower().rstrip("s")
        if kind == "album":
            return {"albums": results.albums}
        if kind == "artist":
            return {"artists": results.artists}
        return {"songs": [s.model_dump() for s in results.songs]}

    @mcp.tool()
    async def play_song(query: str = "", song_id: str = "") -> str:
        """Play a song by Navidrome song_id, search query (e.g. 'Dhaaga'), or YouTube URL."""
        clean_id = song_id.strip()
        clean_query = query.strip()
        try:
            if clean_id:
                track = await ctx.navidrome.get_song(clean_id)
                tracks = [track]
            elif clean_query and is_youtube_url(clean_query):
                tracks = [await fetch_youtube_track(clean_query)]
            elif clean_query:
                limit = ctx.runtime_settings.search_limit if ctx.runtime_settings.queue_search_matches else 1
                results = await ctx.navidrome.search(
                    query=clean_query,
                    song_count=limit,
                    album_count=0,
                    artist_count=0,
                )
                tracks = results.songs
                if not tracks:
                    return f"No songs found matching '{clean_query}'."
            else:
                return "Provide either 'query' or 'song_id'."
        except (NavidromeError, ValueError, RuntimeError) as exc:
            return f"Unable to play song: {exc}"

        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start playback."
        return f"Now playing: {started.title} — {started.artist} ({started.album})"

    @mcp.tool()
    async def play_playlist(name_or_id: str, shuffle: bool = False) -> str:
        """Load a Navidrome playlist by name or ID and start playing it."""
        needle = name_or_id.strip()
        if not needle:
            return "Provide a playlist name or ID."
        try:
            playlists = await ctx.navidrome.get_playlists()
            target = next((p for p in playlists if p.id == needle), None)
            if target is None:
                needle_lower = needle.lower()
                target = next((p for p in playlists if p.name.lower() == needle_lower), None)
            if target is None:
                needle_lower = needle.lower()
                target = next((p for p in playlists if needle_lower in p.name.lower()), None)
            if target is None:
                return f"No playlist found matching '{needle}'."

            tracks = await ctx.navidrome.get_playlist_tracks(target.id)
        except (NavidromeError, ValueError) as exc:
            return f"Unable to load playlist: {exc}"

        if not tracks:
            return f"Playlist '{target.name}' is empty."

        started = await ctx.player.play_tracks(tracks, shuffle=shuffle)
        if not started:
            return "Failed to start playlist playback."
        return f"Playing playlist '{target.name}' ({len(tracks)} tracks). Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def pause_resume() -> str:
        """Toggle pause or resume on the currently playing track."""
        state = await ctx.player.pause_resume()
        if state == "stopped":
            return "Nothing is currently playing."
        return f"Playback is now {state}."

    @mcp.tool()
    async def stop() -> str:
        """Stop playback and clear the active queue."""
        await ctx.player.stop()
        return "Playback stopped."

    @mcp.tool()
    async def next_track() -> str:
        """Skip to the next track in the queue."""
        track = await ctx.player.next_track()
        if not track:
            return "Reached the end of the queue. Playback stopped."
        return f"Now playing: {track.title} — {track.artist}"

    @mcp.tool()
    async def previous_track() -> str:
        """Go back to the previous track in the queue."""
        track = await ctx.player.previous_track()
        if not track:
            return "Queue is empty."
        return f"Now playing: {track.title} — {track.artist}"

    @mcp.tool()
    async def now_playing() -> dict:
        """Get the currently playing track, playback state, elapsed time, volume, and repeat mode."""
        status = await ctx.player.get_status()
        return {
            "state": status.state,
            "current_track": status.current_track.model_dump() if status.current_track else None,
            "position_sec": status.position_sec,
            "duration_sec": status.duration_sec,
            "volume": status.volume,
            "repeat_mode": status.repeat_mode,
            "queue_remaining": max(0, len(status.queue) - status.queue_index - 1) if status.queue else 0,
        }

    @mcp.tool()
    async def list_playlists() -> list[dict]:
        """List all available playlists from Navidrome."""
        try:
            playlists = await ctx.navidrome.get_playlists()
        except NavidromeError as exc:
            return [{"error": str(exc)}]
        return [p.model_dump() for p in playlists]

    @mcp.tool()
    async def get_queue() -> dict:
        """Show the current playback queue."""
        status = await ctx.player.get_status()
        return {
            "queue_index": status.queue_index,
            "repeat_mode": status.repeat_mode,
            "tracks": [t.model_dump() for t in status.queue],
        }

    @mcp.tool()
    async def set_volume(level: int) -> str:
        """Set playback volume between 0 and 100."""
        applied = await ctx.player.set_volume(level)
        return f"Volume set to {applied}%."

    @mcp.tool()
    async def add_to_queue(query: str = "", song_id: str = "", play_next: bool = False) -> str:
        """Add a song (by song_id, search query, or YouTube URL) to the queue or play next."""
        clean_id = song_id.strip()
        clean_query = query.strip()
        try:
            if clean_id:
                tracks = [await ctx.navidrome.get_song(clean_id)]
            elif clean_query and is_youtube_url(clean_query):
                tracks = [await fetch_youtube_track(clean_query)]
            elif clean_query:
                res = await ctx.navidrome.search(query=clean_query, song_count=1, album_count=0, artist_count=0)
                tracks = res.songs
                if not tracks:
                    return f"No songs found matching '{clean_query}'."
            else:
                return "Provide either 'query' or 'song_id'."
        except (NavidromeError, ValueError, RuntimeError) as exc:
            return f"Unable to queue song: {exc}"

        added = await ctx.player.enqueue_tracks(tracks, play_next=play_next)
        if not added:
            return "Failed to queue song."
        position = "next in queue" if play_next else "to queue"
        return f"Added {position}: {added.title} — {added.artist}"

    @mcp.tool()
    async def remove_from_queue(index: int) -> str:
        """Remove a track from the queue by its 0-based index."""
        removed = await ctx.player.remove_from_queue(index)
        if not removed:
            return f"Invalid queue index: {index}."
        return f"Removed from queue: {removed.title} — {removed.artist}"

    @mcp.tool()
    async def jump_to_track(index: int) -> str:
        """Jump directly to a track in the queue by its 0-based index and play it."""
        track = await ctx.player.jump_to(index)
        if not track:
            return f"Invalid queue index: {index}."
        return f"Now playing: {track.title} — {track.artist}"

    @mcp.tool()
    async def clear_upcoming_queue() -> str:
        """Clear all upcoming tracks after the currently playing track."""
        count = await ctx.player.clear_upcoming()
        return f"Cleared {count} upcoming track(s) from the queue."

    @mcp.tool()
    async def shuffle_queue() -> str:
        """Shuffle all upcoming tracks in the queue."""
        count = await ctx.player.shuffle_upcoming()
        return f"Shuffled {count} upcoming track(s)."

    @mcp.tool()
    async def set_repeat_mode(mode: str) -> str:
        """Set queue repeat mode: 'off', 'one', or 'all'."""
        try:
            applied = await ctx.player.set_repeat_mode(mode)
        except ValueError as exc:
            return str(exc)
        return f"Repeat mode set to '{applied}'."

    @mcp.tool()
    async def play_album(name_or_id: str) -> str:
        """Play an album by Navidrome album ID or search query."""
        needle = name_or_id.strip()
        if not needle:
            return "Provide an album name or ID."
        try:
            album_id = needle
            res = await ctx.navidrome.search(query=needle, song_count=0, album_count=5, artist_count=0)
            if res.albums:
                exact = next((a for a in res.albums if a["name"].lower() == needle.lower()), None)
                album_id = (exact or res.albums[0])["id"]
            album_name, tracks = await ctx.navidrome.get_album_tracks(album_id)
        except (NavidromeError, ValueError) as exc:
            return f"Unable to play album: {exc}"
        if not tracks:
            return f"No tracks found for album '{needle}'."
        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start album playback."
        return f"Playing album '{album_name}' ({len(tracks)} tracks). Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def play_artist_top_songs(artist_name: str, count: int = 10) -> str:
        """Play top songs for an artist."""
        clean_artist = artist_name.strip()
        if not clean_artist:
            return "Provide an artist name."
        try:
            tracks = await ctx.navidrome.get_artist_top_tracks(clean_artist, count=max(1, min(50, count)))
        except NavidromeError as exc:
            return f"Unable to fetch artist top songs: {exc}"
        if not tracks:
            return f"No top songs found for '{clean_artist}'."
        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start playback."
        return f"Playing top {len(tracks)} songs for '{clean_artist}'. Now playing: {started.title}"

    @mcp.tool()
    async def play_similar_songs(song_id: str = "", count: int = 10) -> str:
        """Start a radio-style queue of songs similar to song_id (or the currently playing track)."""
        target_id = song_id.strip()
        if not target_id:
            status = await ctx.player.get_status()
            if not status.current_track:
                return "Nothing is currently playing; provide a 'song_id'."
            target_id = status.current_track.id
        try:
            tracks = await ctx.navidrome.get_similar_songs(target_id, count=max(1, min(50, count)))
        except (NavidromeError, ValueError) as exc:
            return f"Unable to fetch similar songs: {exc}"
        if not tracks:
            return "No similar songs found."
        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start radio playback."
        return f"Playing {len(tracks)} similar songs. Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def play_random_songs(count: int = 10, genre: str = "") -> str:
        """Play random songs from Navidrome, optionally filtered by genre."""
        try:
            tracks = await ctx.navidrome.get_random_songs(size=max(1, min(50, count)), genre=genre)
        except NavidromeError as exc:
            return f"Unable to fetch random songs: {exc}"
        if not tracks:
            return "No random songs found."
        started = await ctx.player.play_tracks(tracks)
        if not started:
            return "Failed to start playback."
        label = f" ({genre.strip()})" if genre.strip() else ""
        return f"Playing {len(tracks)} random songs{label}. Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def star_song(song_id: str = "", unstar: bool = False) -> str:
        """Star (favorite) or unstar a song by song_id (defaults to the currently playing track)."""
        target_id = song_id.strip()
        if not target_id:
            status = await ctx.player.get_status()
            if not status.current_track:
                return "Nothing is currently playing; provide a 'song_id'."
            target_id = status.current_track.id
        try:
            if unstar:
                await ctx.navidrome.unstar_song(target_id)
                return f"Unstarred song '{target_id}'."
            await ctx.navidrome.star_song(target_id)
            return f"Starred song '{target_id}'."
        except (NavidromeError, ValueError) as exc:
            return f"Unable to update star: {exc}"

    @mcp.tool()
    async def play_starred_songs(shuffle: bool = True) -> str:
        """Play all starred (favorite) songs from Navidrome."""
        try:
            tracks = await ctx.navidrome.get_starred_songs()
        except NavidromeError as exc:
            return f"Unable to fetch starred songs: {exc}"
        if not tracks:
            return "No starred songs found."
        started = await ctx.player.play_tracks(tracks, shuffle=shuffle)
        if not started:
            return "Failed to start playback."
        return f"Playing {len(tracks)} starred songs. Now playing: {started.title} — {started.artist}"

    @mcp.tool()
    async def get_lyrics(song_id: str = "") -> str:
        """Fetch lyrics for song_id (or the currently playing track)."""
        target_id = song_id.strip()
        artist = ""
        title = ""
        if not target_id:
            status = await ctx.player.get_status()
            if not status.current_track:
                return "Nothing is currently playing; provide a 'song_id'."
            target_id = status.current_track.id
            artist = status.current_track.artist
            title = status.current_track.title
        try:
            lyrics = await ctx.navidrome.get_lyrics(artist=artist, title=title, song_id=target_id)
        except (NavidromeError, ValueError) as exc:
            return f"Unable to fetch lyrics: {exc}"
        return lyrics or "No lyrics available for this track."

    @mcp.tool()
    async def play_youtube(url: str, queue: bool = False, play_next: bool = False) -> str:
        """Stream audio live from a YouTube URL via mpv (or queue it)."""
        try:
            track = await fetch_youtube_track(url)
        except (ValueError, RuntimeError) as exc:
            return f"Unable to load YouTube URL: {exc}"

        if queue or play_next:
            added = await ctx.player.enqueue_tracks([track], play_next=play_next)
            if not added:
                return "Failed to queue YouTube track."
            where = "next in queue" if play_next else "to queue"
            return f"Added {where}: {added.title} — {added.artist}"

        started = await ctx.player.play_tracks([track])
        if not started:
            return "Failed to start YouTube playback."
        return f"Now playing from YouTube: {started.title} — {started.artist}"

    return mcp
