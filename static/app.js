"use strict";

/* ------------------------------------------------------------------ helpers */
const $ = (selector, root = document) => root.querySelector(selector);

const ICON_PLAY = "▶";
const ICON_PAUSE = "❚❚";

const ESCAPES = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ESCAPES[char]);
}

function initials(name) {
  const words = String(name || "")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return "◉";
  const second = words.length > 1 ? words[1][0] : "";
  return (words[0][0] + second).toUpperCase();
}

function formatTime(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) {
    return "--:--";
  }
  const total = Math.max(0, Math.floor(Number(seconds)));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (value) => String(value).padStart(2, "0");
  return hours
    ? `${hours}:${pad(minutes)}:${pad(secs)}`
    : `${minutes}:${pad(secs)}`;
}

function formatDate(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function artMarkup(image, title) {
  const letter = escapeHtml(initials(title));
  const img = image
    ? `<img src="${escapeHtml(image)}" alt="" loading="lazy" onerror="this.remove()">`
    : "";
  return `<div class="card-art"><span class="art-letter">${letter}</span>${img}</div>`;
}

function plural(count, singular, pluralForm = `${singular}s`) {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

/* -------------------------------------------------------------------- state */
const state = {
  radioResults: [],
  podcastResults: [],
  favorites: { stations: [], podcasts: [] },
  stationKeys: new Set(),
  podcastKeys: new Set(),
  detail: null,
  queue: [],
  queueIndex: -1,
  status: null,
  polling: false,
  seekDragging: false,
  volumeDragging: false,
  volumeTouchedAt: 0,
  settings: null,
  nowArtKey: "",
  nowArtToken: 0,
};

const els = {
  conn: $("#conn"),
  connLabel: $("#conn-label"),
  settingsBtn: $("#settings-btn"),
  tabs: Array.from(document.querySelectorAll(".tab")),
  views: Array.from(document.querySelectorAll(".view")),
  radioSearch: $("#radio-search"),
  radioQuery: $("#radio-q"),
  radioAdd: $("#radio-add"),
  radioAddName: $("#radio-add-name"),
  radioAddUrl: $("#radio-add-url"),
  radioResults: $("#radio-results"),
  radioHeading: $("#radio-heading"),
  radioNote: $("#radio-note"),
  podcastSearch: $("#podcast-search"),
  podcastQuery: $("#podcast-q"),
  podcastAdd: $("#podcast-add"),
  podcastAddUrl: $("#podcast-add-url"),
  podcastResults: $("#podcast-results"),
  podcastHeading: $("#podcast-heading"),
  podcastNote: $("#podcast-note"),
  podcastSearchBlock: $("#podcast-search-block"),
  detail: $("#podcast-detail"),
  favoriteStations: $("#favorite-stations"),
  favoritePodcasts: $("#favorite-podcasts"),
  stationFavNote: $("#station-fav-note"),
  podcastFavNote: $("#podcast-fav-note"),
  favCount: $("#fav-count"),
  btnPrev: $("#btn-prev"),
  btnPlayPause: $("#btn-playpause"),
  ppIcon: $("#pp-icon"),
  btnStop: $("#btn-stop"),
  btnNext: $("#btn-next"),
  seekWrap: $("#seek-wrap"),
  seek: $("#seek"),
  timePos: $("#time-pos"),
  timeDur: $("#time-dur"),
  speedWrap: $("#speed-wrap"),
  speed: $("#speed"),
  volume: $("#volume"),
  volLabel: $("#vol-label"),
  nowArt: $("#now-art"),
  nowLetter: $("#now-letter"),
  nowImg: $("#now-img"),
  nowTitle: $("#now-title"),
  nowSub: $("#now-sub"),
  nowIcy: $("#now-icy"),
  modal: $("#modal"),
  modalClose: $("#modal-close"),
  aboutText: $("#about-text"),
  powerSection: $("#power-section"),
  restoreStarters: $("#restore-starters"),
  rebootBtn: $("#reboot-btn"),
  shutdownBtn: $("#shutdown-btn"),
  toast: $("#toast"),
};

/* ---------------------------------------------------------------------- api */
async function api(path, { method = "GET", body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new Error("Cannot reach the Pi. Check the network connection.");
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      if (data && data.detail) {
        message =
          typeof data.detail === "string"
            ? data.detail
            : JSON.stringify(data.detail);
      }
    } catch {
      /* keep the status text */
    }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}

let toastTimer = null;
function toast(message, kind = "info") {
  els.toast.textContent = message;
  els.toast.dataset.kind = kind === "error" ? "error" : "";
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    els.toast.hidden = true;
  }, 3600);
}

/* ------------------------------------------------------------------ rendering */
function isStationSaved(station) {
  return Boolean(
    (station.stationuuid && state.stationKeys.has(station.stationuuid)) ||
      (station.url && state.stationKeys.has(station.url))
  );
}

function stationCard(station, index) {
  const saved = isStationSaved(station);
  const meta = [station.tags, station.country].filter(Boolean).join(" · ");
  const quality = [station.codec, station.bitrate ? `${station.bitrate}k` : ""]
    .filter(Boolean)
    .join(" ");
  return `<article class="card" role="button" tabindex="0" data-index="${index}"
      data-station-url="${escapeHtml(station.url || "")}"
      aria-label="Play ${escapeHtml(station.name || "station")}">
    ${artMarkup(station.favicon, station.name)}
    <div class="card-body">
      <h3 class="card-title">${escapeHtml(station.name || "Radio station")}</h3>
      <p class="card-meta">${escapeHtml(meta || "Live radio")}</p>
      <div class="card-foot">
        <span class="tag">${escapeHtml(quality || "live")}</span>
        <button class="star ${saved ? "is-on" : ""}" type="button" data-star
          aria-label="${saved ? "Remove from favorites" : "Add to favorites"}"
          title="${saved ? "Remove from favorites" : "Add to favorites"}">${saved ? "★" : "☆"}</button>
      </div>
    </div>
  </article>`;
}

function podcastCard(podcast, index) {
  const saved = state.podcastKeys.has(podcast.feed_url);
  const meta = podcast.author || "Podcast";
  let note = "Podcast";
  if (podcast.episode_count) note = plural(podcast.episode_count, "episode");
  else if (podcast.is_starter) note = "Starter show";
  return `<article class="card" role="button" tabindex="0" data-index="${index}"
      data-feed="${escapeHtml(podcast.feed_url)}"
      aria-label="Open ${escapeHtml(podcast.title || "podcast")}">
    ${artMarkup(podcast.image, podcast.title)}
    <div class="card-body">
      <h3 class="card-title">${escapeHtml(podcast.title || "Podcast")}</h3>
      <p class="card-meta">${escapeHtml(meta)}</p>
      <div class="card-foot">
        <span class="tag">${escapeHtml(note)}</span>
        <button class="star ${saved ? "is-on" : ""}" type="button" data-star
          aria-label="${saved ? "Remove from favorites" : "Add to favorites"}"
          title="${saved ? "Remove from favorites" : "Add to favorites"}">${saved ? "★" : "☆"}</button>
      </div>
    </div>
  </article>`;
}

function renderRadioResults() {
  els.radioResults.innerHTML =
    state.radioResults.map((station, index) => stationCard(station, index)).join("") ||
    `<div class="empty">No stations found. Try another search.</div>`;
  highlightPlayingStation();
}

function renderPodcastResults() {
  els.podcastResults.innerHTML =
    state.podcastResults.map((podcast, index) => podcastCard(podcast, index)).join("") ||
    `<div class="empty">Search for a show above, or open one from Favorites.</div>`;
}

function renderFavoriteStations() {
  els.favoriteStations.innerHTML =
    state.favorites.stations
      .map((station, index) => stationCard(station, index))
      .join("") ||
    `<div class="empty">No favorite stations yet. Open the Radio tab to add some.</div>`;
  els.stationFavNote.textContent = plural(state.favorites.stations.length, "station");
  highlightPlayingStation();
}

function renderFavoritePodcasts() {
  els.favoritePodcasts.innerHTML =
    state.favorites.podcasts
      .map((podcast, index) => podcastCard(podcast, index))
      .join("") ||
    `<div class="empty">No favorite podcasts yet. Search the Podcasts tab to add some.</div>`;
  els.podcastFavNote.textContent = plural(state.favorites.podcasts.length, "show");
}

function updateCounts() {
  const total = state.favorites.stations.length + state.favorites.podcasts.length;
  els.favCount.textContent = String(total);
}

function renderSkeletons(container, count) {
  container.innerHTML = Array.from(
    { length: count },
    () =>
      `<div class="card skeleton"><div class="card-art"></div><div class="card-body"><div class="line w70"></div><div class="line w40"></div></div></div>`
  ).join("");
}

function highlightPlayingStation() {
  const status = state.status;
  const activeUrl =
    status && status.connected && status.kind === "station" ? status.url : null;
  document.querySelectorAll(".card[data-station-url]").forEach((card) => {
    card.classList.toggle(
      "is-playing",
      Boolean(activeUrl && card.dataset.stationUrl === activeUrl)
    );
  });
}

/* ------------------------------------------------------------------ favorites */
async function loadFavorites() {
  const [stationsData, podcastsData] = await Promise.all([
    api("/api/favorites/stations"),
    api("/api/favorites/podcasts"),
  ]);
  state.favorites.stations = stationsData.stations || [];
  state.favorites.podcasts = podcastsData.podcasts || [];

  state.stationKeys = new Set();
  for (const station of state.favorites.stations) {
    if (station.stationuuid) state.stationKeys.add(station.stationuuid);
    if (station.url) state.stationKeys.add(station.url);
  }
  state.podcastKeys = new Set(
    state.favorites.podcasts.map((podcast) => podcast.feed_url)
  );

  renderFavoriteStations();
  renderFavoritePodcasts();
  updateCounts();
  if (state.radioResults.length) renderRadioResults();
  if (state.podcastResults.length) renderPodcastResults();
  updateDetailFavorite();
}

async function toggleStationFavorite(station) {
  const existing = state.favorites.stations.find(
    (favorite) =>
      (favorite.stationuuid &&
        station.stationuuid &&
        favorite.stationuuid === station.stationuuid) ||
      (favorite.url && favorite.url === station.url)
  );
  try {
    if (existing) {
      await api(`/api/favorites/stations/${existing.id}`, { method: "DELETE" });
      toast("Removed from favorites");
    } else {
      await api("/api/favorites/stations", {
        method: "POST",
        body: {
          name: station.name || "",
          url: station.url,
          stationuuid: station.stationuuid || "",
          favicon: station.favicon || "",
          country: station.country || "",
          tags: station.tags || "",
          codec: station.codec || "",
          bitrate: station.bitrate || 0,
          homepage: station.homepage || "",
        },
      });
      toast("Saved to favorites");
    }
    await loadFavorites();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function togglePodcastFavorite(podcast) {
  const existing = state.favorites.podcasts.find(
    (favorite) => favorite.feed_url === podcast.feed_url
  );
  try {
    if (existing) {
      await api(`/api/favorites/podcasts/${existing.id}`, { method: "DELETE" });
      toast("Podcast removed");
    } else {
      const data = await api("/api/favorites/podcasts", {
        method: "POST",
        body: { feed_url: podcast.feed_url },
      });
      if (data.feed && state.detail && state.detail.feed_url === podcast.feed_url) {
        state.detail = { ...state.detail, ...data.feed };
      }
      toast("Podcast saved");
    }
    await loadFavorites();
  } catch (error) {
    toast(error.message, "error");
  }
}

/* --------------------------------------------------------------------- search */
async function loadPopular() {
  els.radioHeading.textContent = "Popular right now";
  els.radioNote.textContent = "Loading…";
  renderSkeletons(els.radioResults, 8);
  try {
    const data = await api("/api/stations/search?limit=24");
    state.radioResults = data.results || [];
    els.radioNote.textContent = plural(state.radioResults.length, "station");
    renderRadioResults();
  } catch (error) {
    state.radioResults = [];
    els.radioResults.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
    els.radioNote.textContent = "";
  }
}

async function searchRadio(query) {
  els.radioHeading.textContent = `Results for “${query}”`;
  els.radioNote.textContent = "Searching…";
  renderSkeletons(els.radioResults, 8);
  try {
    const data = await api(
      `/api/stations/search?q=${encodeURIComponent(query)}&limit=30`
    );
    state.radioResults = data.results || [];
    els.radioNote.textContent = plural(state.radioResults.length, "station");
    renderRadioResults();
  } catch (error) {
    state.radioResults = [];
    els.radioResults.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
    els.radioNote.textContent = "";
  }
}

async function searchPodcasts(query) {
  els.podcastSearchBlock.hidden = false;
  els.detail.hidden = true;
  state.detail = null;
  els.podcastHeading.textContent = `Results for “${query}”`;
  els.podcastNote.textContent = "Searching…";
  renderSkeletons(els.podcastResults, 8);
  try {
    const data = await api(
      `/api/podcasts/search?q=${encodeURIComponent(query)}&limit=25`
    );
    state.podcastResults = data.results || [];
    els.podcastNote.textContent = plural(state.podcastResults.length, "show");
    renderPodcastResults();
  } catch (error) {
    state.podcastResults = [];
    els.podcastResults.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
    els.podcastNote.textContent = "";
  }
}

/* ------------------------------------------------------------------ playback */
function stationItem(station) {
  return {
    kind: "station",
    url: station.url,
    title: station.name || "Radio station",
    subtitle: [station.tags, station.country].filter(Boolean).join(" · "),
    image: station.favicon || "",
  };
}

function episodeItem(feed, episode) {
  return {
    kind: "podcast",
    url: episode.url,
    title: episode.title,
    subtitle: feed.title,
    image: episode.image || feed.image || "",
    feed_url: feed.feed_url,
    episode_title: episode.title,
    duration: episode.duration || null,
  };
}

async function playItem(item) {
  if (!item || !item.url) return;
  try {
    const result = await api("/api/play", { method: "POST", body: item });
    if (result && result.resume_from) {
      toast(`Resuming at ${formatTime(result.resume_from)}`);
    }
    await poll();
  } catch (error) {
    toast(error.message, "error");
  }
}

function playStation(station, list) {
  const playable = list.filter((entry) => entry && entry.url);
  const index = playable.findIndex((entry) => entry.url === station.url);
  state.queue = playable.map(stationItem);
  state.queueIndex = Math.max(0, index);
  return playItem(state.queue[state.queueIndex]);
}

function playEpisode(feed, index) {
  const episodes = feed.episodes || [];
  if (!episodes[index]) return;
  state.queue = episodes.map((episode) => episodeItem(feed, episode));
  state.queueIndex = index;
  return playItem(state.queue[index]);
}

async function skip(delta) {
  const next = state.queueIndex + delta;
  if (next < 0 || next >= state.queue.length) return;
  state.queueIndex = next;
  await playItem(state.queue[next]);
}

/* -------------------------------------------------------------------- detail */
function episodeRow(episode, index) {
  const meta = [formatDate(episode.published), episode.duration ? formatTime(episode.duration) : ""]
    .filter(Boolean)
    .join(" · ");
  return `<button class="episode" type="button" data-episode="${index}">
    <span class="episode-main">
      <span class="episode-title">${escapeHtml(episode.title)}</span>
      <span class="episode-meta">${escapeHtml(meta || "Episode")}</span>
    </span>
    <span class="episode-play" aria-hidden="true">▶</span>
  </button>`;
}

function renderDetail() {
  const feed = state.detail;
  if (!feed) return;
  const saved = state.podcastKeys.has(feed.feed_url);
  const episodes = feed.episodes || [];
  const meta = [feed.author, plural(episodes.length, "episode")]
    .filter(Boolean)
    .join(" · ");
  els.detail.innerHTML = `
    <div class="detail-top">
      <button class="btn ghost" type="button" data-back>← Back to search</button>
      <button class="btn ${saved ? "is-on" : ""}" type="button" data-detail-favorite>${saved ? "★ Saved" : "☆ Save show"}</button>
    </div>
    <div class="detail-head">
      ${artMarkup(feed.image, feed.title)}
      <div>
        <p class="eyebrow">Podcast</p>
        <h2>${escapeHtml(feed.title)}</h2>
        <p class="muted">${escapeHtml(meta)}</p>
        ${feed.description ? `<p class="detail-desc">${escapeHtml(feed.description)}</p>` : ""}
      </div>
    </div>
    <div class="section-head">
      <h3>Latest episodes</h3>
      <span class="muted">${episodes.length}</span>
    </div>
    <div class="episode-list">
      ${episodes.length ? episodes.map(episodeRow).join("") : `<p class="empty">No episodes found in this feed.</p>`}
    </div>`;
}

function updateDetailFavorite() {
  if (els.detail.hidden || !state.detail) return;
  const button = $("[data-detail-favorite]", els.detail);
  if (!button) return;
  const saved = state.podcastKeys.has(state.detail.feed_url);
  button.classList.toggle("is-on", saved);
  button.textContent = saved ? "★ Saved" : "☆ Save show";
}

async function openPodcast(feedUrl) {
  // The detail panel lives in the Podcasts view, so a card opened from
  // Favorites needs to bring that tab forward first.
  switchTab("podcasts");
  els.detail.hidden = false;
  els.podcastSearchBlock.hidden = true;
  state.detail = null;
  els.detail.innerHTML = `
    <div class="detail-top"><button class="btn ghost" type="button" data-back>← Back to search</button></div>
    <p class="muted">Loading show…</p>`;
  els.detail.scrollIntoView({ behavior: "smooth", block: "start" });
  try {
    const data = await api(
      `/api/podcasts/feed?url=${encodeURIComponent(feedUrl)}`
    );
    state.detail = data.feed;
    renderDetail();
    updateDetailFavorite();
  } catch (error) {
    els.detail.innerHTML = `
      <div class="detail-top"><button class="btn ghost" type="button" data-back>← Back to search</button></div>
      <div class="empty">${escapeHtml(error.message)}</div>`;
    toast(error.message, "error");
  }
}

function closeDetail() {
  els.detail.hidden = true;
  els.detail.innerHTML = "";
  els.podcastSearchBlock.hidden = false;
  state.detail = null;
}

/* -------------------------------------------------------------------- status */
function setNowArt(cover, fallback, title) {
  els.nowLetter.textContent = title ? initials(title) : "◉";

  const candidates = [];
  for (const candidate of [cover, fallback]) {
    if (candidate && !candidates.includes(candidate)) candidates.push(candidate);
  }
  const key = candidates.join("\n");
  if (key === state.nowArtKey) return;
  state.nowArtKey = key;
  const token = ++state.nowArtToken;

  const clear = () => {
    els.nowArt.classList.remove("has-art");
    els.nowImg.hidden = true;
    els.nowImg.onload = null;
    els.nowImg.onerror = null;
    els.nowImg.removeAttribute("src");
  };

  clear();
  if (!candidates.length) return;

  const tryCandidate = (index) => {
    if (token !== state.nowArtToken) return;
    if (index >= candidates.length) {
      clear();
      return;
    }
    const img = els.nowImg;
    img.onload = () => {
      if (token !== state.nowArtToken) return;
      els.nowArt.classList.add("has-art");
      img.hidden = false;
    };
    img.onerror = () => {
      if (token !== state.nowArtToken) return;
      img.hidden = true;
      tryCandidate(index + 1);
    };
    img.src = candidates[index];
    if (img.complete && img.naturalWidth > 0) img.onload();
  };
  tryCandidate(0);
}

function renderOffline() {
  document.body.classList.remove("is-playing");
  els.conn.classList.add("is-off");
  els.connLabel.textContent = "Player offline";
}

function renderStatus(status) {
  state.status = status;
  const connected = Boolean(status.connected);
  const playing = status.state === "playing";
  const paused = status.state === "paused";
  const isPodcast = status.kind === "podcast";

  els.conn.classList.toggle("is-off", !connected);
  els.connLabel.textContent = !connected
    ? "Player offline"
    : playing
      ? "Playing"
      : paused
        ? "Paused"
        : "Ready";

  document.body.classList.toggle("is-playing", playing);

  const title =
    status.title || (status.state === "idle" ? "Nothing playing" : "Loading…");
  const subtitle = status.subtitle || (status.kind ? "" : "Pick a station or podcast");
  const nowPlaying = status.now_playing || status.icy_title;
  els.nowTitle.textContent = title;
  els.nowSub.textContent = subtitle;
  els.nowIcy.hidden = !nowPlaying || nowPlaying === title;
  els.nowIcy.textContent = nowPlaying || "";
  setNowArt(status.cover_art, status.image, status.title || "");

  els.ppIcon.textContent = playing ? ICON_PAUSE : ICON_PLAY;

  const duration = Number(status.duration || 0);
  const position = Number(status.time_pos || 0);
  els.seekWrap.hidden = !isPodcast || duration <= 0;
  if (!state.seekDragging && duration > 0) {
    els.seek.value = String(
      Math.max(0, Math.min(1000, Math.round((position / duration) * 1000)))
    );
    els.timePos.textContent = formatTime(position);
  }
  els.timeDur.textContent = formatTime(duration);

  els.speedWrap.hidden = !isPodcast;
  if (isPodcast && document.activeElement !== els.speed) {
    const raw = Number(status.speed || status.podcast_speed || 1);
    const value = raw.toFixed(1).replace(/\.0$/, "");
    if (Array.from(els.speed.options).some((option) => option.value === value)) {
      els.speed.value = value;
    }
  }

  const volume = status.volume || {};
  const volumeAvailable = Boolean(volume.available) && volume.volume !== null;
  els.volume.disabled = !volumeAvailable;
  if (
    volumeAvailable &&
    !state.volumeDragging &&
    performance.now() - state.volumeTouchedAt > 1500
  ) {
    els.volume.value = String(volume.volume);
    els.volLabel.textContent = String(volume.volume);
  }

  els.btnPrev.disabled = state.queueIndex <= 0;
  els.btnNext.disabled =
    state.queueIndex < 0 || state.queueIndex >= state.queue.length - 1;

  highlightPlayingStation();
}

async function poll() {
  if (document.hidden || state.polling) return;
  state.polling = true;
  try {
    const status = await api("/api/status");
    renderStatus(status);
  } catch {
    renderOffline();
  } finally {
    state.polling = false;
  }
}

/* --------------------------------------------------------------------- modal */
async function openSettings() {
  els.modal.hidden = false;
  try {
    state.settings = await api("/api/settings");
    els.powerSection.hidden = !state.settings.allow_power;
    els.aboutText.textContent = `Pi Radio + Podcasts v${state.settings.version}. Audio comes out of the Pi, not this tablet.`;
  } catch (error) {
    toast(error.message, "error");
  }
}

function closeSettings() {
  els.modal.hidden = true;
}

async function powerAction(action) {
  const label = action === "shutdown" ? "Shut down" : "Reboot";
  if (!window.confirm(`${label} the Raspberry Pi?`)) return;
  try {
    await api(`/api/system/power/${action}`, { method: "POST" });
    toast(`${label}ing… you can close this page.`);
  } catch (error) {
    toast(error.message, "error");
  }
}

/* -------------------------------------------------------------------- events */
function bindStationGrid(container, listGetter) {
  container.addEventListener("click", (event) => {
    const card = event.target.closest(".card[data-index]");
    if (!card || !container.contains(card)) return;
    const list = listGetter();
    const station = list[Number(card.dataset.index)];
    if (!station) return;
    if (event.target.closest("[data-star]")) {
      event.stopPropagation();
      toggleStationFavorite(station);
      return;
    }
    playStation(station, list);
  });

  container.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest(".card[data-index]");
    if (!card || event.target.closest("button")) return;
    event.preventDefault();
    const list = listGetter();
    const station = list[Number(card.dataset.index)];
    if (station) playStation(station, list);
  });
}

function bindPodcastGrid(container, listGetter) {
  container.addEventListener("click", (event) => {
    const card = event.target.closest(".card[data-feed]");
    if (!card || !container.contains(card)) return;
    const feedUrl = card.dataset.feed;
    if (event.target.closest("[data-star]")) {
      event.stopPropagation();
      const show =
        listGetter().find((podcast) => podcast.feed_url === feedUrl) || {
          feed_url: feedUrl,
        };
      togglePodcastFavorite(show);
      return;
    }
    openPodcast(feedUrl);
  });

  container.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest(".card[data-feed]");
    if (!card || event.target.closest("button")) return;
    event.preventDefault();
    openPodcast(card.dataset.feed);
  });
}

function bindEvents() {
  bindStationGrid(els.radioResults, () => state.radioResults);
  bindStationGrid(els.favoriteStations, () => state.favorites.stations);
  bindPodcastGrid(els.podcastResults, () => state.podcastResults);
  bindPodcastGrid(els.favoritePodcasts, () => state.favorites.podcasts);

  els.tabs.forEach((tab) => {
    tab.addEventListener("click", () => switchTab(tab.dataset.tab));
  });

  els.radioSearch.addEventListener("submit", (event) => {
    event.preventDefault();
    const query = els.radioQuery.value.trim();
    if (query) searchRadio(query);
    else loadPopular();
  });

  els.podcastSearch.addEventListener("submit", (event) => {
    event.preventDefault();
    const query = els.podcastQuery.value.trim();
    if (query) searchPodcasts(query);
    else toast("Type a podcast name first");
  });

  els.radioAdd.addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = els.radioAddUrl.value.trim();
    const name = els.radioAddName.value.trim() || url;
    if (!/^https?:\/\//i.test(url)) {
      toast("Enter a valid http(s) stream URL", "error");
      return;
    }
    try {
      const data = await api("/api/favorites/stations", {
        method: "POST",
        body: { name, url },
      });
      await loadFavorites();
      els.radioAdd.reset();
      await playStation(data.station, [data.station]);
      toast(`Playing ${name}`);
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.podcastAdd.addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = els.podcastAddUrl.value.trim();
    if (!/^https?:\/\//i.test(url)) {
      toast("Enter a valid http(s) RSS feed URL", "error");
      return;
    }
    try {
      const data = await api("/api/favorites/podcasts", {
        method: "POST",
        body: { feed_url: url },
      });
      await loadFavorites();
      els.podcastAdd.reset();
      if (data.feed) {
        state.detail = data.feed;
        els.detail.hidden = false;
        els.podcastSearchBlock.hidden = true;
        renderDetail();
        updateDetailFavorite();
      }
      toast("Podcast added");
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.detail.addEventListener("click", (event) => {
    if (event.target.closest("[data-back]")) {
      closeDetail();
      return;
    }
    if (event.target.closest("[data-detail-favorite]")) {
      if (state.detail) togglePodcastFavorite(state.detail);
      return;
    }
    const button = event.target.closest("[data-episode]");
    if (button && state.detail) {
      playEpisode(state.detail, Number(button.dataset.episode));
    }
  });

  els.btnPlayPause.addEventListener("click", async () => {
    const status = state.status;
    try {
      if (status && status.state === "playing") {
        await api("/api/pause", { method: "POST" });
      } else if (status && status.state === "paused") {
        await api("/api/resume", { method: "POST" });
      } else if (state.queue.length && state.queueIndex >= 0) {
        await playItem(state.queue[state.queueIndex]);
        return;
      } else {
        toast("Pick a station or episode first");
        return;
      }
      await poll();
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.btnStop.addEventListener("click", async () => {
    try {
      await api("/api/stop", { method: "POST" });
      state.queue = [];
      state.queueIndex = -1;
      await poll();
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.btnPrev.addEventListener("click", () => skip(-1));
  els.btnNext.addEventListener("click", () => skip(1));

  els.seek.addEventListener("input", () => {
    state.seekDragging = true;
    const duration = Number(state.status && state.status.duration ? state.status.duration : 0);
    els.timePos.textContent = formatTime(
      (Number(els.seek.value) / 1000) * duration
    );
  });

  els.seek.addEventListener("change", async () => {
    const duration = Number(state.status && state.status.duration ? state.status.duration : 0);
    const position = (Number(els.seek.value) / 1000) * duration;
    state.seekDragging = false;
    try {
      await api("/api/seek", { method: "POST", body: { position } });
      await poll();
    } catch (error) {
      toast(error.message, "error");
    }
  });

  let volumeTimer = null;
  els.volume.addEventListener("input", () => {
    state.volumeDragging = true;
    state.volumeTouchedAt = performance.now();
    els.volLabel.textContent = els.volume.value;
    clearTimeout(volumeTimer);
    volumeTimer = setTimeout(sendVolume, 180);
  });
  els.volume.addEventListener("change", () => {
    state.volumeDragging = false;
    sendVolume();
  });

  els.speed.addEventListener("change", async () => {
    try {
      await api("/api/speed", {
        method: "POST",
        body: { speed: Number(els.speed.value) },
      });
      toast(`Playback speed ${els.speed.value}×`);
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.settingsBtn.addEventListener("click", openSettings);
  els.modalClose.addEventListener("click", closeSettings);
  els.modal.addEventListener("click", (event) => {
    if (event.target === els.modal) closeSettings();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !els.modal.hidden) closeSettings();
  });

  els.restoreStarters.addEventListener("click", async () => {
    try {
      const data = await api("/api/favorites/restore-starters", {
        method: "POST",
      });
      await loadFavorites();
      toast(
        data.created
          ? `Restored ${plural(data.created, "starter station")}`
          : "All starter stations are already saved"
      );
    } catch (error) {
      toast(error.message, "error");
    }
  });

  els.rebootBtn.addEventListener("click", () => powerAction("reboot"));
  els.shutdownBtn.addEventListener("click", () => powerAction("shutdown"));

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) poll();
  });
}

async function sendVolume() {
  state.volumeTouchedAt = performance.now();
  try {
    await api("/api/system/volume", {
      method: "POST",
      body: { volume: Number(els.volume.value) },
    });
    state.volumeTouchedAt = performance.now();
  } catch (error) {
    toast(error.message, "error");
  }
}

function switchTab(name) {
  els.tabs.forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  });
  els.views.forEach((view) => {
    view.classList.toggle("is-active", view.id === `view-${name}`);
  });
  if (name === "favorites") {
    loadFavorites().catch((error) => toast(error.message, "error"));
  }
}

/* ---------------------------------------------------------------------- init */
async function init() {
  bindEvents();
  switchTab("radio");
  renderSkeletons(els.radioResults, 8);
  els.podcastResults.innerHTML = `<div class="empty">Search for a show above, or open one from Favorites.</div>`;
  try {
    await loadFavorites();
  } catch (error) {
    toast(error.message, "error");
  }
  await loadPopular();
  await poll();
  setInterval(poll, 1000);
}

init();
