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

  const items = (status.queue || []).map((track, idx) => {
    const li = document.createElement("li");
    li.className = idx === status.queue_index ? "list-item active" : "list-item";
    const label = document.createElement("span");
    label.textContent = `${track.title} — ${track.artist}`;
    li.appendChild(label);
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

searchForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = searchInput.value.trim();
  if (!q) return;
  const data = await apiFetch(`/api/search?q=${encodeURIComponent(q)}`);
  const nodes = (data.songs || []).map((song) => {
    const li = document.createElement("li");
    li.className = "list-item";

    const label = document.createElement("span");
    label.textContent = `${song.title} — ${song.artist} (${formatTime(song.duration)})`;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm";
    btn.textContent = "Play";
    btn.addEventListener("click", async () => {
      await apiFetch("/api/play", {
        method: "POST",
        body: JSON.stringify({ song_id: song.id }),
      });
      await refreshStatus();
    });

    li.appendChild(label);
    li.appendChild(btn);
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
