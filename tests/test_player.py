"""Unit tests for MpvPlayer queue and state management."""

from __future__ import annotations

import pytest

from navidrome_mcp.navidrome import Track
from navidrome_mcp.player import MpvPlayer


class FakeProcess:
    returncode = None

    async def wait(self) -> int:
        return 0

    def kill(self) -> None:
        self.returncode = -9


@pytest.mark.asyncio
async def test_player_queue_and_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list] = []

    player = MpvPlayer(
        mpv_path="mpv",
        initial_volume=70,
        stream_url_builder=lambda song_id: f"https://music.local/rest/stream?id={song_id}",
    )
    player._process = FakeProcess()  # type: ignore[assignment]

    async def fake_ensure_running() -> None:
        return None

    async def fake_send_ipc(cmd: list):
        commands.append(cmd)
        if cmd[0] == "get_property" and cmd[1] == "time-pos":
            return 12.5
        if cmd[0] == "get_property" and cmd[1] == "duration":
            return 252.0
        return None

    monkeypatch.setattr(player, "ensure_running", fake_ensure_running)
    monkeypatch.setattr(player, "_send_ipc", fake_send_ipc)

    tracks = [
        Track(id="1", title="Dhaaga", artist="Niladri Kumar", duration=252),
        Track(id="2", title="Khudi", artist="The Local Train", duration=240),
    ]

    started = await player.play_tracks(tracks)
    assert started is not None
    assert started.title == "Dhaaga"
    assert commands[0] == ["loadfile", "https://music.local/rest/stream?id=1", "replace"]

    status = await player.get_status()
    assert status.state == "playing"
    assert status.position_sec == 12.5
    assert len(status.queue) == 2

    state = await player.pause_resume()
    assert state == "paused"

    nxt = await player.next_track()
    assert nxt is not None
    assert nxt.id == "2"

    prev = await player.previous_track()
    assert prev is not None
    assert prev.id == "1"

    vol = await player.set_volume(95)
    assert vol == 95

    await player.stop()
    status_after = await player.get_status()
    assert status_after.state == "stopped"
    assert status_after.queue == []


@pytest.mark.asyncio
async def test_player_queue_management_and_repeat(monkeypatch: pytest.MonkeyPatch) -> None:
    player = MpvPlayer(
        mpv_path="mpv",
        stream_url_builder=lambda song_id: f"https://music.local/rest/stream?id={song_id}",
    )
    player._process = FakeProcess()  # type: ignore[assignment]

    async def fake_ensure_running() -> None:
        return None

    async def fake_send_ipc(_cmd: list):
        return None

    monkeypatch.setattr(player, "ensure_running", fake_ensure_running)
    monkeypatch.setattr(player, "_send_ipc", fake_send_ipc)

    t1 = Track(id="1", title="One")
    t2 = Track(id="2", title="Two")
    t3 = Track(id="3", title="Three")
    t4 = Track(id="4", title="Four")

    await player.play_tracks([t1])
    await player.enqueue_tracks([t3])
    await player.enqueue_tracks([t2], play_next=True)

    status = await player.get_status()
    assert [t.id for t in status.queue] == ["1", "2", "3"]

    jumped = await player.jump_to(2)
    assert jumped is not None and jumped.id == "3"

    removed = await player.remove_from_queue(0)
    assert removed is not None and removed.id == "1"
    status = await player.get_status()
    assert status.queue_index == 1  # shifted left after removing index 0

    await player.enqueue_tracks([t4])
    assert await player.shuffle_upcoming() == 1
    assert await player.clear_upcoming() == 1
    assert len((await player.get_status()).queue) == 2

    # Repeat one replays current track on auto_advance
    assert await player.set_repeat_mode("one") == "one"
    replayed = await player.next_track(auto_advance=True)
    assert replayed is not None and replayed.id == "3"

    # Repeat all wraps back to index 0 at the end of the queue
    assert await player.set_repeat_mode("all") == "all"
    wrapped = await player.next_track(auto_advance=True)
    assert wrapped is not None and wrapped.id == "2"

    with pytest.raises(ValueError):
        await player.set_repeat_mode("invalid")


@pytest.mark.asyncio
async def test_player_state_persistence_and_paused_restore(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_path = tmp_path / "state.json"

    player1 = MpvPlayer(
        mpv_path="mpv",
        initial_volume=80,
        stream_url_builder=lambda song_id: f"https://music.local/rest/stream?id={song_id}",
        state_file=state_path,
    )
    player1._process = FakeProcess()  # type: ignore[assignment]

    async def fake_ensure_running() -> None:
        return None

    async def fake_send_ipc(cmd: list):
        if cmd == ["get_property", "time-pos"]:
            return 42.3
        return None

    monkeypatch.setattr(player1, "ensure_running", fake_ensure_running)
    monkeypatch.setattr(player1, "_send_ipc", fake_send_ipc)

    tracks = [
        Track(id="1", title="Dhaaga", artist="Niladri Kumar", duration=252),
        Track(id="2", title="Khudi", artist="The Local Train", duration=240),
    ]
    await player1.play_tracks(tracks)
    await player1.set_volume(65)
    await player1.set_repeat_mode("all")
    await player1.shutdown()

    assert state_path.exists()

    # Create a brand new MpvPlayer instance (simulating server restart)
    commands2: list[list] = []
    player2 = MpvPlayer(
        mpv_path="mpv",
        initial_volume=80,
        stream_url_builder=lambda song_id: f"https://music.local/rest/stream?id={song_id}",
        state_file=state_path,
    )
    status = await player2.get_status()
    assert status.state == "paused"
    assert status.current_track is not None and status.current_track.id == "1"
    assert len(status.queue) == 2
    assert status.volume == 65
    assert status.repeat_mode == "all"
    assert status.position_sec == 42.3

    async def fake_ensure_running2() -> None:
        player2._process = FakeProcess()  # type: ignore[assignment]

    async def fake_send_ipc2(cmd: list):
        commands2.append(cmd)
        return None

    monkeypatch.setattr(player2, "ensure_running", fake_ensure_running2)
    monkeypatch.setattr(player2, "_send_ipc", fake_send_ipc2)

    # Resuming launches mpv and seeks to the saved position
    new_state = await player2.pause_resume()
    assert new_state == "playing"
    assert ["set_property", "start", 42.3] in commands2
    assert ["loadfile", "https://music.local/rest/stream?id=1", "replace"] in commands2
