function aiCheckoutOption(kind, name, hint, enabled, disabled, save) {
  const label = el('label', `ai-checkout-option ai-${kind}-option`);
  label.title = hint;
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
  input.setAttribute('aria-label', name);
  label.append(input, name);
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
      current += freehandI18n.tr(' (current)');
      main += freehandI18n.tr(' (mainline)');
    }
  }
  return [current, main];
}

function checkoutReceipt(cls, title, from, arrow, to, detail = '') {
  const note = el('div', `receipt ${cls}`);
  const text = el('span', '', title.replace(/： $/, '：'));
  if (from) text.append(el('code', '', from), ` ${arrow} `, el('code', '', to));
  text.append(detail);
  note.append(text);
  return note;
}

function mergeSuccessNote(merge) {
  const [current, main] = mergeLabels(merge);
  const [from, to] = merge.incoming ? [main, current] : [current, main];
  return checkoutReceipt('ok merge-success', freehandI18n.tr('Merge successful: '), from, '→', to);
}

function unchangedTitle(pull) {
  const { tr } = freehandI18n;
  return (pull ? tr('Nothing to pull: ') : tr('Nothing to push: ')).replace(/： $/, '：');
}

function remoteResultNote({ action, status, local, remote, total }) {
  const { tr } = freehandI18n;
  const pull = action === 'pull', arrow = pull ? '←' : '→';
  if (status === 'ok' || status === 'unchanged') {
    const title = status === 'unchanged' ? unchangedTitle(pull)
      : pull ? tr('Pull successful: ') : tr('Push successful: ');
    const count = tr(total === 1 ? ' ($1 commit)' : ' ($1 commits)', total);
    return checkoutReceipt('ok remote-result', title, local, arrow, remote, count);
  }
  const title = pull ? tr('Pull failed: ') : tr('Push failed: ');
  let detail = tr('Check the working directory and remote.');
  if (status === 'changed') detail = tr('Branch or remote changed. Review it again.');
  if (status === 'handoff') detail = tr(' · Integration needed. Sent to AI.');
  if (status === 'deliveryError') detail = tr(' · Integration needed. AI handoff failed.');
  return checkoutReceipt('failed remote-result', title, local, arrow, remote, detail);
}

// A branch belongs to the store; a bookmark belongs to a particular working folder.
function hgTargetFolder(path, main, base) {
  if (path === main) return freehandI18n.tr('Main');
  const prefix = base + '/';
  return pathKey(path).startsWith(prefix) ? pathKey(path).slice(prefix.length) : baseName(path);
}

function hgTargetTitle({ branch, bookmark, path }) {
  const { tr } = freehandI18n;
  return [bookmark && `${tr('Bookmark')}: ${bookmark}`, branch && `${tr('Branch')}: ${branch}`,
    path && `${tr('Worktree')}: ${path}`].filter(Boolean).join('\n');
}

// The pinned selection can also appear in the candidates. Count distinct folders before filtering.
function duplicateHgBookmarks(refs) {
  const folders = new Map(), repeated = new Set();
  for (const { bookmark, path } of refs) {
    if (!bookmark || !path) continue;
    if (folders.has(bookmark) && folders.get(bookmark) !== path) repeated.add(bookmark);
    folders.set(bookmark, path);
  }
  return repeated;
}

function hgTargetLabel(refLabel, ref, main, base, duplicates) {
  const { branch, bookmark, path } = ref;
  const row = el('span', 'hg-target');
  const name = refLabel(bookmark || branch, !!bookmark);
  row.append(name);
  if (path && (bookmark || path !== main)) {
    name.removeAttribute('title');
    row.title = hgTargetTitle(ref);
    if (bookmark && duplicates.has(bookmark)) {
      row.append(el('bdi', 'raw hg-target-folder', hgTargetFolder(path, main, base)));
    }
  }
  return row;
}

// Selecting a target never checks it out in the conversation's working folder.
window.freehandMergeTarget = ({ tr, button, bar, chip, picker, refLabel, placeKey, reconcileMenu,
  get, post, refresh, refRefresh, shortcuts }) => {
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
  const remoteJobs = new Map();
  let actionsBusy = false;
  let seq = 0, key = '', state, pending, bookmarkRead, summaryRead, showSummary;
  const name = () => state?.vcs === 'hg' ? tr('Mainline') : tr('Main branch');
  const none = () => tr('No mainline');
  const fallback = s => s?.pendingTarget || (s?.target === '' ? none() : tr('Mainline'));
  function inclusionTitle(s) {
    if (!s.target) return fallback(s);
    const lines = [`${name()}: ${s.destination?.bookmark || s.target}`];
    if (s.merged != null) lines.push(s.merged
      ? tr('→ Main includes the current branch')
      : tr('→ Main does not yet include the current branch'));
    if (s.incoming != null) lines.push(s.incoming
      ? tr('← The current branch does not yet include main')
      : tr('← The current branch includes main'));
    if (s.destination) lines.push(s.destination.path);
    if (s.aiMerge) lines.push(tr('AI auto-merge enabled'));
    return lines.join('\n');
  }
  const labelOf = ref => [ref.branch, ref.bookmark].filter(Boolean).join(' · ');
  function draw(s) {
    state = s;
    key = placeKey();
    anchor.hidden = quick.hidden = !s?.branch;
    const progress = remoteJobs.get(key);
    anchor.disabled = actionsBusy || !!progress;
    panelButton.disabled = anchor.hidden || anchor.disabled;
    anchor.setAttribute('aria-busy', String(!!progress));
    const label = s?.target ? (s.destination ? labelOf(s.destination) : s.target) : fallback(s);
    const title = s?.vcs === 'hg' ? tr('Mainline') : tr('Mainline branch');
    panelLabel.textContent = s?.target ? `${title} · ${label}` : label;
    panelButton.title = s?.destination ? `${label} · ${s.destination.path}` : label;
    if (anchor.hidden) return;
    if (progress) {
      chip(anchor, null, tr(progress), `${tr(progress)} ${s.bookmark || s.branch}`);
      anchor.lastChild.replaceWith(icon('refresh'));
    } else {
      chip(anchor, null, s.target || fallback(s), inclusionTitle(s), s.destination?.bookmark || s.targetBookmark);
      if (s.target && s.aiMerge) anchor.lastChild.before(icon('star'));
    }
    mark.replaceChildren(s.target ? mainlineIcon(s.merged, s.incoming) : mainlineIcon());
    if (s.target && s.incoming) {
      const [current, main] = mergeLabels(s);
      quick.title = tr("Merge $1 into $2", main, current);
      if (s.behind > 0) {
        mark.append(el('span', 'mainline-gap', String(s.behind)));
        quick.title += tr(" ($1 behind)", s.behind);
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
  // The Hg badge already has both revisions. Load the main repository candidates independently of Shares.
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
  function readBookmarks(here, data, force) {
    // The main snapshot can finish before the menu is reopened. Share only its still-pending supplement.
    const scope = JSON.stringify([here, data.root, data.mainRoot, data.refreshed]);
    if (!force && bookmarkRead?.scope === scope) return bookmarkRead.promise;
    const promise = get('checkout-picker', { cwd: data.cwd, picker: 'hg-mainline-bookmarks' },
      AbortSignal.timeout(15000)).finally(() => { if (bookmarkRead?.promise === promise) bookmarkRead = null; });
    bookmarkRead = { scope, promise };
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
      data.worktreeBase = state.worktreeBase;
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
    let bookmarks = [], remoteActions;
    const reload = refRefresh(state?.vcs === 'hg' ? tr('Refresh') : tr('Refresh mainline branches'), () => load(true));
    reload.stamp(state);
    const heading = el('div', 'ref-heading');
    const redraw = picker(trigger, heading, [], { title: name(), footer, reload, hg: state?.vcs === 'hg' });
    const current = () => here === placeKey() && footer.isConnected && !anchor.hidden;
    const paint = (loading = false, retry = null) => {
      if (!current()) return;
      const s = state;
      footer.replaceChildren();
      if (retry) footer.append(retry);
      else if (loading) {
        const hint = s.vcs === 'hg' ? tr('Loading branches and bookmarks…')
          : tr('Loading branches…');
        footer.append(el('div', 'sub', hint));
      }
      const composer = trigger === anchor;
      const showRemote = composer && !s.branch_error && s.branch === (s.assigned_branch ?? s.branch)
        && (s.preview ? !s.targetBookmark && (s.target === '' || s.target === s.branch)
          : s.sourceId && (s.noMainline || (s.sourceId === s.targetId && isMainline(s))));
      const merge = composer && !showRemote && (s.target || s.targetBookmark);
      const rows = entriesFor(s, here, heading, merge ? footer : null, bookmarks, composer);
      if (showRemote) {
        const key = JSON.stringify([s.branch, s.bookmark, s.sourceId, s.noMainline]);
        if (remoteActions?.key !== key) remoteActions = { key, row: remoteRow(s, here) };
        footer.append(remoteActions.row);
      }
      footer.hidden = !footer.childElementCount;
      redraw(rows, loading);
    };
    async function load(force = false) {
      if (force) remoteActions = null;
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
          state.worktreeBase = data.worktreeBase;
          state.targets = data.refs.map(({ path, branch, bookmark }) => ({ path, branch, bookmark }));
          const summary = check || (moved && update(state));
          paint(true);
          const extra = await readBookmarks(here, data, force);
          if (!current()) return;
          if (extra.mainRoot !== data.mainRoot || data.mainRoot !== state.mainRoot || data.root !== state.root) {
            throw new Error('Checkout changed');
          }
          bookmarks = extra.refs;
          if (summary) {
            paint(true);
            if (!await summary || !current() || state.mainRoot !== data.mainRoot) {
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
        const retry = button('targets-retry', '', tr('Load failed. Retry'));
        retry.addEventListener('click', () => load(force));
        paint(false, retry);
      } finally {
        reload.disabled = false;
        if (showSummary === repaint) showSummary = null;
      }
    }
    await load();
  }
  function direction(b, current, arrow, main, count) {
    b.replaceChildren(el('span', 'raw', current), ` ${arrow} `, el('span', 'raw', main));
    b.title = b.textContent;
    if (count > 0) {
      b.dataset.count = count;
      b.title += tr(count === 1 ? ' ($1 commit)' : ' ($1 commits)', count);
      b.setAttribute('aria-label', b.title);
    }
  }
  function showHandoff(result, source = '') {
    let message;
    if (result.handoff === 'queued') {
      message = source ? tr('Queued for AI in the original conversation.') : tr('Merge failed. Queued for AI.');
    } else if (result.handoff) {
      message = source ? tr('Sent to AI in the original conversation.') : tr('Merge failed. Sent to AI.');
    } else if (result.deliveryError) {
      message = (source ? tr('AI handoff failed: ') : tr('Merge failed. AI handoff failed: ')) + result.deliveryError;
    } else return false;
    toast(source + message);
    return true;
  }
  function remoteRow(s, here) {
    const row = el('div', 'mainline-remotes');
    const request = (action, extra) => post('merge-target', { action, expected_cwd: s.cwd, branch: s.branch,
      bookmark: s.bookmark, noMainline: s.noMainline, destination: s.destination, sourceId: s.sourceId, ...extra });
    const local = s.bookmark || s.branch;
    const caption = el('span', 'raw', tr('Loading…'));
    const link = button('mainline-remote', '', icon('cloud'), caption);
    link.onclick = guard(() => {
      closeMenus();
      return freehandPanels.openPanel('git', { tab: 'Remotes' });
    });
    const actions = el('div', 'merge-actions');
    const push = button('mainline-push', '', icon('cloud'), tr('Push'));
    const pull = button('mainline-pull', '', icon('cloud'), tr('Pull'));
    push.disabled = pull.disabled = true;
    actions.append(push, pull);
    row.append(link, actions);
    if (!s.preview) requestAnimationFrame(loadPlan);
    return row;

    async function loadPlan() {
      if (!row.isConnected || here !== placeKey()) return;
      let plan;
      try {
        plan = await request('push-info');
      } catch (err) {
        actions.remove();
        caption.textContent = tr('Unavailable');
        link.title = err.message;
        return;
      }
      if (!row.isConnected || here !== placeKey()) return;
      link.title = plan.pushAddress || tr('Remotes');
      if (!plan.remote && !plan.pullRemote) {
        actions.remove();
        caption.textContent = plan.chooseRemote ? tr('Choose a remote') : tr('Add remote');
        if (!plan.chooseRemote) {
          link.title = `${tr('Project')} → ${tr('Remotes')}`;
          link.onclick = guard(() => { closeMenus(); return freehandProject.manageRemotes(); });
        }
        return;
      }
      caption.textContent = [plan.remoteName, plan.repository].filter(Boolean).join(' · ');
      bind(push, plan, false);
      bind(pull, plan, true);
    }
    function bind(control, plan, pull) {
      const action = pull ? 'pull' : 'push', label = pull ? tr('Pull') : tr('Push');
      const remote = pull ? plan.pullRemote : plan.remote;
      if (!remote) return control.remove();
      control.disabled = false;
      direction(control, local, pull ? '←' : '→', remote, pull ? plan.behind : plan.ahead);
      control.lastElementChild.before(icon('cloud'));
      const route = control.textContent;
      const source = `${label} · ${route} · `;
      const address = pull ? plan.pullAddress : plan.pushAddress;
      const title = `${label}: ${control.title}`;
      control.setAttribute('aria-label', title);
      control.title = [title, address, tr('On conflict, ask AI in this chat to take over.')].filter(Boolean).join('\n');
      control.onclick = guard(async () => {
        if (here !== placeKey() || anchor.disabled) return;
        const session = view.session;
        closeMenus();
        remoteJobs.set(here, 'Checking connection…');
        draw(state);
        try {
          const check = await request(`${action}-preview`, { plan, confirm: true });
          if (showHandoff(check, source)) return;
          if (check.total === 0) {
            toast(unchangedTitle(pull) + route, null, 'done');
            return;
          }
          // Never replace an unrelated dialog or ask for confirmation in another conversation.
          if (view.session !== session || dialog.open) {
            const open = view.session !== session ? [tr('Open'), guard(() => openSession(session))] : null;
            const waiting = toast(source + tr('Waiting for your answer'), open);
            while (view.session !== session || dialog.open) {
              if (dialog.open) await new Promise(resolve => dialog.addEventListener('close', resolve, { once: true }));
              else await new Promise(resolve => addEventListener('freehand-state', resolve, { once: true }));
            }
            waiting.remove();
          }
          if (here !== placeKey()) return;
          const detail = pull
            ? tr(check.total === 1 ? 'Pull $1 commit from $2' : 'Pull $1 commits from $2', check.total, remote)
            : tr(check.total === 1 ? '$1 commit on $2 goes to $3.' : '$1 commits on $2 go to $3.',
              check.total, local, remote);
          const notice = pull ? `\n${tr('On conflict, ask AI in this chat to take over.')}` : '';
          const url = s.vcs === 'hg' ? (pull ? plan.pullUrl : plan.url) : address;
          const message = detail + (url ? `\n${url}` : '') + notice;
          if (!await confirmDialog(pull ? tr('Pull?') : tr('Push?'), message, label) || here !== placeKey()) return;
          remoteJobs.set(here, pull ? 'Pulling…' : 'Pushing…');
          draw(state);
          const result = await request(action, { plan, confirm: true, preview: check.preview });
          if (!showHandoff(result, source)) {
            const count = tr(result.total === 1 ? ' ($1 commit)' : ' ($1 commits)', result.total);
            toast(`${pull ? tr('Pulled') : tr('Pushed')} · ${route}${count}`, null, 'done');
          }
          if (here === placeKey()) refresh({ pr: false });
        } catch (err) {
          toast(source + err.message);
        } finally {
          remoteJobs.delete(here);
          if (here === placeKey()) draw(state);
        }
      });
    }
  }
  function setActionsBusy(busy) {
    actionsBusy = busy;
    draw(state);
  }
  function actionFor(s, here, action, target, destination) {
    return guard(async () => {
      if (here !== placeKey() || anchor.disabled) return;
      if (action !== 'select') {
        closeMenus();
        view.mergingSession = view.session;
        drawSendButton();
      }
      pending = null;
      ++seq;
      setActionsBusy(true);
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
        if (result.merged) {
          if ($('notice').textContent.startsWith('Merge branches changed.')) notice('');
          if (action === 'merge-from-main' && state === s) draw({ ...s, incoming: false });
        } else if (!showHandoff(result)) toast(result.reason);
        if (result.retained) notice(tr('Worktree retained: ') + result.retained);
      } finally {
        setActionsBusy(false);
        if (action !== 'select') {
          view.mergingSession = null;
          drawSendButton();
          if (here === placeKey()) refresh({ pr: false });
        }
      }
    });
  }
  function mainlineChoices(s, bookmarks) {
    const live = !!s.cwd && !s.preview;
    const selected = s.destination || { branch: s.target || s.pendingTarget, bookmark: s.targetBookmark };
    const branches = [], marks = [];
    if (live && s.vcs === 'hg') {
      for (const ref of [...(s.targets || []), ...bookmarks]) {
        const sameFolder = ref.path === selected.path;
        if (ref.bookmark) {
          if (!sameFolder || ref.bookmark !== selected.bookmark) marks.push(ref);
        } else if (!sameFolder || selected.bookmark || ref.branch !== selected.branch) branches.push(ref);
      }
    } else if (live) {
      for (const branch of s.branches || []) if (branch !== selected.branch) branches.push({ branch });
    }
    return { live, selected, branches, marks };
  }

  function isMainline(s) {
    const dest = s.destination;
    return s.branch === s.target && (!dest || (dest.path === s.root && s.bookmark === dest.bookmark));
  }

  function entriesFor(s, here, heading, footer, bookmarks, composer) {
    const act = (action, target, destination) => actionFor(s, here, action, target, destination);
    const { live, selected, branches, marks } = mainlineChoices(s, bookmarks);
    const entries = [];
    const hg = s.vcs === 'hg';
    const duplicates = hg && duplicateHgBookmarks([selected, ...marks]);
    const label = ref => hg ? hgTargetLabel(refLabel, ref, s.mainRoot, s.worktreeBase, duplicates)
      : refLabel(ref.branch);
    const currentName = selected.bookmark || selected.branch;
    heading.replaceChildren(currentName ? label(selected) : live ? none() : fallback(s));
    if (currentName) {
      heading.append(shortcuts(currentName));
      entries.push({ cls: 'no-mainline', title: none(), match: none(), label: none(), disabled: !live,
        run: act('select', '') });
    }
    for (const ref of [...branches, ...marks]) {
      const name = ref.bookmark || ref.branch;
      const group = hg ? (ref.bookmark ? tr('Bookmarks') : tr('Branches')) : '';
      const title = ref.path && ref.path !== s.mainRoot ? ref.path : name;
      entries.push({ title, match: name, label: label(ref), group, copyValue: composer && name,
        run: act('select', ref.branch, hg ? ref : undefined) });
    }
    if (!footer) return entries;
    // Unknown ancestry is not permission to merge into the mainline.
    const intoMain = s.merged === false, fromMain = !!s.incoming, allowAuto = live && !isMainline(s);
    const dest = s.destination;
    const [current, main] = live ? mergeLabels(s) : [s.branch, s.targetBookmark || s.target];
    const incoming = button('merge-from-main');
    direction(incoming, current, '←', main, s.incoming && s.behind);
    incoming.disabled = !fromMain;
    if (live && !fromMain) incoming.title += tr(' (already included)');
    incoming.addEventListener('click', act('merge-from-main', s.target, s.destination));
    const action = button('merge-now');
    direction(action, current, '→', main, !s.merged && s.ahead);
    action.disabled = !intoMain;
    action.addEventListener('click', act('merge', s.target, s.destination));
    if (dest && dest.path !== s.mainRoot) footer.append(el('div', 'sub raw', dest.path));
    if (s.merged && s.ahead > 0) footer.append(el('div', 'sub', tr(
      'History includes return merges. No merge into main needed.')));
    if (s.changes) footer.append(el('div', 'sub', tr('Uncommitted changes')));
    if (intoMain || fromMain) footer.append(el('div', 'sub',
      tr('On conflict, ask AI in this chat to take over.')));
    const hint = tr('AI syncs before work and again before delivery, tests the result, merges and syncs back.');
    footer.append(aiCheckoutOption('merge', tr('AI auto-merge'), hint, s.aiMerge, !allowAuto, async enabled => {
      if (here !== placeKey() || anchor.disabled) throw new Error(tr('Reopen the menu.'));
      setActionsBusy(true);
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
        setActionsBusy(false);
      }
    }));
    const buttons = el('div', 'merge-actions');
    buttons.append(action, incoming);
    footer.append(buttons);
    return entries;
  }
  return { render, update, panelButton };
};
