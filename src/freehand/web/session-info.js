// The drawer edits this conversation's settings, never the defaults for new conversations.
"use strict";
(() => {
  const tr = (en, zh) => document.documentElement.lang === "zh-CN" ? zh : en;
  const tokens = n => `${n.toLocaleString("en-US")} tokens`;
  const row = (name, value) => {
    const line = el("div", "info-row");
    line.append(name instanceof Node ? name : el("span", "", name),
      value instanceof Node ? value : el("span", "", value || "—"));
    return line;
  };

  window.freehandSessionInfo = (body, sid) => {
    if (!sid) return;
    body.classList.add("session-info");
    const name = el("h3"), basic = el("div", "info-box"), usage = el("div", "info-box");
    const form = el("form", "info-box");
    body.replaceChildren(name, basic, el("h3", "", tr("Context", "上下文")), usage,
      el("h3", "", tr("Compaction", "压缩设置")), form);
    let last;
    body.update = () => {
      const st = view.state;
      if (st?.id !== sid) return;
      name.textContent = titlePreview(st) || tr("Untitled conversation", "未命名对话");
      const effort = st.reasoning_effort && effortName(st.reasoning_effort, st.efforts);
      basic.replaceChildren(row(tr("Model", "模型"), st.model), row(tr("Reasoning", "推理强度"), effort),
        row(tr("Project", "项目"), st.project && projectName(st.project)),
        row(tr("Working directory", "工作目录"), st.cwd),
        row(tr("Conversation ID", "对话 ID"), sid));
      const opts = st.compaction_status, size = st.context_window, used = st.context_tokens;
      usage.replaceChildren(row(tr("Last context usage", "上次上下文用量"), tokens(used)),
        row(tr("Context window", "上下文窗口"), size ? tokens(size) : tr("Unknown", "未知")));
      if (size) {
        const bar = el("progress");
        bar.max = size;
        bar.value = used;
        bar.setAttribute("aria-label", tr("Context used", "上下文用量"));
        usage.append(row(bar, `${(used / size * 100).toFixed(1)}%`));
      }
      usage.append(row(opts.enabled ? tr("Effective threshold", "实际触发阈值") : tr("Fallback threshold", "兜底阈值"),
        opts.limit ? tokens(opts.limit) : tr("On overflow", "超限时尝试")));
      const pending = st.pending.session_compaction || st.pending.compaction;
      const key = `${st.provider}/${st.model}`;
      const signature = JSON.stringify([key, size, st.compaction, pending]);
      if (last === signature) return;  // Usage updates must not replace an in-progress edit.
      last = signature;
      const saved = pending || st.compaction || {};
      const override = saved.model_overrides?.[key];
      const perModel = override && "threshold_tokens" in override;
      const initialPercent = perModel ? null : saved.threshold_percent ?? null;
      let ratio = initialPercent;
      const fixed = (perModel ? override : saved).threshold_tokens ?? "";
      const threshold = el("input"), save = el("button", "btn ink", tr("Save to this conversation", "仅保存到当前对话"));
      const label = tr("Automatic compaction", "自动压缩");
      const auto = toggle(saved.enabled, update, label);
      threshold.type = "number";
      threshold.min = "1";
      threshold.placeholder = tr("Auto", "自动");
      threshold.value = ratio === null ? fixed : size ? Math.max(1, Math.round(size * ratio / 100)) : "";
      const title = perModel ? tr("Model threshold (tokens)", "当前模型阈值（tokens）")
        : tr("Trigger threshold (tokens)", "触发阈值（tokens）");
      threshold.setAttribute("aria-label", title);
      const fields = el("div", "threshold-fields"), percent = el("input");
      percent.type = "number";
      percent.step = "any";
      percent.disabled = !size;
      percent.placeholder = size ? threshold.placeholder : "—";
      percent.setAttribute("aria-label", tr("Threshold (% of context window)", "触发阈值（占上下文窗口百分比）"));
      if (!size) percent.title = tr("Context window unknown", "上下文窗口未知，无法换算百分比");
      fields.append(threshold, percent, "%");
      function syncPercent() {
        percent.value = size && threshold.value ? Number((threshold.valueAsNumber * 100 / size).toFixed(2)) : "";
      }
      if (ratio === null) syncPercent();
      else percent.value = ratio;
      threshold.oninput = () => { ratio = null; syncPercent(); update(); };
      percent.oninput = () => {
        ratio = percent.value && !perModel ? percent.valueAsNumber : null;
        threshold.value = percent.value ? Math.round(percent.valueAsNumber * size / 100) : "";
        update();
      };
      const note = el("p"), enabled = () => auto.getAttribute("aria-checked") === "true";
      function update() {
        save.disabled = enabled() === Boolean(saved.enabled) && ratio === initialPercent
          && (ratio !== null || threshold.value === String(fixed));
        note.textContent = !enabled() ? tr(
          "Off: the fixed threshold is ignored. Compaction may still run near the limit.",
          "关闭时不使用自定义阈值，接近窗口上限或超限时仍会尝试压缩。") : ratio !== null ? tr(
          "Saved as a percentage. Recalculated on model switch if the window is known, capped by headroom.",
          "按百分比保存。切换模型时按新窗口换算，受预留空间限制。窗口未知时无法换算。") : tr(
          "Saved as tokens. Leave blank for the window minus headroom.",
          "按固定 Token 数保存。留空使用窗口大小减去预留空间。");
      }
      update();
      form.replaceChildren(row(label, auto), row(title, fields), note,
        row(tr("Headroom", "预留空间"), tokens(opts.reserve_tokens)),
        row(tr("Keep recent verbatim", "保留最近原文"), tokens(opts.keep_recent_tokens)));
      if (pending) form.append(el("p", "", tr("Changes apply after this turn.", "更改将在本轮结束后生效。")));
      form.append(save);
      form.onsubmit = guard(async event => {
        event.preventDefault();
        const value = { ...saved, enabled: enabled() };
        const next = threshold.value === "" ? null : threshold.valueAsNumber;
        if (perModel) {
          value.model_overrides = { ...saved.model_overrides, [key]: { ...override, threshold_tokens: next } };
        } else if (ratio !== null) {
          delete value.threshold_tokens;
          value.threshold_percent = ratio;
        } else {
          delete value.threshold_percent;
          value.threshold_tokens = next;
        }
        save.disabled = true;
        try {
          const result = await api(`/api/sessions/${sid}/config`, { key: "session_compaction", value });
          if (view.session === sid) setState(result.state);
        } finally { update(); }
      });
    };
    body.update();
  };
  const settings = st => st.pending?.session_compaction || st.pending?.compaction || st.compaction;
  freehandSessionInfo.setPercent = async (st, percent) => {
    const value = { ...settings(st), threshold_percent: percent };
    delete value.threshold_tokens;
    const key = `${st.provider}/${st.model}`;
    const override = value.model_overrides?.[key];
    if (override && "threshold_tokens" in override) {
      const local = { ...override };
      delete local.threshold_tokens;
      value.model_overrides = { ...value.model_overrides, [key]: local };
    }
    const result = await api(`/api/sessions/${st.id}/config`, { key: "session_compaction", value });
    if (view.session === st.id) setState(result.state);
  };

  freehandSessionInfo.slider = () => {
    const box = el("div", "compact-slider"), slider = el("input"), percent = el("b"), detail = el("div", "sub");
    const label = tr("Compaction threshold", "压缩阈值");
    detail.textContent = "—";
    Object.assign(slider, { type: "range", min: 1, max: 100, step: 1, disabled: true });
    slider.setAttribute("aria-label", label);
    box.append(row(label, percent), slider, detail);
    let draft, last;
    box.update = guard(async () => {
      let st = view.state;
      if (!view.session) {
        const model = modelNow(), scope = JSON.stringify([pickerConnection(), model]);
        if (draft?.scope !== scope) {
          last = null;
          slider.disabled = true;
          draft = { scope, data: api(withCwd(`/api/compaction?model=${encodeURIComponent(model || "")}`)) };
        }
        st = await draft.data;
        if (!box.isConnected || draft.scope !== scope) return;
      }
      if (!st) return;
      const saved = settings(st), size = st.context_window, opts = st.compaction_status;
      const picked = !view.session && view.next?.compactPercent;
      const key = `${st.provider}/${st.model}`;
      const signature = JSON.stringify([key, saved, size, picked]);
      if (last === signature) return;
      last = signature;
      const override = saved.model_overrides?.[key];
      const current = override && "threshold_tokens" in override ? override : saved;
      const limit = Math.max(1, size - (override?.reserve_tokens ?? opts.reserve_tokens));
      const ratio = picked || current.threshold_percent || (size && (current.threshold_tokens ?? limit) * 100 / size);
      slider.disabled = !saved.enabled || !size;
      slider.value = Math.round(ratio || 1);
      function preview(n) {
        percent.textContent = n ? `${Number(n.toFixed(2))}%` : "—";
        const count = Math.min(limit, Math.max(1, Math.round(size * n / 100)));
        detail.textContent = !saved.enabled ? tr("Automatic compaction is off", "自动压缩已关闭")
          : !size ? tr("Unknown context window", "上下文窗口未知")
          : `${count.toLocaleString("en-US")} / ${tokens(size)}`;
      }
      preview(ratio);
      slider.oninput = () => preview(slider.valueAsNumber);
      slider.onchange = guard(async () => {
        const n = slider.valueAsNumber;
        if (!st.id) { chooseNext("compactPercent", n); return; }
        try { await freehandSessionInfo.setPercent(st, n); }
        finally { last = null; if (box.isConnected) box.update(); }
      });
    });
    return box;
  };
  addEventListener("freehand-state", () => {
    const bar = $("context-usage"), st = view.state;
    bar.hidden = !st?.context_window;
    if (!bar.hidden) {
      bar.max = st.context_window;
      bar.value = st.context_tokens;
      const label = tr("Context used", "上下文用量");
      bar.setAttribute("aria-label", label);
      const share = (bar.position * 100).toFixed(1);
      bar.title = `${label} ${share}% · ${st.context_tokens.toLocaleString()} / ${tokens(bar.max)}`;
    }
    $("drawer-body").querySelector(".session-info")?.update();
    document.querySelector(".pop.models .compact-slider")?.update();
  });
})();
