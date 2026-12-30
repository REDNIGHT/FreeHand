// The drawer edits this conversation's settings, never the defaults for new conversations.
"use strict";
(() => {
  const { tr } = window.freehandI18n;
  const tokens = n => `${n.toLocaleString("en-US")} tokens`;
  const row = (name, value) => {
    const line = el("div", "info-row");
    line.append(name instanceof Node ? name : el("span", "", name),
      value instanceof Node ? value : el("span", "", value || "—"));
    return line;
  };

  const draftSettings = model => api(withCwd(`/api/compaction?model=${encodeURIComponent(model || "")}`));

  // Each request replaces the whole compaction object. Apply rapid edits to the preceding save's result.
  const writes = new Map();
  async function saveSetting(st, key, edit) {
    const sid = st.id;
    const previous = writes.get(sid) || Promise.resolve(st);
    const request = previous.catch(() => st).then(async state => {
      const value = await edit(state);
      const result = await api(`/api/sessions/${sid}/config`, { key, value });
      if (view.session === sid) setState(result.state);
      return result.state;
    });
    writes.set(sid, request);
    try { await request; }
    finally {
      if (writes.get(sid) === request) {
        writes.delete(sid);
        if (view.session === sid) $("drawer-body").querySelector(".session-info")?.update();
      }
    }
  }

  const percentToTokens = (size, percent) => Math.round(size * percent / 100);

  // A model-specific null threshold means automatic, not inheritance.
  function thresholdFor(settings, key) {
    const override = settings.model_overrides?.[key];
    return override && "threshold_tokens" in override ? override : settings;
  }

  // Pending edits take precedence.
  function compactionFor(st) {
    const pending = st.pending?.session_compaction || st.pending?.compaction;
    let saved = pending || st.compaction || {};
    if (pending?.threshold_percent) {
      const { threshold_percent, ...value } = pending;
      value.threshold_tokens = st.context_window ? Math.max(1, percentToTokens(st.context_window, threshold_percent))
        : null;
      saved = value;
    }
    const key = `${st.provider}/${st.model}`;
    const override = saved.model_overrides?.[key];
    const current = thresholdFor(saved, key);
    const reserve = override?.reserve_tokens ?? saved.reserve_tokens ?? st.compaction_status.reserve_tokens;
    const automatic = st.context_window ? Math.max(1, st.context_window - reserve) : null;
    return { key, pending, saved, override, perModel: current === override, current, automatic };
  }

  // A drawer edit updates the existing scope. The slider instead sets a conversation-wide threshold.
  function changeBudget(state, name, next) {
    const { key, saved, override } = compactionFor(state);
    if (override && name in override) {
      const local = { ...override, [name]: next };
      return { ...saved, model_overrides: { ...saved.model_overrides, [key]: local } };
    }
    return { ...saved, [name]: next };
  }

  async function toggleCompaction(state, enabled) {
    const { key, saved, current } = compactionFor(state);
    if (!enabled || current.threshold_tokens != null) return { ...saved, enabled };

    // Only seed the threshold on enable. Clearing it while enabled still selects automatic headroom.
    const { values } = await api("/api/workbench/advanced");
    const defaults = thresholdFor(values.compaction, key);
    const size = state.context_window;
    const initial = defaults.threshold_percent && size
      ? Math.max(1, percentToTokens(size, defaults.threshold_percent)) : defaults.threshold_tokens;
    const value = initial == null ? saved : changeBudget(state, "threshold_tokens", initial);
    return { ...value, enabled };
  }

  function changeThreshold(state, threshold) {
    const { key, saved, override, perModel } = compactionFor(state);
    const value = { ...saved, ...threshold };
    if ("threshold_percent" in threshold) delete value.threshold_tokens;
    else delete value.threshold_percent;
    if (perModel) {
      const local = { ...override };
      delete local.threshold_tokens;
      value.model_overrides = { ...saved.model_overrides, [key]: local };
    }
    return value;
  }

  function numberField(label, save) {
    const input = el("input");
    input.type = "number";
    input.min = 1;
    input.setAttribute("aria-label", label);
    input.onkeydown = event => {
      if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        if (input.reportValidity()) input.blur();
      }
    };
    input.onchange = guard(async () => {
      if (input.reportValidity()) await save(input.value === "" ? null : input.valueAsNumber);
    });
    return input;
  }

  window.freehandSessionInfo = (body, sid) => {
    if (!sid) return;
    body.classList.add("session-info");
    const name = el("h3", "raw"), basic = el("div", "info-box"), usage = el("div", "info-box");
    const usedText = el("span"), caption = el("span"), limit = el("span"), meter = el("progress");
    const share = el("span"), meterRow = row(meter, share);
    meter.setAttribute("aria-label", tr("Context used"));
    const windowField = numberField(tr("Context window"), value => {
      if (view.session === sid) return saveSetting(view.state, "session_window", () => value);
    });
    windowField.max = 100000000;
    windowField.title = tr("Override context_window");
    const windowBox = el("span", "window-field");
    windowBox.append(windowField, " tokens");
    usage.append(row(tr("Last context usage"), usedText), row(tr("Context window"), windowBox),
      meterRow, row(caption, limit));
    function change(name, next) {
      if (view.session !== sid) return;
      return saveSetting(view.state, "session_compaction", state => changeBudget(state, name, next));
    }
    const label = tr("Automatic compaction");
    const auto = toggle(false, guard(on => {
      if (view.session === sid) return saveSetting(view.state, "session_compaction", st => toggleCompaction(st, on));
    }), label);
    const title = el("span"), fields = el("div", "threshold-fields");
    const setThreshold = n => change("threshold_tokens", n);
    const threshold = numberField(tr("Trigger threshold (tokens)"), setThreshold);
    const percent = numberField(tr("Threshold (% of context window)"), () => {
      if (threshold.reportValidity()) return setThreshold(threshold.value === "" ? null : threshold.valueAsNumber);
    });
    percent.step = "any";
    percent.min = 0;
    const suffix = el("span", "", "%");
    fields.append(threshold, percent, suffix);
    function syncPercent() {
      const size = view.state.context_window;
      percent.value = size && threshold.value ? Number((threshold.valueAsNumber * 100 / size).toFixed(2)) : "";
    }
    threshold.oninput = syncPercent;
    percent.oninput = () => {
      threshold.value = percent.value ? percentToTokens(view.state.context_window, percent.valueAsNumber) : "";
    };
    const note = el("p"), waitingNote = el("p", "", tr("Changes apply after this turn."));
    const budgets = [["reserve_tokens", tr("Headroom")], ["keep_recent_tokens", tr("Keep recent verbatim")]]
      .map(([name, label]) => {
        const input = numberField(label, n => change(name, n)), unit = el("span", "window-field");
        Object.assign(input, { name, min: 0, required: true });
        unit.append(input, " tokens");
        return { input, field: row(label, unit) };
      });
    const settings = el("div", "info-box");
    settings.append(row(label, auto), row(title, fields), note, ...budgets.map(b => b.field), waitingNote);
    body.replaceChildren(name, basic, el("h3", "", tr("Context")), usage,
      el("h3", "", tr("Compaction")), settings);
    body.update = () => {
      const st = view.state;
      if (st?.id !== sid) return;
      name.textContent = titlePreview(st) || tr("Untitled conversation");
      const effort = st.reasoning_effort && effortName(st.reasoning_effort, st.efforts);
      basic.replaceChildren(row(tr("Model"), st.model), row(tr("Reasoning"), effort),
        row(tr("Project"), st.project && el("span", "raw", projectName(st.project))),
        row(tr("Working directory"), st.cwd),
        row(tr("Conversation ID"), sid));
      const opts = st.compaction_status, size = st.context_window, used = st.context_tokens;
      usedText.textContent = tokens(used);
      meterRow.hidden = !size;
      if (size) {
        meter.max = size;
        meter.value = used;
        share.textContent = `${(used / size * 100).toFixed(1)}%`;
      }
      caption.textContent = opts.enabled ? tr("Effective threshold") : tr("Fallback threshold");
      limit.textContent = opts.limit ? tokens(opts.limit) : tr("On overflow");
      if (writes.has(sid)) return;
      const waiting = "session_window" in st.pending;
      if (document.activeElement !== windowField) {
        windowField.value = (waiting ? st.pending.session_window : size) ?? "";
        windowField.placeholder = waiting ? tr("Auto") : tr("Unknown");
      }
      const { pending, saved, override, perModel, current, automatic } = compactionFor(st);
      auto.setAttribute("aria-checked", String(Boolean(saved.enabled)));
      title.textContent = perModel ? tr("Model threshold (tokens)") : tr("Trigger threshold (tokens)");
      threshold.setAttribute("aria-label", title.textContent);
      threshold.placeholder = size ? "" : tr("On overflow");
      percent.hidden = suffix.hidden = !size;
      if (!fields.contains(document.activeElement)) {
        threshold.value = current.threshold_tokens ?? automatic ?? "";
        syncPercent();
      }
      for (const { input } of budgets) {
        if (document.activeElement === input) continue;
        input.value = override?.[input.name] ?? saved[input.name] ?? opts[input.name];
      }
      note.textContent = !saved.enabled ? tr(
        "Off: the fixed threshold is ignored. Compaction may still run near the limit.")
        : !size ? tr("Context window unknown")
        : current.threshold_tokens == null ? `${tr("Context window")} − ${tr("Headroom")} = ${tokens(automatic)}`
        : tr("Saved as tokens. Leave blank for the window minus headroom.");
      waitingNote.hidden = !pending && !waiting;
    };
    body.update();
  };

  // A draft's model is applied after creation, so its initial token budget may differ from the default model's.
  freehandSessionInfo.applyDraftBudget = async (sid, model) => {
    const { compaction } = await draftSettings(model);
    if (view.session === sid && compaction.threshold_tokens !== view.state.compaction.threshold_tokens) {
      await saveSetting(view.state, "session_compaction", () => compaction);
    }
  };

  freehandSessionInfo.setThreshold = (st, threshold) =>
    saveSetting(st, "session_compaction", state => changeThreshold(state, threshold));

  freehandSessionInfo.slider = () => {
    const box = el("div", "compact-slider"), slider = el("input"), percent = el("b"), detail = el("div", "sub");
    const label = tr("Compaction threshold");
    detail.textContent = "—";
    Object.assign(slider, { type: "range", min: 1, max: 100, step: 1, disabled: true });
    slider.setAttribute("aria-label", label);
    box.append(row(label, percent), slider, detail);
    const fixed = numberField(tr("Trigger threshold (tokens)"), n => save({ threshold_tokens: n }));
    fixed.placeholder = tr("On overflow");
    fixed.hidden = true;
    slider.after(fixed);
    async function save(value) {
      if (!view.session) { chooseNext("compactThreshold", value); return; }
      try { await freehandSessionInfo.setThreshold(view.state, value); }
      finally { last = null; if (box.isConnected) box.update(); }
    }
    slider.onchange = guard(() => save({ threshold_percent: slider.valueAsNumber }));
    let draft, last;
    box.update = guard(async () => {
      let st = view.state;
      if (!view.session) {
        const model = modelNow(), scope = JSON.stringify([pickerConnection(), model]);
        if (draft?.scope !== scope) {
          last = null;
          fixed.disabled = slider.disabled = true;
          draft = { scope, data: draftSettings(model) };
        }
        st = await draft.data;
        if (!box.isConnected || draft.scope !== scope) return;
      }
      if (!st) return;
      const { key, saved, current, automatic } = compactionFor(st);
      const size = st.context_window;
      const picked = !view.session && view.next?.compactThreshold;
      const signature = JSON.stringify([key, saved, size, picked]);
      if (last === signature) return;
      last = signature;
      const threshold = picked || current;
      fixed.hidden = Boolean(size);
      slider.hidden = !size;
      fixed.disabled = slider.disabled = !saved.enabled;
      if (size && saved.enabled) percent.before(detail);
      else fixed.after(detail);
      if (!size) {
        percent.textContent = "tokens";
        fixed.value = threshold.threshold_tokens ?? "";
        detail.textContent = saved.enabled ? tr("Context window unknown") : tr("Automatic compaction is off");
        return;
      }
      const ratio = threshold.threshold_percent || (threshold.threshold_tokens ?? automatic) * 100 / size;
      slider.value = Math.round(ratio || 1);
      function preview(n) {
        percent.textContent = n ? `${Number(n.toFixed(2))}%` : "—";
        const count = Math.min(automatic, Math.max(1, percentToTokens(size, n)));
        detail.textContent = !saved.enabled ? tr("Automatic compaction is off")
          : `${count.toLocaleString("en-US")} / ${tokens(size)}`;
      }
      preview(ratio);
      slider.oninput = () => preview(slider.valueAsNumber);
    });
    return box;
  };
  addEventListener("freehand-state", () => {
    const bar = $("context-usage"), st = view.state;
    bar.hidden = !st?.context_window;
    if (!bar.hidden) {
      bar.max = st.context_window;
      bar.value = st.context_tokens;
      const label = tr("Context used");
      bar.setAttribute("aria-label", label);
      const share = (bar.position * 100).toFixed(1);
      bar.title = `${label} ${share}% · ${st.context_tokens.toLocaleString()} / ${tokens(bar.max)}`;
    }
    $("drawer-body").querySelector(".session-info")?.update();
    document.querySelector(".pop.models .compact-slider")?.update();
  });
})();
