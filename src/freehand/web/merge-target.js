// Selecting a target never checks it out in the conversation's working folder.
window.freehandMergeTarget = ({ tr, button, bar, chip, picker, refLabel, placeKey, forMenu, get, post, refresh }) => {
  const anchor = button('chip merge-target', '');
  anchor.setAttribute('aria-haspopup', 'dialog');
  anchor.hidden = true;
  bar.append(anchor);
  let seq = 0, key = '', state;
  const name = () => tr('Main branch', '主分支');
  const none = () => tr('No mainline', '无主线');
  const status = s => s.merged ? tr('Merged', '已合并') : tr('Not merged', '未合并');
  const labelOf = ref => [ref.branch, ref.bookmark].filter(Boolean).join(' · ');
  function draw(s) {
    state = s;
    key = placeKey();
    anchor.hidden = !s?.branch;
    if (anchor.hidden) return;
    const title = s.target ? `${name()}: ${s.target} · ${status(s)}` : none();
    const dest = s.destination;
    chip(anchor, 'gitmerge', s.target || none(), dest ? `${title}\n${dest.path}` : title, dest?.bookmark);
    anchor.dataset.status = s.target ? (s.merged ? 'merged' : 'pending') : '';
    if (s.merged) anchor.querySelector('.checkout-icon').append(icon('check'));
  }
  // Only confirmed results can replace the last known badge, never loading or error placeholders.
  function received(s) {
    draw(s);
    if (view.session && s && !s.error) view.treeUI.mergeChanged(view.session, Boolean(s.target && s.merged));
  }
  function render(s) {
    if (!view.session || !s?.repo || !s.branch) {
      ++seq;
      draw(null);
    } else if (key !== placeKey() || state?.branch !== s.branch || state?.bookmark !== s.bookmark) {
      draw({ branch: s.branch, bookmark: s.bookmark });
    } else draw(state);
  }
  async function update(s) {
    const id = ++seq, here = placeKey();
    if (!view.session || !s?.repo || !s.branch) {
      if (view.session && s && !s.error) view.treeUI.mergeChanged(view.session, false);
      return render(null);
    }
    try {
      const data = await get('checkout-picker', { picker: 'targets', cwd: view.state.cwd, summary: '1' });
      if (id === seq && here === placeKey()) received(data);
    } catch {
      if (id === seq && here === placeKey()) draw({ branch: s.branch, bookmark: s.bookmark });
    }
  }
  anchor.addEventListener('click', guard(async () => {
    const here = placeKey(), s = await forMenu(anchor, 'targets');
    if (!s?.branch || here !== placeKey()) return;
    ++seq;
    received(s);
    const act = (action, target, destination) => guard(async () => {
      if (here !== placeKey() || anchor.disabled) return;
      anchor.disabled = true;
      try {
        const result = await post('merge-target', { action, target, expected_cwd: s.cwd, branch: s.branch,
          syncBack: action === 'merge' && sync.checked, bookmark: s.bookmark, destination,
          confirm: action !== 'select', sourceId: s.sourceId, targetId: s.targetId });
        if (here !== placeKey()) return;
        if (action === 'select') { ++seq; received(result); return; }
        if (result.synced === false) {
          const message = tr('Merged, but sync back failed. ', '目标已合并，同步回当前分支失败。');
          toast(message + (result.handoff ? tr('Sent to AI.', '已交给 AI 处理') : result.deliveryError));
        } else if (result.synced) toast(tr(`Merged into ${target} and synced back`, `已合并到 ${target} 并同步回当前分支`));
        else if (result.merged && action === 'merge-from-main') {
          const from = destination ? labelOf(destination) : target;
          toast(tr(`Merged ${from} into current branch`, `已将 ${from} 合入当前分支`));
        } else if (result.merged) toast(tr(`Merged into ${target}`, `已合并到 ${target}`));
        else if (result.handoff) toast(result.handoff === 'queued'
          ? tr('Merge failed. Queued for AI.', '合并失败，已排队交给 AI 处理')
          : tr('Merge failed. Sent to AI.', '合并失败，已交给 AI 处理'));
        else toast(tr('Merge failed. AI handoff failed: ', '合并失败，未能交给 AI：') + result.deliveryError);
        if (result.retained) notice(tr('Worktree retained: ', '已保留工作树：') + result.retained);
      } finally {
        anchor.disabled = false;
        if (here === placeKey() && action !== 'select') refresh({ pr: false });
      }
    });
    const entries = s.targets ? s.targets.map(ref => {
      const label = el('span', 'hg-target');
      label.append(refLabel(ref.branch));
      if (ref.bookmark) label.append(refLabel(ref.bookmark, true));
      label.append(el('span', 'raw', baseName(ref.path)));
      return { title: ref.path, match: `${labelOf(ref)} ${ref.path}`, label,
        selected: ref.path === s.destination?.path, run: act('select', ref.branch, ref) };
    }) : s.branches.filter(b => b !== s.branch).map(b => ({
      title: b, match: b, label: refLabel(b), selected: b === s.target, run: act('select', b),
    }));
    entries.unshift({ cls: 'no-mainline', title: none(), match: none(), label: none(),
      selected: !s.target, run: act('select', '') });
    const footer = el('div', 'merge-footer');
    const show = () => picker(anchor, name(), entries, { footer, hg: s.vcs === 'hg' });
    if (!s.target) {
      footer.hidden = true;
      return show();
    }
    const dest = s.destination;
    let current = s.branch, main = s.target;
    if (dest && current === main) {
      current = s.bookmark || current;
      main = dest.bookmark || main;
      if (current === main) [current, main] = [baseName(s.root), baseName(dest.path)];
    }
    function direction(b, from, to, syncBack = false) {
      b.replaceChildren(el('span', '', from), syncBack ? ' ↔ ' : ' → ', el('span', '', to));
      b.title = b.textContent;
    }
    const incoming = button('merge-from-main');
    direction(incoming, main, current);
    incoming.disabled = !s.incoming;
    if (!s.incoming) incoming.title += tr(' (already included)', '（当前分支已包含主线）');
    incoming.addEventListener('click', () => { closeMenus(); act('merge-from-main', s.target, s.destination)(); });
    const action = button('merge-now');
    action.disabled = s.merged;
    action.addEventListener('click', () => { closeMenus(); act('merge', s.target, s.destination)(); });
    if (dest) footer.append(el('div', 'sub raw', dest.path));
    if (s.changes) footer.append(el('div', 'sub', tr('Uncommitted changes', '存在未提交修改')));
    if (!action.disabled || !incoming.disabled) footer.append(el('div', 'sub',
      tr('On failure, ask AI in this chat to take over.', '合并失败时，自动交给本对话的 AI 处理。')));
    const option = el('label', 'merge-sync');
    const sync = el('input');
    sync.type = 'checkbox';
    sync.checked = s.syncBack !== false;
    direction(action, current, main, sync.checked);
    sync.addEventListener('change', guard(async () => {
      if (here !== placeKey()) return;
      direction(action, current, main, sync.checked);
      sync.disabled = action.disabled = true;
      try {
        await post('merge-target', { action: 'sync-preference', expected_cwd: s.cwd, syncBack: sync.checked });
      } catch (err) {
        sync.checked = !sync.checked;
        direction(action, current, main, sync.checked);
        throw err;
      } finally {
        sync.disabled = false;
        action.disabled = s.merged;
      }
    }));
    option.append(sync, tr('Sync back after merging into main', '合入主线后自动同步回当前分支'));
    const buttons = el('div', 'merge-actions');
    buttons.append(action, incoming);
    footer.append(option, buttons);
    show();
  }));
  return { render, update };
};
