"use strict";

const loginCard = document.getElementById("login-card");
const dashboard = document.getElementById("dashboard");
const logoutBtn = document.getElementById("logout-btn");
const loginForm = document.getElementById("login-form");
const loginError = document.getElementById("login-error");
const tokenInput = document.getElementById("token-input");

const stateBadge = document.getElementById("state-badge");
const trackTitle = document.getElementById("track-title");
const trackMeta = document.getElementById("track-meta");
const trackTime = document.getElementById("track-time");
const volumeSlider = document.getElementById("volume-slider");
const volumeValue = document.getElementById("volume-value");
const repeatBtn = document.getElementById("repeat-btn");
const lyricsBox = document.getElementById("lyrics-box");
const actionStatus = document.getElementById("action-status");

const searchForm = document.getElementById("search-form");
const searchInput = document.getElementById("search-input");
const searchResults = document.getElementById("search-results");
const playlistsList = document.getElementById("playlists-list");
const queueList = document.getElementById("queue-list");

const settingsForm = document.getElementById("settings-form");
const settingDefaultVolume = document.getElementById("setting-default-volume");
const settingSearchLimit = document.getElementById("setting-search-limit");
const settingAutoScrobble = document.getElementById("setting-auto-scrobble");
const settingQueueMatches = document.getElementById("setting-queue-matches");
const settingsStatus = document.getElementById("settings-status");

let pollTimer = null;
let currentRepeatMode = "off";

function setActionStatus(message) {
  if (!message) {
    actionStatus.classList.add("hidden");
    actionStatus.textContent = "";
    return;
  }
  actionStatus.textContent = message;
  actionStatus.classList.remove("hidden");
}

function formatTime(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (resp.status === 401) {
    showLogin();
    throw new Error("Unauthorized");
  }
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: "Request failed" }));
    throw new Error(err.detail || "Request failed");
  }
  return resp.json();
}

function showLogin() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  loginCard.classList.remove("hidden");
  dashboard.classList.add("hidden");
  logoutBtn.classList.add("hidden");
}

function showDashboard() {
  loginCard.classList.add("hidden");
  dashboard.classList.remove("hidden");
  logoutBtn.classList.remove("hidden");
  refreshAll();
  if (!pollTimer) {
    pollTimer = setInterval(refreshStatus, 2000);
  }
}

function renderStatus(status) {
  stateBadge.textContent = status.state || "stopped";
  if (status.current_track) {
    trackTitle.textContent = status.current_track.title;
    trackMeta.textContent = `${status.current_track.artist} — ${status.current_track.album}`;
  } else {
    trackTitle.textContent = "Nothing playing";
    trackMeta.textContent = "—";
  }
  trackTime.textContent = `${formatTime(status.position_sec)} / ${formatTime(status.duration_sec)}`;
  if (document.activeElement !== volumeSlider) {
    volumeSlider.value = String(status.volume ?? 80);
    volumeValue.textContent = String(status.volume ?? 80);
  }
  currentRepeatMode = status.repeat_mode || "off";
  repeatBtn.textContent = `Repeat: ${currentRepeatMode}`;

  const items = (status.queue || []).map((track, idx) => {
    const li = document.createElement("li");
    li.className = idx === status.queue_index ? "list-item active" : "list-item";

    const label = document.createElement("span");
    label.className = "queue-label";
    label.textContent = `${idx + 1}. ${track.title} — ${track.artist}`;
    label.title = "Click to jump to this track";
    label.addEventListener("click", async () => {
      try {
        await apiFetch("/api/queue/jump", {
          method: "POST",
          body: JSON.stringify({ index: idx }),
        });
        await refreshStatus();
      } catch (err) {
        setActionStatus(err.message);
      }
    });

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-secondary btn-sm";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove from queue";
    removeBtn.addEventListener("click", async () => {
      try {
        await apiFetch("/api/queue/remove", {
          method: "POST",
          body: JSON.stringify({ index: idx }),
        });
        await refreshStatus();
      } catch (err) {
        setActionStatus(err.message);
      }
    });

    li.appendChild(label);
    li.appendChild(removeBtn);
    return li;
  });
  if (items.length === 0) {
    const empty = document.createElement("li");
    empty.className = "muted small";
    empty.textContent = "Queue is empty";
    queueList.replaceChildren(empty);
  } else {
    queueList.replaceChildren(...items);
  }
}

async function refreshStatus() {
  try {
    const status = await apiFetch("/api/status");
    renderStatus(status);
  } catch {
    // Handled by apiFetch on 401
  }
}

async function loadPlaylists() {
  try {
    const data = await apiFetch("/api/playlists");
    const nodes = (data.playlists || []).map((pl) => {
      const li = document.createElement("li");
      li.className = "list-item";

      const label = document.createElement("span");
      label.textContent = `${pl.name} (${pl.song_count})`;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm";
      btn.textContent = "Play";
      btn.addEventListener("click", async () => {
        await apiFetch("/api/play-playlist", {
          method: "POST",
          body: JSON.stringify({ playlist_id: pl.id, shuffle: false }),
        });
        await refreshStatus();
      });

      li.appendChild(label);
      li.appendChild(btn);
      return li;
    });
    playlistsList.replaceChildren(...nodes);
  } catch {
    // Ignore transient errors
  }
}

async function loadSettings() {
  try {
    const s = await apiFetch("/api/settings");
    settingDefaultVolume.value = String(s.default_volume);
    settingSearchLimit.value = String(s.search_limit);
    settingAutoScrobble.checked = Boolean(s.auto_scrobble);
    settingQueueMatches.checked = Boolean(s.queue_search_matches);
  } catch {
    // Ignore
  }
}

async function refreshAll() {
  await Promise.all([refreshStatus(), loadPlaylists(), loadSettings()]);
}

loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  loginError.classList.add("hidden");
  try {
    await apiFetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({ token: tokenInput.value }),
    });
    tokenInput.value = "";
    showDashboard();
  } catch (err) {
    loginError.textContent = err.message || "Authentication failed";
    loginError.classList.remove("hidden");
  }
});

logoutBtn.addEventListener("click", async () => {
  await fetch("/auth/logout", { method: "POST", credentials: "same-origin" });
  showLogin();
});

document.getElementById("prev-btn").addEventListener("click", async () => {
  await apiFetch("/api/prev", { method: "POST" });
  await refreshStatus();
});

document.getElementById("pause-btn").addEventListener("click", async () => {
  await apiFetch("/api/pause", { method: "POST" });
  await refreshStatus();
});

document.getElementById("stop-btn").addEventListener("click", async () => {
  await apiFetch("/api/stop", { method: "POST" });
  await refreshStatus();
});

document.getElementById("next-btn").addEventListener("click", async () => {
  await apiFetch("/api/next", { method: "POST" });
  await refreshStatus();
});

repeatBtn.addEventListener("click", async () => {
  const order = ["off", "all", "one"];
  const nextMode = order[(order.indexOf(currentRepeatMode) + 1) % order.length];
  try {
    await apiFetch("/api/repeat", {
      method: "POST",
      body: JSON.stringify({ mode: nextMode }),
    });
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("star-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/star", {
      method: "POST",
      body: JSON.stringify({}),
    });
    setActionStatus(res.starred ? "Starred current track." : "Unstarred track.");
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("similar-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/play-similar", {
      method: "POST",
      body: JSON.stringify({ count: 10 }),
    });
    setActionStatus(`Loaded ${res.count} similar songs.`);
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("random-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/play-random", {
      method: "POST",
      body: JSON.stringify({ count: 10 }),
    });
    setActionStatus(`Loaded ${res.count} random songs.`);
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("starred-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/play-starred", {
      method: "POST",
      body: JSON.stringify({ shuffle: true }),
    });
    setActionStatus(`Playing ${res.count} starred songs.`);
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("lyrics-btn").addEventListener("click", async () => {
  if (!lyricsBox.classList.contains("hidden")) {
    lyricsBox.classList.add("hidden");
    return;
  }
  try {
    const res = await apiFetch("/api/lyrics");
    lyricsBox.textContent = res.lyrics || "No lyrics available for this track.";
    lyricsBox.classList.remove("hidden");
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("shuffle-queue-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/queue/shuffle", { method: "POST" });
    setActionStatus(`Shuffled ${res.shuffled} upcoming track(s).`);
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

document.getElementById("clear-queue-btn").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/queue/clear", { method: "POST" });
    setActionStatus(`Cleared ${res.cleared} upcoming track(s).`);
    await refreshStatus();
  } catch (err) {
    setActionStatus(err.message);
  }
});

volumeSlider.addEventListener("input", () => {
  volumeValue.textContent = volumeSlider.value;
});

volumeSlider.addEventListener("change", async () => {
  const level = Number(volumeSlider.value);
  volumeValue.textContent = String(level);
  try {
    await apiFetch("/api/volume", {
      method: "POST",
      body: JSON.stringify({ level }),
    });
  } catch {
    // Handled by apiFetch on 401
  }
});

function isYouTubeUrl(value) {
  return /^https?:\/\/(www\.|m\.|music\.)?(youtube\.com|youtu\.be)\//i.test(value.trim());
}

searchForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = searchInput.value.trim();
  if (!q) return;
  if (isYouTubeUrl(q)) {
    try {
      setActionStatus("Loading YouTube audio...");
      const res = await apiFetch("/api/play-youtube", {
        method: "POST",
        body: JSON.stringify({ url: q }),
      });
      setActionStatus(`Playing from YouTube: ${res.playing?.title || q}`);
      searchInput.value = "";
      await refreshStatus();
    } catch (err) {
      setActionStatus(err.message);
    }
    return;
  }
  const data = await apiFetch(`/api/search?q=${encodeURIComponent(q)}`);
  const nodes = (data.songs || []).map((song) => {
    const li = document.createElement("li");
    li.className = "list-item";

    const label = document.createElement("span");
    label.textContent = `${song.title} — ${song.artist} (${formatTime(song.duration)})`;

    const actions = document.createElement("div");
    actions.className = "btn-group";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-sm";
    playBtn.textContent = "Play";
    playBtn.addEventListener("click", async () => {
      await apiFetch("/api/play", {
        method: "POST",
        body: JSON.stringify({ song_id: song.id }),
      });
      await refreshStatus();
    });

    const nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.className = "btn btn-secondary btn-sm";
    nextBtn.textContent = "Next";
    nextBtn.title = "Play right after current track";
    nextBtn.addEventListener("click", async () => {
      await apiFetch("/api/queue/add", {
        method: "POST",
        body: JSON.stringify({ song_id: song.id, play_next: true }),
      });
      setActionStatus(`Queued next: ${song.title}`);
      await refreshStatus();
    });

    const queueBtn = document.createElement("button");
    queueBtn.type = "button";
    queueBtn.className = "btn btn-secondary btn-sm";
    queueBtn.textContent = "+ Queue";
    queueBtn.addEventListener("click", async () => {
      await apiFetch("/api/queue/add", {
        method: "POST",
        body: JSON.stringify({ song_id: song.id, play_next: false }),
      });
      setActionStatus(`Added to queue: ${song.title}`);
      await refreshStatus();
    });

    actions.appendChild(playBtn);
    actions.appendChild(nextBtn);
    actions.appendChild(queueBtn);
    li.appendChild(label);
    li.appendChild(actions);
    return li;
  });
  if (nodes.length === 0) {
    const empty = document.createElement("li");
    empty.className = "muted small";
    empty.textContent = "No songs found";
    searchResults.replaceChildren(empty);
  } else {
    searchResults.replaceChildren(...nodes);
  }
});

document.getElementById("refresh-playlists-btn").addEventListener("click", loadPlaylists);

settingsForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  settingsStatus.textContent = "Saving...";
  try {
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        default_volume: Number(settingDefaultVolume.value),
        search_limit: Number(settingSearchLimit.value),
        auto_scrobble: settingAutoScrobble.checked,
        queue_search_matches: settingQueueMatches.checked,
      }),
    });
    settingsStatus.textContent = "Saved";
  } catch (err) {
    settingsStatus.textContent = err.message || "Save failed";
  }
});

// Check if session cookie is already valid on load
refreshStatus()
  .then(() => showDashboard())
  .catch(() => showLogin());
