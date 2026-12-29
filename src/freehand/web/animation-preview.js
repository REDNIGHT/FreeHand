"use strict";

function animationTime(ms) {
  const pad = value => String(value).padStart(2, "0");
  return `${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}.${String(ms % 1000).padStart(3, "0")}`;
}

// Leave the original image in charge of hit testing, geometry, and downloads. Only the preview's pixels change.
function animationPreview(box, img) {
  const abort = new AbortController();
  const canvas = el("canvas", "animation-frame");
  const bar = el("div", "picture-controls animation-controls");
  const toggle = el("button", "picture-control animation-toggle");
  const seek = el("input", "animation-seek");
  const clock = el("span", "animation-clock");
  const { tr } = freehandI18n;
  let decoder, count, duration, frame, until, position = 0, origin, tick, request = 0, playing = false;
  const paint = () => {
    canvas.style.width = img.style.width;
    canvas.style.height = img.style.height;
    canvas.style.transform = img.style.transform;
  };
  const close = () => {
    if (abort.signal.aborted) return;
    playing = false;
    abort.abort();
    request++;
    cancelAnimationFrame(tick);
    decoder?.close();
    bar.remove();
    canvas.remove();
    img.classList.remove("animation-source");
  };
  const frameLabel = () => tr("Frame $1/$2", frame + 1, count);
  const showClock = () => {
    clock.textContent = `${animationTime(position)} / ${animationTime(duration)}`;
    if (!playing) clock.append(el("span", "animation-count", frameLabel()));
  };
  const update = ms => {
    position = ms;
    seek.value = ms;
    showClock();
  };
  const pause = () => {
    if (!playing) return;
    request++;
    playing = false;
    cancelAnimationFrame(tick);
    showClock();
    toggle.textContent = "▶";
    toggle.title = tr("Play");
    toggle.setAttribute("aria-label", toggle.title);
  };
  // Frame delays can differ. Seek by timestamp without keeping decoded frames or decoding the whole file up front.
  async function draw(ms, index) {
    const id = ++request;
    let low = 0, high = count - 1;
    try {
      while (low <= high) {
        const i = index ?? Math.floor((low + high) / 2);
        const { image } = await decoder.decode({ frameIndex: i });
        try {
          if (id !== request) return;
          const start = image.timestamp / 1000, end = start + image.duration / 1000;
          if (ms < start) high = i - 1;
          else if (ms >= end && i < count - 1) low = i + 1;
          else {
            const ctx = canvas.getContext("2d");
            ctx.clearRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(image, 0, 0);
            frame = i;
            until = end;
            update(ms);
            return;
          }
        } finally { image.close(); }
        index = null;
      }
    } catch { if (id === request) close(); }
  }
  const advance = async () => {
    const ms = Math.floor(performance.now() - origin);
    if (ms >= duration) {
      origin = performance.now();
      await draw(0, 0);
    } else if (ms >= until) await draw(ms, frame + 1);
    else update(ms);
    if (playing) {
      cancelAnimationFrame(tick);
      tick = requestAnimationFrame(advance);
    }
  };
  const play = () => {
    playing = true;
    showClock();
    toggle.textContent = "Ⅱ";
    toggle.title = tr("Pause");
    toggle.setAttribute("aria-label", toggle.title);
    origin = performance.now() - position;
    tick = requestAnimationFrame(advance);
  };
  async function open() {
    const response = await fetch(img.src, { signal: abort.signal });
    const type = response.headers.get("Content-Type")?.split(";")[0];
    if (!response.ok || !["image/gif", "image/webp", "image/png"].includes(type)) return;
    const data = await response.arrayBuffer();
    if (abort.signal.aborted) return;
    decoder = new ImageDecoder({ type, data, transfer: [data] });
    await decoder.tracks.ready;
    count = decoder.tracks.selectedTrack.frameCount;
    if (count < 2) { close(); return; }
    const { image } = await decoder.decode({ frameIndex: count - 1 });
    duration = Math.round((image.timestamp + image.duration) / 1000);
    image.close();
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    seek.type = "range";
    seek.max = duration;
    seek.setAttribute("aria-label", tr("Playback position"));
    seek.onpointerdown = pause;
    seek.oninput = () => {
      pause();
      decoder.reset(); // Abandon pending seeks while the thumb is moving.
      void draw(seek.valueAsNumber);
    };
    toggle.type = "button";
    toggle.onclick = () => playing ? pause() : play();
    bar.append(toggle, seek, clock);
    await draw(0, 0);
    if (abort.signal.aborted) return;
    paint();
    img.before(canvas);
    img.classList.add("animation-source");
    box.append(bar);
    play();
  }
  open().catch(close);
  const pausedFrame = () => {
    if (playing || !bar.isConnected) return null;
    // A pending seek can put the slider ahead of the frame actually on screen.
    // Keep the quote format understood by the composer and stored drafts.
    const zh = document.documentElement.lang === "zh-CN";
    const label = zh ? `第${frame + 1}/${count}帧` : `Frame ${frame + 1}/${count}`;
    return `${animationTime(position)} · ${label}${zh ? "（从1开始）" : " (1-based)"}`;
  };
  return { close, paint, pausedFrame };
}
