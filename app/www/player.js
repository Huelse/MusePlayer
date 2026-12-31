import { authorize, authorizeDirectory, picker } from "./picker.js";
import { scope } from "./scope.js";

const $ = (id) => document.getElementById(id);
const requested = new URLSearchParams(location.search).get("path");
const resume = requested ? undefined : new URLSearchParams(location.hash.slice(1));
const isPopout = resume?.has("path") || resume?.get("popup") === "1";
const video = document.querySelector("video");
const times = document.querySelectorAll("time");
const aside = document.querySelector("aside");
const nav = document.querySelector("nav");
const videoSettings = $("videoSettings");
const quality = $("quality");
const qualityPicker = $("qualityPicker");
const qualityOptions = $("qualityOptions");
const choices = Array.from(qualityOptions.querySelectorAll("button"));
const seek = $("seek");
const analysis = scope(video, document.querySelector("#analysis canvas"), $("scale"));
const volume = $("volume");
const volumeTip = $("volumeTip");
let volumeTipTimer;
const preferences = {
  queue: innerWidth > 800,
  continuous: true,
  videoQuality: "auto",
  decoder: "hardware",
  audioQuality: "original",
  volume: Number(volume.value),
  muted: false,
};
for (const key of Object.keys(preferences)) {
  try {
    const saved = JSON.parse(localStorage.getItem("MusePlayer." + key));
    if (typeof saved === typeof preferences[key]) preferences[key] = saved;
  } catch {
    // Storage can be unavailable inside an embedded player.
  }
}
function remember(key, value) {
  preferences[key] = value;
  try {
    localStorage.setItem("MusePlayer." + key, JSON.stringify(value));
  } catch {
    // Keep the in-memory preference for this window.
  }
}
const qualityKey = () => (video.hidden ? "audioQuality" : "videoQuality");
const icons = {
  popout: "M8 6q0-2 2-2h10q2 0 2 2v7q0 2-2 2H10q-2 0-2-2ZM5 9H4q-2 0-2 2v7q0 2 2 2h10q2 0 2-2",
  settings: "M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zM13 10h4v4h-4zM7 16h4v4H7z",
  levels: "M3 10v4m4-8v12m5-15v18m5-14v10m4-7v4",
  folder: "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z M3 10h18",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v5m0-9v.5",
  list: "M4 5h16M4 12h16M4 19h10",
  prev: "M5 5v14M19 5 8 12l11 7Z",
  next: "M19 5v14M5 5l11 7-11 7Z",
  play: "M7 4l13 8-13 8Z",
  pause: "M6 5h4v14H6ZM14 5h4v14h-4Z",
  sound: "M3 9h4l5-4v14l-5-4H3ZM16 9q3 3 0 6M19 6q6 6 0 12",
  mute: "M3 9h4l5-4v14l-5-4H3ZM16 10l5 5m0-5-5 5",
  full: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  close: "M6 6l12 12M18 6 6 18",
};
function icon(el, key, title) {
  el.querySelector("svg")?.remove();
  el.insertAdjacentHTML(
    "afterbegin",
    `<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[key]}"/></svg>`,
  );
  if (title) el.title = title;
}
document
  .querySelectorAll("[data-icon]")
  .forEach((el) => icon(el, el.dataset.icon));

let folder = "",
  files = [],
  index = -1,
  metadata,
  offset = 0,
  pendingSeek = 0,
  duration = 0,
  revision = 0,
  scrubbing = false;
const filename = () => files[index];
const path = () => folder + "/" + filename();
// Keep the target time when another quality is chosen before metadata arrives.
const position = () => pendingSeek || offset + video.currentTime;
const endpoint = (route, args) => route + "?" + new URLSearchParams(args);
const handoffKey = "MusePlayer.handoff";
function takeHandoff(path) {
  try {
    const data = sessionStorage.getItem(handoffKey);
    sessionStorage.removeItem(handoffKey);
    const cached = JSON.parse(data);
    if (cached?.path === path && Array.isArray(cached.files)) return cached;
  } catch {
    // Storage may be unavailable in an embedded browser.
  }
}
const heldFrame = $("heldFrame");
let revealFrame;
let loading = false;
let directoryLoad;
let directoryErrorTimer;
function beginLoading() {
  cancelAnimationFrame(revealFrame);
  if (loading) return;
  loading = true;
  renderNotice("加载中…", true);
  // Keep the last available frame through buffering, seeks and source changes.
  if (!video.hidden && video.videoWidth && video.readyState >= video.HAVE_CURRENT_DATA) {
    heldFrame.width = video.videoWidth;
    heldFrame.height = video.videoHeight;
    try {
      heldFrame.getContext("2d").drawImage(video, 0, 0);
      // The next file resets rotation and mirroring independently.
      heldFrame.classList.toggle("sideways", video.classList.contains("sideways"));
      heldFrame.style.transform = video.style.transform;
      heldFrame.hidden = false;
    } catch {
      // Seeking must still work if the browser cannot copy the current frame.
      heldFrame.width = 0;
    }
  }
}
function notice(text = "") {
  cancelAnimationFrame(revealFrame);
  if (!heldFrame.hidden) {
    heldFrame.hidden = true;
    heldFrame.width = 0;
  }
  loading = false;
  renderNotice(text);
}
function renderNotice(text, isLoading = false) {
  clearTimeout(directoryErrorTimer);
  $("notice").classList.toggle("loading", isLoading);
  $("notice").textContent = text;
  $("notice").hidden = !text;
}
function readyToShow() {
  return !video.seeking && video.readyState >=
    (video.paused ? video.HAVE_CURRENT_DATA : video.HAVE_FUTURE_DATA);
}
function finishReadyLoad() {
  // The old video's pause/canplay events cannot complete a directory switch.
  if (directoryLoad || !loading || !readyToShow()) return;
  if (heldFrame.hidden) return notice();
  // Give the browser a paint with the new frame, including paused seeks.
  cancelAnimationFrame(revealFrame);
  revealFrame = requestAnimationFrame(() => {
    revealFrame = requestAnimationFrame(() => {
      if (readyToShow()) notice();
    });
  });
}
async function request(route, path) {
  const response = await fetch(endpoint(route, { path }));
  const result = await response.json();
  if (!response.ok)
    throw Object.assign(Error(result.error), { directory: result.directory });
  return result;
}
function queue(show) {
  remember("queue", show);
  renderQueue(show);
}
function renderQueue(show) {
  aside.hidden = !show;
  $("queue").setAttribute("aria-expanded", String(show));
  nav.querySelector(".active")?.scrollIntoView({ block: "nearest" });
}
async function browse(directory, name, resume, cached) {
  const token = ++revision;
  $("popout").disabled = true;
  directoryLoad ??= { wasPlaying: !video.paused };
  beginLoading();
  video.pause();
  try {
    let names;
    try {
      names = cached?.files ?? await request("list", directory);
    } catch (error) {
      if (token !== revision || error.directory !== directory) throw error;
      if (
        !(await authorizeDirectory(directory, (p) =>
          confirm("授权读取目录 " + p + "？"),
        ))
      )
        throw Error("未授权该目录");
      names = await request("list", directory);
    }
    if (token !== revision) return;
    folder = directory;
    files = cached
      ? names
      : names.sort(new Intl.Collator("zh-CN", { numeric: true }).compare);
    $("folder").textContent = folder + " · " + files.length + " 项";
    nav.replaceChildren(
      ...files.map((file, i) => {
        const row = document.createElement("button");
        const span = document.createElement("span");
        span.textContent = file;
        row.title = file;
        row.append(String(i + 1).padStart(2, "0"), span);
        row.onclick = () => select(i);
        return row;
      }),
    );

    const selected = name ? files.indexOf(name) : files.length ? 0 : -1;
    select(selected, resume, cached?.metadata);
  } catch (error) {
    if (token !== revision) return;
    const { wasPlaying } = directoryLoad;
    directoryLoad = undefined;
    notice(error.message);
    if (video.hasAttribute("src")) {
      directoryErrorTimer = setTimeout(() => notice(), 3000);
      if (wasPlaying) start();
    }
  } finally {
    if (token === revision) $("popout").disabled = isPopout;
  }
}
async function select(i, resume, cachedInfo) {
  directoryLoad = undefined;
  streamId = "";
  const token = ++revision;
  $("popout").disabled = isPopout || i >= 0;
  if (i >= 0) beginLoading();
  else notice();
  dialog.close();
  hideCompatibility();
  video.pause();
  applyVolume();
  videoSettings.hidden = true;
  videoSettings.open = false;
  resetVideo();
  video.removeAttribute("src");
  video.load();
  metadata = null;
  index = i;
  const name = filename() || "";
  $("filename").value = name;
  $("filename").title = name;
  document.title = name || "MusePlayer";
  $("toggleAnalysis").disabled = true;
  showAnalysis(false);
  scrubbing = false;
  duration = offset = pendingSeek = 0;
  setQuality("original");
  $("info").disabled = true;
  $("prev").disabled = i <= 0;
  $("next").disabled = i >= files.length - 1;
  quality.disabled = seek.disabled = true;
  nav.querySelector(".active")?.classList.remove("active");
  video.hidden = true;
  $("hero").hidden = false;
  $("choose").hidden = i >= 0;
  $("hint").hidden = i >= 0;
  $("hero").classList.remove("audio");
  $("artist").textContent = "M U S E P L A Y E R";
  document.querySelector("h1").textContent = filename() || "选择影音文件";
  update();
  if (i < 0) {
    if (folder)
      notice(
        files.length
          ? "目标文件不可读，请从列表中选择"
          : "此目录没有可播放的文件",
      );
    return;
  }
  nav.children[i].classList.add("active");
  nav.children[i].scrollIntoView({ block: "nearest" });

  let source;
  try {
    const info = cachedInfo ?? await request("info", path());
    if (token !== revision) return;
    metadata = info;
    $("info").disabled = false;
    duration = Number(info.format.duration) || 0;
    source = info.streams.find(
      (s) => s.codec_type === "video" && !s.disposition?.attached_pic,
    );
    video.hidden = !source;
    $("hero").hidden = !video.hidden;
    $("hero").classList.toggle("audio", video.hidden);
    const tags = info.format.tags || {};
    $("artist").textContent = tags.artist || tags.ARTIST || "A U D I O";
    document.querySelector("h1").textContent =
      tags.title || tags.TITLE || filename();
  } catch (error) {
    if (token !== revision) return;
    video.hidden = false;
    $("hero").hidden = true;
    renderNotice(error.message + "，尝试直接播放");
  }
  videoSettings.hidden = video.hidden;
  const shortEdge = Math.min(source?.width || Infinity, source?.height || 720);
  // Each tier caps the short edge. Keep the first tier covering the source,
  // including cropped widescreen films, and all lower tiers.
  sourceTier = ["360", "720", "1080", "1440", "2160"].find(
    (tier) => shortEdge <= Number(tier),
  ) || "2160";
  for (const option of choices) {
    const value = option.value;
    if (video.hidden) option.hidden = !["original", "audio"].includes(value);
    else if (value === "audio") option.hidden = !!metadata;
    else option.hidden = Number(value) > Number(sourceTier);
  }
  const preferred = resume?.get("quality") || preferences[qualityKey()];
  const available = (value) => choices.some((o) => !o.hidden && o.value === value);
  const fallback = video.hidden ? "original" : "auto";
  setQuality(available(preferred) ? preferred : fallback);
  const resumedTier = resume?.get("tier");
  if (quality.value === "auto" && Number(resumedTier) > 0 && available(resumedTier))
    activeQuality = resumedTier;
  $("toggleAnalysis").disabled = false;
  showAnalysis(video.hidden);
  quality.disabled = false;
  $("popout").disabled = isPopout;
  if (resume && !video.hidden) {
    for (const id of ["flip", "rotation", "speed", "decoder"]) {
      const value = resume.get(id);
      if (Array.from($(id).options).some((option) => option.value === value))
        $(id).value = value;
    }
    applyVideoSettings();
  }
  const time = Number(resume?.get("time"));
  const canResume = time > 0 && time <= 1e8 && (!duration || time < duration);
  load(canResume ? time : 0, true, !!resume);
}
// Keep the user's selection separate from the current stream across seeks.
let activeQuality = "original";
let sourceTier = "720";
let compatTimer;
function bufferedAhead() {
  const { buffered, currentTime } = video;
  for (let i = 0; i < buffered.length; i++) {
    if (buffered.start(i) <= currentTime && currentTime <= buffered.end(i))
      return buffered.end(i) - currentTime;
  }
  return 0;
}
function offerCompatibility() {
  if (compatTimer || activeQuality !== "original") return;
  $("compat").hidden = false;
  compatTimer = setTimeout(() => {
    $("compat").hidden = true;
  }, 8000);
}
function hideCompatibility() {
  clearTimeout(compatTimer);
  compatTimer = null;
  $("compat").hidden = true;
}
$("compat").onclick = () => {
  const tier = String(Math.min(Number(sourceTier), 1080));
  setQuality(tier);
  load(position(), !video.paused);
};
// A source change resets browser frame counters, including a transcoded seek.
let waits = 0;
let lastStall = -Infinity;
let playing = false;
video.addEventListener("waiting", () => {
  // A queued waiting event can arrive after playback has already recovered.
  if (!video.paused && !video.seeking && !video.ended && !video.error &&
      video.readyState < video.HAVE_FUTURE_DATA) {
    beginLoading();
  }
  if (playing && !video.seeking && !video.paused) {
    waits++;
    if (!video.hidden && activeQuality === "original" && bufferedAhead() < 1) {
      const now = performance.now();
      if (quality.value === "auto" && metadata) {
        if (now - lastStall <= 30000) {
          activeQuality = String(Math.min(720, Number(sourceTier)));
          load(position(), true);
        } else lastStall = now;
      } else if (waits >= 2) offerCompatibility();
    }
  }
  playing = false;
});
video.addEventListener("seeking", () => {
  lastStall = -Infinity;
  playing = false;
  if (video.seeking && !video.error) beginLoading();
});
video.addEventListener("seeked", finishReadyLoad);
video.addEventListener("loadeddata", finishReadyLoad);
video.addEventListener("canplay", finishReadyLoad);
video.addEventListener("pause", () => {
  playing = false;
  finishReadyLoad();
});
let streamId = "";
let acceleration = "";
let deviceName = "";
async function streamStatus(id) {
  try {
    const response = await fetch(endpoint("status", { stream: id }), {
      signal: AbortSignal.timeout(3000),
    });
    if (response.ok) return await response.json();
  } catch {
    // Diagnostics must never interrupt playback.
  }
  return {};
}
async function recoverStream() {
  const id = streamId;
  if (!id) return false;
  const token = revision;
  const { failed } = await streamStatus(id);
  if (token !== revision || id !== streamId) return true;
  if (!failed) return false;
  if (quality.value === "auto" && Number(activeQuality) > 720) activeQuality = "720";
  load(position() || offset, true, false, true);
  return true;
}
function load(t, play, fromPopup = false, cpu = false) {
  beginLoading();
  hideCompatibility();
  waits = 0;
  lastStall = -Infinity;
  playing = false;
  const original = activeQuality === "original";
  $("decoderHint").hidden = !original;
  streamId = original || video.hidden
    ? ""
    : crypto.getRandomValues(new Uint32Array(4)).join("-");
  deviceName = "";
  acceleration = original ? "原画直放 · 浏览器解码" : "等待转码";
  pendingSeek = original ? t : 0;
  offset = original ? 0 : t;
  video.preload = play ? "metadata" : "auto";
  video.src = endpoint("play", {
    path: path(),
    quality: activeQuality,
    ...(quality.value === "auto" && !original && { auto: 1 }),
    start: offset,
    ...(streamId && { stream: streamId, decoder: decoder.value }),
    ...(cpu && { cpu: 1 }),
  });
  video.onloadedmetadata = () => {
    const id = streamId;
    if (id) streamStatus(id).then(({ mode, device }) => {
      if (id !== streamId) return;
      acceleration = mode || "状态不可用";
      deviceName = device || "";
    });
    if (original && Number.isFinite(video.duration)) duration = video.duration;
    if (original && pendingSeek) video.currentTime = pendingSeek;
    pendingSeek = 0;
    update();
  };
  if (play) start(fromPopup);
}
async function start(fromPopup = false) {
  const token = revision;
  try {
    await video.play();
  } catch (error) {
    if (error.name !== "NotAllowedError" || token !== revision) return;
    if (fromPopup && !video.hidden && !video.muted) {
      // A temporary autoplay mute must not change the user's saved volume.
      video.muted = true;
      try {
        await video.play();
        if (token === revision && video.muted && !preferences.muted) {
          $("enableSound").textContent = "点击开启声音";
          icon($("enableSound"), "sound");
          $("enableSound").hidden = false;
          icon($("mute"), "mute", "取消静音");
        }
        return;
      } catch (retryError) {
        if (token !== revision) return;
        applyVolume();
        if (retryError.name !== "NotAllowedError") return;
      }
    }
    notice();
    $("enableSound").textContent = "点击播放";
    icon($("enableSound"), "play");
    $("enableSound").hidden = false;
  }
}
video.onerror = async () => {
  if (directoryLoad || !video.hasAttribute("src")) return;
  if (activeQuality === "original" && metadata) {
    if (quality.value === "auto") activeQuality = sourceTier;
    else setQuality(video.hidden ? "audio" : String(Math.min(720, Number(sourceTier))));
    load(position(), true);
  } else if (quality.value === "auto" && Number(activeQuality) > 720) {
    // A browser can reject a high-resolution H.264 stream even after GPU startup.
    activeQuality = "720";
    load(position() || offset, true);
  } else if (!(await recoverStream())) {
    acceleration = "播放失败";
    notice("无法播放，请检查权限、编码器或切换播放质量");
  }
};
video.onplaying = () => {
  playing = true;
  if (!video.muted || preferences.muted) $("enableSound").hidden = true;
  finishReadyLoad();
  if (!$("analysis").hidden) analysis.activate();
};
video.onplay = () => icon($("play"), "pause", "暂停");
video.onpause = () => icon($("play"), "play", "播放");
const continuous = $("continuous");
continuous.checked = preferences.continuous;
continuous.onchange = () => remember("continuous", continuous.checked);
video.onended = async () => {
  if (directoryLoad) return;
  if (streamId && (await recoverStream())) return;
  if (preferences.continuous && index + 1 < files.length) select(index + 1);
  else notice();
};
function clock(seconds) {
  const t = Math.floor(seconds) || 0;
  return [Math.floor(t / 3600), Math.floor(t / 60) % 60, t % 60]
    .slice(t >= 3600 ? 0 : 1)
    .map((v) => String(v).padStart(2, "0"))
    .join(":");
}
function fill(el) {
  el.style.setProperty("--value", (el.value / el.max) * 100 + "%");
}
function update() {
  seek.disabled = !duration;
  if (!scrubbing) seek.value = duration ? (position() / duration) * 1000 : 0;
  fill(seek);
  times[0].textContent = clock(
    scrubbing ? (duration * seek.value) / 1000 : position(),
  );
  times[1].textContent = clock(duration);
}
video.ontimeupdate = update;
seek.oninput = () => {
  scrubbing = true;
  update();
};
seek.onchange = () => seekTo((duration * seek.value) / 1000);
function seekTo(seconds) {
  if (!duration) return;
  scrubbing = false;
  // A transcoder cannot start at EOF. Keep the final frame reachable.
  const limit = activeQuality === "original" ? duration : duration - 0.1;
  const t = Math.max(0, Math.min(seconds, limit));
  if (!video.hasAttribute("src")) offset = t;
  else if (activeQuality === "original") {
    beginLoading();
    if (video.readyState === video.HAVE_NOTHING) pendingSeek = t;
    else video.currentTime = t;
  } else load(t, !video.paused);
  update();
}
function applyVideoSettings() {
  const angle = Number($("rotation").value);
  const flip = $("flip").value;

  // Flip along the screen axes after rotating the picture.
  const mirror = flip === "horizontal" ? "scaleX(-1)" :
    flip === "vertical" ? "scaleY(-1)" : "";
  video.classList.toggle("sideways", angle % 180 !== 0);
  video.style.transform = mirror || angle ? `${mirror} rotate(${angle}deg)` : "";
  // Source changes (including transcoded seeks) restore defaultPlaybackRate.
  video.defaultPlaybackRate = video.playbackRate = Number($("speed").value);
}
function resetVideo() {
  $("flip").value = "none";
  $("rotation").value = "0";
  $("speed").value = "1";
  applyVideoSettings();
}
const decoder = $("decoder");
decoder.value = preferences.decoder === "software" ? "software" : "hardware";
function changeDecoder() {
  remember("decoder", decoder.value);
  if (streamId) load(video.ended ? 0 : position(), !video.paused || !!video.error);
}
decoder.onchange = changeDecoder;
videoSettings.onchange = applyVideoSettings;
$("resetVideo").onclick = () => {
  resetVideo();
  if (decoder.value !== "hardware") {
    decoder.value = "hardware";
    changeDecoder();
  }
};
for (const event of ["pointerdown", "focusin"]) {
  document.addEventListener(event, (e) => {
    if (!videoSettings.contains(e.target)) videoSettings.open = false;
    if (!qualityPicker.contains(e.target)) showQualityOptions(false);
  });
}
function showQualityOptions(open) {
  qualityOptions.hidden = !open;
  quality.setAttribute("aria-expanded", String(open));
}
function setQuality(value) {
  showQualityOptions(false);
  quality.value = value;
  activeQuality = value === "auto" ? "original" : value;
  for (const option of choices) {
    const selected = option.value === value;
    option.setAttribute("aria-pressed", String(selected));
    if (selected) quality.textContent = option.textContent;
  }
}
quality.onclick = () => showQualityOptions(qualityOptions.hidden);
for (const option of choices) {
  option.onclick = (event) => {
    if (event.detail === 0) quality.focus();
    else option.blur();
    showQualityOptions(false);
    remember(qualityKey(), option.value);
    if (option.value === quality.value) return;
    setQuality(option.value);
    load(position(), !video.paused || !!video.error);
  };
}
qualityPicker.onkeydown = (event) => {
  if (event.key === "Escape" && !qualityOptions.hidden) {
    event.preventDefault();
    showQualityOptions(false);
    quality.focus();
  } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    event.preventDefault();
    const visible = choices.filter((option) => !option.hidden);
    const step = event.key === "ArrowUp" ? -1 : 1;
    const current = visible.indexOf(event.target);
    showQualityOptions(true);
    const next = current < 0
      ? visible.find((option) => option.value === quality.value)
      : visible[(current + step + visible.length) % visible.length];
    next.focus();
  }
};
$("prev").onclick = () => select(index - 1);
$("next").onclick = () => select(index + 1);
$("play").onclick = () => {
  if (index < 0) return $("open").click();
  if (quality.disabled) return;
  if (!video.hasAttribute("src")) return load(offset, true);
  if (video.ended && offset) return load(0, true);
  if (video.paused) start();
  else video.pause();
};
video.onclick = $("play").onclick;
function applyVolume() {
  $("enableSound").hidden = true;
  video.volume = volume.valueAsNumber / 100;
  video.muted = preferences.muted;
  fill(volume);
  volumeTip.textContent = volume.value + "%";
  volume.setAttribute("aria-valuetext", volumeTip.textContent);
  icon(
    $("mute"),
    video.muted || !video.volume ? "mute" : "sound",
    video.muted ? "取消静音" : "静音",
  );
}
volume.value = preferences.volume;
applyVolume();
volume.oninput = () => {
  remember("volume", volume.valueAsNumber);
  if (preferences.muted) remember("muted", false);
  applyVolume();
  volumeTip.classList.add("visible");
  clearTimeout(volumeTipTimer);
  volumeTipTimer = setTimeout(() => volumeTip.classList.remove("visible"), 1000);
};
$("mute").onclick = () => {
  remember("muted", !video.muted);
  applyVolume();
};
$("enableSound").onclick = () => {
  applyVolume();
  if (video.paused) start();
};
$("popout").onclick = () => {
  const url = new URL(document.baseURI);
  const time = video.ended ? 0 : position();
  if (filename()) {
    // Keep the file path and playback state out of the page request.
    url.hash = new URLSearchParams({
      path: path(),
      time,
      quality: quality.value,
      ...(quality.value === "auto" && activeQuality !== "original" && { tier: activeQuality }),
      decoder: decoder.value,
      flip: $("flip").value,
      rotation: $("rotation").value,
      speed: $("speed").value,
    });
  } else url.hash = "popup=1";
  const popup = window.open(
    url,
    "_blank",
    "popup=yes,width=1100,height=720,resizable=yes",
  );
  if (!popup) return notice("请允许浏览器弹出播放窗口");
  popup.opener = null;
  if (!filename()) return;
  try {
    popup.sessionStorage.setItem(
      handoffKey,
      JSON.stringify({ path: path(), files, metadata }),
    );
  } catch {
    // The popup can still load the file from its URL.
  }
  video.pause();
  applyVolume();
  hideCompatibility();
  video.removeAttribute("src");
  video.load();
  pendingSeek = 0;
  offset = time;
  update();
  notice("已在独立窗口播放，点击播放可在此继续");
};
$("full").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await $("deck").requestFullscreen();
  } catch {
    notice("当前窗口不允许全屏");
  }
};
$("queue").onclick = () => queue(aside.hidden);
$("close").onclick = () => queue(false);
function showAnalysis(visible) {
  $("analysis").hidden = !visible;
  const toggle = $("toggleAnalysis");
  toggle.setAttribute("aria-expanded", String(visible));
  toggle.title = visible ? "收起波形与频谱" : "显示波形与频谱";
}
$("toggleAnalysis").onclick = () => {
  showAnalysis($("analysis").hidden);
  if (!$("analysis").hidden) analysis.resume();
};
for (const id of ["fft", "wave"])
  $(id).onclick = () => {
    $("wave").classList.toggle("active", id === "wave");
    $("fft").classList.toggle("active", id === "fft");
    analysis.mode(id === "fft");
  };
$("open").onclick = $("choose").onclick = async () => {
  try {
    const dir = await authorize();
    if (dir) browse(dir);
  } catch (error) {
    notice(error.message);
  }
};
const dialog = document.querySelector("dialog");
let diagnosticsTimer;
function refreshDiagnostics() {
  $("acceleration").textContent = acceleration;
  $("deviceLabel").hidden = $("deviceName").hidden = !deviceName;
  $("deviceName").textContent = deviceName;
  $("playMode").textContent =
    (quality.value === "auto" ? "自动 · " : "") +
    (activeQuality === "original" ? "原画直放" :
      quality.value === "auto" ? "转码" : quality.textContent + " 转码");
  const stats = video.getVideoPlaybackQuality?.();
  const total = stats?.totalVideoFrames;
  const dropped = stats?.droppedVideoFrames;
  $("frames").textContent = total
    ? `${dropped} / ${total} (${((100 * dropped) / total).toFixed(2)}%)`
    : "—";
  const { videoWidth, videoHeight } = video;
  $("resolution").textContent = videoWidth
    ? `${videoWidth} × ${videoHeight}`
    : "—";
  $("buffer").textContent = bufferedAhead().toFixed(1) + " 秒";
  const rate = Number(metadata?.format.bit_rate);
  $("sourceRate").textContent =
    rate > 0
      ? (rate / 1e6).toFixed(2) + " Mbps · " + (rate / 8e6).toFixed(2) + " MB/s"
      : "—";
  $("waits").textContent = waits + " 次";
}
dialog.onclose = () => clearInterval(diagnosticsTimer);
$("info").onclick = () => {
  $("diagnostics").hidden = video.hidden;
  if (!video.hidden) {
    refreshDiagnostics();
    diagnosticsTimer = setInterval(refreshDiagnostics, 1000);
  }
  const article = $("details");
  article.replaceChildren();
  function section(title, data) {
    const h = document.createElement("h3");
    h.textContent = title;
    const dl = document.createElement("dl");
    for (const [key, value] of Object.entries(data)) {
      const term = document.createElement("dt"),
        detail = document.createElement("dd");
      term.textContent = key;
      detail.textContent =
        typeof value === "object" ? JSON.stringify(value) : value;
      dl.append(term, detail);
    }
    article.append(h, dl);
  }
  section(filename(), metadata.format);
  metadata.streams.forEach((s) =>
    section("#" + s.index + " · " + s.codec_type + " · " + s.codec_name, s),
  );
  dialog.showModal();
  document.querySelector("article").scrollTop = 0;
};
$("done").onclick = () => dialog.close();
window.addEventListener("pointerdown", () => {
  if (!$("analysis").hidden) analysis.resume();
});
async function closePlayer() {
  video.pause();
  try {
    const sdk = await picker;
    if (sdk && !sdk.isStandaloneWeb) return await sdk.close();
    window.close();
  } catch {
    // The host may not allow closing this window.
  }
  notice("请使用窗口关闭按钮退出播放器");
}
window.addEventListener("keydown", (event) => {
  if (
    event.defaultPrevented ||
    event.isComposing ||
    event.ctrlKey ||
    event.altKey ||
    event.metaKey ||
    event.shiftKey ||
    document.querySelector("dialog[open]") ||
    event.target.isContentEditable
  )
    return;
  const key = event.key;
  if (
    key === " " &&
    [continuous, $("enableSound"), $("popout")].includes(event.target)
  )
    return;
  if (videoSettings.open && key === "Escape") {
    videoSettings.open = false;
    videoSettings.querySelector("summary").focus();
    return;
  }
  if (videoSettings.contains(event.target) && key !== "Escape") return;
  if (key === "Escape") {
    if (!document.fullscreenElement && !event.repeat) closePlayer();
    return;
  }
  if (qualityPicker.contains(event.target) && key === " ") return;
  if (key === " " && index >= 0) {
    event.preventDefault();
    if (event.repeat) return;
    if (!$("analysis").hidden) analysis.resume();
    $("play").click();
  } else if (key === "ArrowUp" || key === "ArrowDown") {
    event.preventDefault();
    volume.valueAsNumber += key === "ArrowUp" ? 5 : -5;
    volume.oninput();
  } else if (key === "ArrowLeft" || key === "ArrowRight") {
    event.preventDefault();
    seekTo(position() + (key === "ArrowRight" ? 5 : -5));
  }
});
// fnOS already shows the app icon in its window title bar.
picker.then((sdk) => {
  const standalone = sdk?.isStandaloneWeb ?? window.self === window.top;
  $("appIcon").hidden = !standalone;
});
renderQueue(preferences.queue);
select(-1);
const initial = requested || resume?.get("path");
if (initial)
  browse(
    initial.slice(0, initial.lastIndexOf("/")),
    initial.split("/").pop(),
    resume,
    resume && takeHandoff(initial),
  );
