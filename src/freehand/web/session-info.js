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

  async function saveSetting(sid, key, value) {
    const result = await api(`/api/sessions/${sid}/config`, { key, value });
    if (view.session === sid) setState(result.state);
  }

  // Pending edits take precedence. A model-specific null threshold means automatic, not inheritance.
  function compactionFor(st) {
    const pending = st.pending?.session_compaction || st.pending?.compaction;
    let saved = pending || st.compaction || {};
    if (pending?.threshold_percent) {
      const { threshold_percent, ...value } = pending;
      value.threshold_tokens = st.context_window ? Math.max(1, Math.round(st.context_window * threshold_percent / 100))
        : null;
      saved = value;
    }
    const key = `${st.provider}/${st.model}`;
    const override = saved.model_overrides?.[key];
    const perModel = override && "threshold_tokens" in override;
    return { key, pending, saved, override, perModel, current: perModel ? override : saved };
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
    const windowField = numberField(tr("Context window"), value => saveSetting(sid, "session_window", value));
    windowField.max = 100000000;
    windowField.title = tr("Override context_window");
    const windowBox = el("span", "window-field");
    windowBox.append(windowField, " tokens");
    usage.append(row(tr("Last context usage"), usedText), row(tr("Context window"), windowBox),
      meterRow, row(caption, limit));
    const form = el("form", "info-box");
    body.replaceChildren(name, basic, el("h3", "", tr("Context")), usage,
      el("h3", "", tr("Compaction")), form);
    let last;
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
      const waiting = "session_window" in st.pending;
      if (document.activeElement !== windowField) {
        windowField.value = (waiting ? st.pending.session_window : size) ?? "";
        windowField.placeholder = waiting ? tr("Auto") : tr("Unknown");
      }
      const { key, pending, saved, override, perModel, current } = compactionFor(st);
      const signature = JSON.stringify([key, size, st.compaction, pending, waiting]);
      if (last === signature) return;  // Usage updates must not replace an in-progress edit.
      last = signature;
      const fixed = current.threshold_tokens ?? "";
      const threshold = el("input"), save = el("button", "btn ink", tr("Save to this conversation"));
      const label = tr("Automatic compaction");
      const auto = toggle(saved.enabled, update, label);
      threshold.type = "number";
      threshold.min = "1";
      threshold.placeholder = tr("Auto");
      threshold.value = fixed;
      const title = perModel ? tr("Model threshold (tokens)")
        : tr("Trigger threshold (tokens)");
      threshold.setAttribute("aria-label", title);
      const fields = el("div", "threshold-fields"), percent = el("input");
      percent.type = "number";
      percent.step = "any";
      percent.placeholder = threshold.placeholder;
      percent.setAttribute("aria-label", tr("Threshold (% of context window)"));
      fields.append(threshold);
      if (size) fields.append(percent, "%");
      function syncPercent() {
        percent.value = size && threshold.value ? Number((threshold.valueAsNumber * 100 / size).toFixed(2)) : "";
      }
      syncPercent();
      threshold.oninput = () => { syncPercent(); update(); };
      percent.oninput = () => {
        threshold.value = percent.value ? Math.round(percent.valueAsNumber * size / 100) : "";
        update();
      };
      const budgets = [["reserve_tokens", tr("Headroom")], ["keep_recent_tokens", tr("Keep recent verbatim")]]
        .map(([name, label]) => {
          const input = el("input"), unit = el("span", "window-field");
          Object.assign(input, { type: "number", name, min: 0, required: true, oninput: update });
          input.defaultValue = override?.[name] ?? saved[name] ?? opts[name];
          input.setAttribute("aria-label", label);
          unit.append(input, " tokens");
          return { input, field: row(label, unit) };
        });
      const note = el("p"), enabled = () => auto.getAttribute("aria-checked") === "true";
      function update() {
        save.disabled = enabled() === Boolean(saved.enabled) && threshold.value === String(fixed)
          && budgets.every(({ input }) => input.value === input.defaultValue);
        note.textContent = !enabled() ? tr(
          "Off: the fixed threshold is ignored. Compaction may still run near the limit.")
          : !size ? tr("Context window unknown") : tr("Saved as tokens. Leave blank for the window minus headroom.");
      }
      update();
      form.replaceChildren(row(label, auto), row(title, fields), note, ...budgets.map(b => b.field));
      if (pending || waiting) form.append(el("p", "", tr("Changes apply after this turn.")));
      form.append(save);
      form.onsubmit = guard(async event => {
        event.preventDefault();
        const value = { ...saved, enabled: enabled() };
        // Edit only changed fields at their current scope, leaving inherited defaults alone.
        const local = { ...override };
        if (threshold.value !== String(fixed)) {
          (perModel ? local : value).threshold_tokens = threshold.value === "" ? null : threshold.valueAsNumber;
        }
        for (const { input } of budgets) {
          if (input.value === input.defaultValue) continue;
          (input.name in local ? local : value)[input.name] = input.valueAsNumber;
        }
        if (override) value.model_overrides = { ...saved.model_overrides, [key]: local };
        save.disabled = true;
        try { await saveSetting(sid, "session_compaction", value); }
        finally { update(); }
      });
    };
    body.update();
  };

  // A draft's model is applied after creation, so its initial token budget may differ from the default model's.
  freehandSessionInfo.applyDraftBudget = async (sid, model) => {
    const { compaction } = await draftSettings(model);
    if (view.session === sid && compaction.threshold_tokens !== view.state.compaction.threshold_tokens) {
      await saveSetting(sid, "session_compaction", compaction);
    }
  };

  freehandSessionInfo.setThreshold = (st, threshold) => {
    const { key, saved, override, perModel } = compactionFor(st);
    const value = { ...saved, ...threshold };
    if ("threshold_percent" in threshold) delete value.threshold_tokens;
    else delete value.threshold_percent;
    if (perModel) {
      const local = { ...override };
      delete local.threshold_tokens;
      value.model_overrides = { ...saved.model_overrides, [key]: local };
    }
    return saveSetting(st.id, "session_compaction", value);
  };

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
      const { key, saved, override, current } = compactionFor(st);
      const size = st.context_window, opts = st.compaction_status;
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
      const limit = Math.max(1, size - (override?.reserve_tokens ?? opts.reserve_tokens));
      const ratio = threshold.threshold_percent || (threshold.threshold_tokens ?? limit) * 100 / size;
      slider.value = Math.round(ratio || 1);
      function preview(n) {
        percent.textContent = n ? `${Number(n.toFixed(2))}%` : "—";
        const count = Math.min(limit, Math.max(1, Math.round(size * n / 100)));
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
