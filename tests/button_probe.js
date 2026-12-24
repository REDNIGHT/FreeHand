// Run inside the page, so neither CDP round trips nor the Python polling interval enter the samples.
(selector, eventName, feedback, complete, timeout) => {
  const q = s => document.querySelector(s);
  const visible = s => {
    const el = q(s);
    if (!el?.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
  };
  const ready = s => {
    if (!visible(s) || q(s).disabled) return false;
    const el = q(s), r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  };
  const ui = {q, visible, ready};
  if (selector === null) return Boolean(complete(ui));
  if (feedback?.(ui) || complete(ui)) return false;
  const result = {first: null, done: null};
  window.buttonSample = new Promise(resolve => {
    let timer, frame;
    const finish = error => {
      clearTimeout(timer);
      cancelAnimationFrame(frame);
      window.removeEventListener(eventName, start, true);
      resolve({...result, error});
    };
    function start(event) {
      if (!event.isTrusted || !event.target.closest(selector)) return;
      window.removeEventListener(eventName, start, true);
      const t0 = event.timeStamp;
      function sample() {
        try {
          const first = feedback?.(ui), done = complete(ui);
          const elapsed = performance.now() - t0;
          if (result.first === null && (first || (!feedback && done))) result.first = elapsed;
          if (done) {
            result.done = elapsed;
            finish(null);
          } else frame = requestAnimationFrame(sample);
        } catch { finish('状态检查异常'); }
      }
      clearTimeout(timer);
      timer = setTimeout(() => finish('未达到完成状态'), timeout);
      frame = requestAnimationFrame(sample);
    }
    window.addEventListener(eventName, start, true);
    timer = setTimeout(() => finish('未收到目标点击'), timeout);
  });
  return true;
}
