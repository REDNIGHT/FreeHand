// Only the parent CLI polls. The page renders its last observation, including on reconnect.
const dispatchPanel = (() => {
  const labels = {
    running: "Running", waiting_input: "Waiting for answer", queued: "Queued", idle: "Idle",
    stopping: "Stopping", interrupted: "Interrupted", failed: "Failed", unavailable: "Unavailable",
  };
  const panel = document.getElementById("dispatch-panel");
  const clock = (s) => [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60]
    .map((v) => String(v).padStart(2, "0")).join(":");

  function tick() {
    if (panel.hidden) return;
    for (const time of panel.querySelectorAll("time")) {
      const delta = time.dataset.since ? (performance.now() - Number(time.dataset.since)) / 1000 : 0;
      const elapsed = Math.floor(Number(time.dataset.elapsed) + delta);
      const text = clock(elapsed) + (time.dataset.budget ? ` / ${clock(Number(time.dataset.budget))}` : "");
      if (time.textContent !== text) time.textContent = text;
    }
  }

  function memberRow(member) {
    const button = el("button", "dispatch-member");
    button.type = "button";
    button.dataset.state = member.state;
    button.disabled = member.state === "unavailable";
    const known = !member.title && sessionGroups(view.overview)
      .flatMap((p) => p.sessions || []).find((s) => s.id === member.id);
    const name = member.title || titlePreview(known) || member.id;
    button.append(el("span", "dispatch-name", name), el("span", "dispatch-status", labels[member.state]));
    button.onclick = () => guard(openSession)(member.id);
    return button;
  }

  function sync(runs = []) {
    if (!runs.length && panel.hidden) return;
    const previous = new Map([...panel.children].map((box) => [box.dataset.id, box]));
    for (const run of runs) {
      let box = previous.get(run.id);
      previous.delete(run.id);
      if (!box) {
        box = el("details");
        box.dataset.id = run.id;
        box.open = true;
        const summary = el("summary"), time = el("time");
        if (run.budget) time.dataset.budget = run.budget;
        summary.append(icon("treeFlow"), el("strong"), el("span", "dispatch-count"),
                       time, icon("down"));
        box.append(summary, el("div", "dispatch-members"));
        panel.append(box);
      }
      box.querySelector("strong").textContent = run.paused ? "Paused" : "Dispatching";
      const time = box.querySelector("time");
      time.dataset.elapsed = run.elapsed;
      time.dataset.since = run.paused ? "" : performance.now();
      const count = box.querySelector(".dispatch-count");
      count.textContent = plural(run.members.length, "conversation");
      box.lastElementChild.replaceChildren(...run.members.map(memberRow));
    }
    for (const box of previous.values()) box.remove();
    panel.hidden = !runs.length;
    tick();
  }
  return { sync, tick };
})();
