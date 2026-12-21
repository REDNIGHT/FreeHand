// Selecting a target never checks it out in the conversation's working folder.
window.freehandMergeTarget = ({ tr, button, bar, chip, picker, refLabel, placeKey, forMenu, get, post, refresh }) => {
  const anchor = button('chip merge-target', '');
  anchor.setAttribute('aria-haspopup', 'dialog');
  anchor.hidden = true;
  bar.append(anchor);
  let seq = 0, key = '', state;
  const name = () => tr('Main branch', '主分支');
  const status = s => s.merged ? tr('Merged', '已合并') : tr('Not merged', '未合并');
  function draw(s) {
    state = s;
    key = placeKey();
    anchor.hidden = !s?.branch;
    if (anchor.hidden) return;
    const title = s.target ? `${name()}: ${s.target} · ${status(s)}` : name();
    chip(anchor, 'gitmerge', s.target || name(), title);
    anchor.dataset.status = s.target ? (s.merged ? 'merged' : 'pending') : '';
    if (s.merged) anchor.querySelector('.checkout-icon').append(icon('check'));
  }
  function render(s) {
    if (!view.session || !s?.repo || s.vcs === 'hg' || !s.branch) {
      ++seq;
      draw(null);
    } else if (key !== placeKey() || state?.branch !== s.branch) draw({ branch: s.branch });
    else draw(state);
  }
  async function update(s) {
    const id = ++seq, here = placeKey();
    if (!view.session || !s?.repo || s.vcs === 'hg' || !s.branch) return render(null);
    try {
      const data = await get('checkout-picker', { picker: 'targets', cwd: view.state.cwd });
      if (id === seq && here === placeKey()) draw(data);
    } catch {
      if (id === seq && here === placeKey()) draw({ branch: s.branch });
    }
  }
  anchor.addEventListener('click', guard(async () => {
    const here = placeKey(), s = await forMenu(anchor, 'targets');
    if (!s?.branch || here !== placeKey()) return;
    ++seq;
    draw(s);
    const act = (action, target) => guard(async () => {
      if (here !== placeKey() || anchor.disabled) return;
      anchor.disabled = true;
      try {
        const result = await post('merge-target', { action, target, expected_cwd: s.cwd, branch: s.branch,
          confirm: action === 'merge', sourceId: s.sourceId, targetId: s.targetId });
        if (here !== placeKey()) return;
        if (action === 'select') { ++seq; draw(result); return; }
        if (result.merged) toast(tr(`Merged into ${target}`, `已合并到 ${target}`));
        else if (result.handoff) toast(result.handoff === 'queued'
          ? tr('Merge failed. Queued for AI.', '合并失败，已排队交给 AI 处理')
          : tr('Merge failed. Sent to AI.', '合并失败，已交给 AI 处理'));
        else toast(tr('Merge failed. AI handoff failed: ', '合并失败，未能交给 AI：') + result.deliveryError);
        if (result.retained) notice(tr('Worktree retained: ', '已保留工作树：') + result.retained);
      } finally {
        anchor.disabled = false;
        if (here === placeKey() && action === 'merge') refresh({ pr: false });
      }
    });
    const entries = s.branches.filter(b => b !== s.branch).map(b => ({
      title: b, match: b, label: refLabel(b), selected: b === s.target, run: act('select', b),
    }));
    const action = button('merge-now', '', icon('gitmerge'), tr('Merge now', '立即合并'));
    action.disabled = !s.target || s.merged;
    action.addEventListener('click', () => { closeMenus(); act('merge', s.target)(); });
    const footer = el('div', 'merge-footer');
    const row = el('div', 'sub');
    const label = s.target ? `${s.branch} → ${s.target}` : tr('Choose a main branch', '请选择主分支');
    row.append(el('span', 'raw', label));
    if (s.target) row.append(el('b', s.merged ? 'merged' : 'pending', status(s)));
    footer.append(row);
    if (s.changes) footer.append(el('div', 'sub', tr('Uncommitted changes', '存在未提交修改')));
    if (!action.disabled) footer.append(el('div', 'sub', tr('On failure, ask AI in this chat to take over.',
      '合并失败时，自动交给本对话的 AI 处理。')));
    footer.append(action);
    picker(anchor, name(), entries, { footer });
  }));
  return { render, update };
};
