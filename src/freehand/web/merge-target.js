function aiMergeOption(tr, enabled, disabled, save) {
  const label = el('label', 'ai-merge-option');
  label.title = tr('AI syncs before work and again before delivery, tests the result, merges and syncs back.',
    'AI 开发前和交付前同步主线，在当前分支解决冲突，验证通过后合入主线并回同步。');
  const input = el('input');
  input.type = 'checkbox';
  input.checked = enabled;
  input.disabled = disabled;
  input.onchange = guard(async () => {
    input.disabled = true;
    const value = input.checked;
    try { await save(value); }
    catch (err) { input.checked = !value; throw err; }
    finally { input.disabled = false; }
  });
  const name = tr('AI auto-merge', 'AI 自动合并');
  input.setAttribute('aria-label', name);
  label.append(input, 'AI', el('span', '', name.slice(3)));
  return label;
}

function mainlineIcon(merged, incoming) {
  const mark = el('span', 'mainline-icon');
  const forward = icon('toMain'), reverse = icon('fromMain');
  if (merged != null) forward.dataset.included = merged;
  if (incoming != null) reverse.dataset.included = !incoming;
  mark.append(forward, reverse);
  return mark;
}

function mergeLabels(s) {
  let current = s.branch, main = s.target;
  if (s.destination && current === main) {
    current = s.bookmark || current;
    main = s.destination.bookmark || main;
    if (current === main) {
      const zh = document.documentElement.lang === 'zh-CN';
      current += zh ? '（当前）' : ' (current)';
      main += zh ? '（主线）' : ' (mainline)';
    }
  }
  return [current, main];
}

function mergeSuccessNote(merge) {
  const [current, main] = mergeLabels(merge);
  const [from, to] = merge.incoming ? [main, current] : [current, main];
  const title = document.documentElement.lang === 'zh-CN' ? '合并成功：' : 'Merge successful: ';
  const note = el('div', 'receipt ok merge-success');
  const text = el('span', '', title);
  text.append(el('code', '', from), ' → ', el('code', '', to));
  note.append(text);
  return note;
}

// Selecting a target never checks it out in the conversation's working folder.
window.freehandMergeTarget = ({ tr, button, bar, chip, picker, refLabel, placeKey, reconcileMenu,
  get, post, refresh, refRefresh }) => {
  const anchor = button('chip merge-target', '');
  const mark = el('span', 'checkout-icon');
  const quick = button('chip quick-merge', '', mark);
  const panelLabel = el('span');
  const panelButton = button('branch-mainline raw', '', panelLabel, icon('down'));
  for (const node of [anchor, panelButton]) {
    node.setAttribute('aria-haspopup', 'dialog');
    node.addEventListener('click', guard(openMenu));
  }
  anchor.hidden = quick.hidden = true;
  bar.append(quick, anchor);
  let seq = 0, key = '', state, pending, summaryRead, showSummary;
  const name = () => tr('Main branch', '主分支');
  const none = () => tr('No mainline', '无主线');
  const fallback = s => s?.target === '' ? none() : tr('Mainline', '主线');
  function inclusionTitle(s) {
    if (!s.target) return fallback(s);
    const lines = [`${name()}: ${s.target}`];
    if (s.merged != null) lines.push(s.merged
      ? tr('→ Main includes the current branch', '→ 主线已包含当前分支')
      : tr('→ Main does not yet include the current branch', '→ 主线尚未包含当前分支'));
    if (s.incoming != null) lines.push(s.incoming
      ? tr('← The current branch does not yet include main', '← 当前分支尚未包含主线')
      : tr('← The current branch includes main', '← 当前分支已包含主线'));
    if (s.destination) lines.push(s.destination.path);
    if (s.aiMerge) lines.push(tr('AI auto-merge enabled', 'AI 自动合并已开启'));
    return lines.join('\n');
  }
  const labelOf = ref => [ref.branch, ref.bookmark].filter(Boolean).join(' · ');
  function draw(s) {
    state = s;
    key = placeKey();
    anchor.hidden = quick.hidden = !s?.branch;
    panelButton.disabled = anchor.hidden || anchor.disabled;
    const label = s?.target ? (s.destination ? labelOf(s.destination) : s.target) : fallback(s);
    panelLabel.textContent = s?.target ? `${tr('Mainline', '主线分支')} · ${label}` : label;
    panelButton.title = s?.destination ? `${label} · ${s.destination.path}` : label;
    if (anchor.hidden) return;
    chip(anchor, null, s.target || fallback(s), inclusionTitle(s), s.destination?.bookmark || s.targetBookmark);
    if (s.target && s.aiMerge) anchor.lastChild.before(icon('star'));
    mark.replaceChildren(s.target ? mainlineIcon(s.merged, s.incoming) : mainlineIcon());
    if (s.target && s.incoming) {
      const [current, main] = mergeLabels(s);
      quick.title = tr(`Merge ${main} into ${current}`, `将 ${main} 合入 ${current}`);
      if (s.behind > 0) {
        mark.append(el('span', 'mainline-gap', String(s.behind)));
        quick.title += tr(` (${s.behind} behind)`, `（落后主线 ${s.behind} 个提交）`);
      }
      quick.onclick = actionFor(s, key, 'merge-from-main', s.target, s.destination);
    } else {
      quick.title = anchor.title;
      quick.onclick = null;
    }
    quick.setAttribute('aria-label', quick.title);
    quick.disabled = anchor.disabled || !quick.onclick;
    anchor.dataset.status = s.target && s.merged != null ? (s.merged ? 'merged' : 'pending') : '';
  }
  // Cache labels only: a preview must never enable a merge or supply a revision.
  const hgLabels = 'freehand.hgMainlines';
  function preview(s) {
    if (s.vcs !== 'hg' || s.target === '' || (s.target && !s.targetBookmark)) return s;
    const last = recall(hgLabels, {})[view.session];
    if (!last || last.cwd !== view.state.cwd || (s.targetBookmark && last.bookmark !== s.targetBookmark)) return s;
    return { ...s, target: last.target, targetBookmark: last.bookmark };
  }
  // Only confirmed results can replace the last known badge, never loading or error placeholders.
  function received(s) {
    draw(s);
    if (view.session && s && !s.error) {
      if (s.vcs === 'hg') {
        const labels = recall(hgLabels, {});
        if (s.target) labels[view.session] = { cwd: s.cwd, target: s.target, bookmark: s.destination.bookmark };
        else delete labels[view.session];
        keep(hgLabels, labels);
      }
      view.treeUI.mergeChanged(view.session, !!s.target && s.merged === false, s.incoming);
    }
  }
  function render(s) {
    if (!view.session || !s?.repo || !s.branch) {
      ++seq;
      draw(null);
    } else if (key !== placeKey() || state?.branch !== s.branch || state?.bookmark !== s.bookmark) {
      ++seq;
      pending = null;
      draw(s.preview ? preview(s) : { branch: s.branch, bookmark: s.bookmark, vcs: s.vcs });
    } else draw(state);
  }
  // The Hg badge already has both revisions. Only ask for public choices, never re-read private Shares.
  function read(force) {
    const here = placeKey(), cwd = view.state.cwd;
    if (!force && pending?.here === here) return pending.promise;
    const signal = AbortSignal.timeout(15000);
    const badge = summaryRead?.here === here && summaryRead.promise;
    const refsOnly = state?.vcs === 'hg';
    const params = { picker: 'targets', cwd, snapshot: '1' };
    if (force) params.refresh = '1';
    if (refsOnly) {
      params.candidates = '1';
      if (state.mainRoot) params.mainRoot = state.mainRoot;
    }
    const promise = get('checkout-picker', params, signal).then(async data => {
      if (refsOnly && !state?.mainRoot && here === placeKey()) await (badge || update(state));
      if (data.error || data.cwd !== cwd || !(refsOnly ? data.refs : data.branch)) {
        throw new Error(data.error || 'Unavailable');
      }
      return data;
    }).finally(() => { if (pending?.promise === promise) pending = null; });
    pending = { here, promise };
    return promise;
  }
  async function update(s, apply) {
    const id = ++seq, here = placeKey(), cwd = view.state?.cwd;
    if (!view.session || (!apply && (!s?.repo || !s.branch))) return render(null);
    let data;
    try {
      const promise = get('checkout-picker', { picker: 'targets', cwd, summary: '1' }, AbortSignal.timeout(15000));
      summaryRead = { here, id, promise };
      data = await promise;
    } catch { return; } // Keep known labels when the live checkout is unavailable.
    finally { if (summaryRead?.id === id) summaryRead = null; }
    if (id !== seq || here !== placeKey() || data.cwd !== cwd || data.error) return;
    if (apply && !apply(data)) return;
    // Summary responses do not enumerate candidates. Keep the list while its independent refresh runs.
    if (data.mainRoot && data.mainRoot === state?.mainRoot && data.root === state.root) {
      data.targets = state.targets;
      data.refreshed = state.refreshed;
    }
    received(data);
    showSummary?.();
    return data;
  }
  async function openMenu({ currentTarget: trigger }) {
    if (toggleMenuClosed(trigger)) return;
    closeMenus();
    const here = placeKey(), footer = el('div', 'merge-footer');
    const reload = refRefresh(tr('Refresh mainline branches', '刷新主线分支'), () => load(true));
    reload.stamp(state);
    const redraw = picker(trigger, name(), [], { footer, reload, hg: state?.vcs === 'hg' });
    const current = () => here === placeKey() && footer.isConnected && !anchor.hidden;
    const paint = (loading = false, retry = null) => {
      if (!current()) return;
      const s = state;
      footer.replaceChildren();
      if (retry) footer.append(retry);
      else if (loading) {
        const hint = s.vcs === 'hg' ? tr('Loading branches and bookmarks…', '正在加载其他分支和书签…')
          : tr('Loading branches…', '正在加载其他分支…');
        footer.append(el('div', 'sub', hint));
      }
      const actions = trigger === anchor && (s.target || s.targetBookmark);
      const rows = entriesFor(s, here, actions ? footer : null);
      footer.hidden = !footer.childElementCount;
      redraw(rows, loading);
    };
    async function load(force = false) {
      reload.disabled = true;
      const repaint = () => paint(true);
      showSummary = repaint;
      repaint();
      try {
        const check = force && state.mainRoot ? update(state) : null;
        const data = await read(force);
        if (!current()) return;
        if (data.refs) {
          if (data.mainRoot !== state.mainRoot || data.root !== state.root) throw new Error('Checkout changed');
          const dest = state.destination;
          const moved = data.fresh && dest?.path === state.mainRoot && !data.refs.some(ref =>
            ref.branch === dest.branch && ref.bookmark === dest.bookmark && ref.node === state.targetId);
          state.refreshed = data.refreshed;
          state.targets = data.refs.map(({ path, branch, bookmark }) => ({ path, branch, bookmark }));
          if (check || moved) {
            paint(true);
            if (!await (check || update(state)) || !current() || state.mainRoot !== data.mainRoot) {
              throw new Error('Stale');
            }
          }
        } else if (!anchor.disabled) {
          ++seq;
          reconcileMenu(data);
          received(data);
        }
        reload.stamp(data);
        paint();
      } catch {
        if (!current()) return;
        const retry = button('targets-retry', '', tr('Load failed. Retry', '加载分支失败，点击重试'));
        retry.addEventListener('click', () => load(force));
        paint(false, retry);
      } finally {
        reload.disabled = false;
        if (showSummary === repaint) showSummary = null;
      }
    }
    await load();
  }
  function actionFor(s, here, action, target, destination) {
    return guard(async () => {
      if (here !== placeKey() || anchor.disabled) return;
      if (action !== 'select') closeMenus();
      pending = null;
      ++seq;
      anchor.disabled = panelButton.disabled = quick.disabled = true;
      try {
        const result = await post('merge-target', { action, target, expected_cwd: s.cwd, branch: s.branch,
          bookmark: s.bookmark, destination,
          confirm: action !== 'select', sourceId: s.sourceId, targetId: s.targetId });
        if (here !== placeKey()) return;
        pending = null;
        if (action === 'select') {
          // The selection was validated against live refs, not the menu's manual snapshot.
          ++seq;
          received({ ...result, branches: state.branches, targets: state.targets, refreshed: state.refreshed });
          return;
        }
        if (result.merged && action === 'merge-from-main') {
          if (state === s) draw({ ...s, incoming: false });
          const from = destination ? labelOf(destination) : target;
          toast(tr(`Merged ${from} into current branch`, `已将 ${from} 合入当前分支`));
        } else if (result.merged) toast(tr(`Merged into ${target}`, `已合并到 ${target}`));
        else if (result.handoff) toast(result.handoff === 'queued'
          ? tr('Merge failed. Queued for AI.', '合并失败，已排队交给 AI 处理')
          : tr('Merge failed. Sent to AI.', '合并失败，已交给 AI 处理'));
        else if (result.deliveryError) {
          toast(tr('Merge failed. AI handoff failed: ', '合并失败，未能交给 AI：') + result.deliveryError);
        } else toast(result.reason);
        if (result.retained) notice(tr('Worktree retained: ', '已保留工作树：') + result.retained);
      } finally {
        anchor.disabled = false;
        quick.disabled = !quick.onclick;
        panelButton.disabled = anchor.hidden;
        if (here === placeKey() && action !== 'select') refresh({ pr: false });
      }
    });
  }
  function entriesFor(s, here, footer) {
    const act = (action, target, destination) => actionFor(s, here, action, target, destination);
    const live = !!s.cwd && !s.preview;
    const entries = [];
    const hg = s.vcs === 'hg';
    const selected = s.destination || { branch: s.target, bookmark: s.targetBookmark };
    function add(ref, checked) {
      const name = ref.bookmark || ref.branch;
      const bound = ref.path && ref.path !== s.mainRoot;
      let label = refLabel(name, !!ref.bookmark);
      if (hg) {
        const row = el('span', 'hg-target');
        row.append(label);
        if (bound) row.append(el('span', 'raw', baseName(ref.path)));
        label = row;
      }
      entries.push({ title: bound ? ref.path : name, match: name, label, selected: checked,
        run: checked ? () => {} : act('select', ref.branch, hg ? ref : undefined) });
    }
    if (selected.branch || selected.bookmark) add(selected, true);
    if (live) {
      entries.push({ cls: 'no-mainline', title: none(), match: none(), label: none(),
        selected: !s.target, run: act('select', '') });
      for (const ref of s.targets || []) {
        if (ref.path !== selected.path || ref.branch !== selected.branch || ref.bookmark !== selected.bookmark) {
          add(ref, false);
        }
      }
      for (const branch of s.branches || []) if (branch !== s.target) add({ branch }, false);
    }
    if (!footer) return entries;
    const dest = s.destination;
    const [current, main] = live ? mergeLabels(s) : [s.branch, s.targetBookmark || s.target];
    function direction(b, arrow, count) {
      b.replaceChildren(el('span', '', current), ` ${arrow} `, el('span', '', main));
      b.title = b.textContent;
      if (count > 0) {
        b.dataset.count = count;
        b.title += tr(` (${count} ${count === 1 ? 'commit' : 'commits'})`, `（${count} 个提交）`);
        b.setAttribute('aria-label', b.title);
      }
    }
    const incoming = button('merge-from-main');
    direction(incoming, '←', s.incoming && s.behind);
    incoming.disabled = !s.incoming;
    if (live && !s.incoming) incoming.title += tr(' (already included)', '（当前分支已包含主线）');
    incoming.addEventListener('click', act('merge-from-main', s.target, s.destination));
    const action = button('merge-now');
    direction(action, '→', !s.merged && s.ahead);
    action.disabled = s.merged !== false;
    action.addEventListener('click', act('merge', s.target, s.destination));
    if (dest && dest.path !== s.mainRoot) footer.append(el('div', 'sub raw', dest.path));
    if (s.merged && s.ahead > 0) footer.append(el('div', 'sub', tr(
      'History includes return merges. No merge into main needed.', '含纯回合并提交，无需再合入主线。')));
    if (s.changes) footer.append(el('div', 'sub', tr('Uncommitted changes', '存在未提交修改')));
    if (!action.disabled || !incoming.disabled) footer.append(el('div', 'sub',
      tr('On conflict, ask AI in this chat to take over.', '合并冲突时，自动交给本对话的 AI 处理。')));
    const same = s.branch === s.target && (!dest || (dest.path === s.root && s.bookmark === dest.bookmark));
    footer.append(aiMergeOption(tr, s.aiMerge, !live || same, async enabled => {
      if (here !== placeKey() || anchor.disabled) throw new Error(tr('Reopen the menu.', '请重新打开菜单。'));
      anchor.disabled = panelButton.disabled = quick.disabled = true;
      try {
        await post('merge-target', { action: 'ai-merge', aiMerge: enabled, expected_cwd: s.cwd,
          branch: s.branch, bookmark: s.bookmark, target: s.target, destination: dest });
        if (here !== placeKey()) return;
        pending = null;
        ++seq;
        received({ ...state, aiMerge: enabled });
        const option = footer.querySelector('.ai-merge-option input');
        if (option) option.checked = enabled;
      } finally {
        anchor.disabled = false;
        quick.disabled = !quick.onclick;
        panelButton.disabled = anchor.hidden;
      }
    }));
    const buttons = el('div', 'merge-actions');
    buttons.append(action, incoming);
    footer.append(buttons);
    return entries;
  }
  return { render, update, panelButton };
};
