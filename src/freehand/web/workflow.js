// A project selection here is local to the board. It never replaces the conversation or its draft.
window.freehandWorkflow = (() => {
  const {tr, dateLocale} = freehandI18n;
  const {button} = freehandPanels;
  const board = $('wf-board'), projects = $('wf-projects'), url = '/api/workflow/flows';
  const viewport = el('div', 'wf-viewport'), frame = el('div', 'wf-frame');
  viewport.append(frame);
  const stages = ['prep', 'queued', 'running', 'done'];
  const label = stage => ({pinned: tr('Pinned tasks'), prep: tr('Prep'), queued: tr('Queue'),
    running: tr('Executing'), done: tr('Finished'), stopped: tr('Stopped'),
    archive: tr('Archive'), versions: tr('Versions')})[stage];
  const stopLabel = stop => ({paused: tr('Paused'), interrupted: tr('Interrupted'),
    failed: tr('Execution failed'), restart: tr('Previous run unfinished')
  })[stop.reason];
  const interrupted = () => tr('Processing interrupted. The flow pauses here.');
  const name = r => r.title || tr('New conversation');
  const query = path => `?path=${encodeURIComponent(path)}`;
  let selected = recall('freehand.waterfallSelected', {}), path, lanes = [], expanded = '';
  let stream, request = 0, dragging, detail, projectList;
  const scroll = new Map();
  let fittedWidth, wideCount;
  new ResizeObserver(() => {
    const width = frame.clientWidth;
    if (!width || !lanes.length || !path || width === fittedWidth) return;
    if (columnSizes(width).count !== wideCount) return paint(true);
    fittedWidth = width;
    revealSelected();
    if (expanded === 'versions') connect(frame.querySelector('[data-stage=versions]'));
  }).observe(frame);
  const addFlow = button('icon wf-add', 'Add flow', icon('plus'));
  addFlow.onclick = guard(add);
  const refresh = button('icon', 'Refresh flows', icon('refresh'));
  refresh.onclick = guard(() => load(path, true));
  $('workflow').querySelector('.side-tools').append(refresh);
  const client = crypto.randomUUID();  // Local actions already refresh the board after the response.
  function act(action, data, project = path) {
    const key = `workflow:${data.flow || project}:${data.id || ''}:${action}`;
    return apiWithNotice(`${url}/${action}`, {path: project, client, ...data}, key);
  }
  const select = id => {
    selected = {path, id};
    keep('freehand.waterfallSelected', selected);
  };
  function sync() {
    if (view.drawer === 'flowInfo' && detail.tab === 'taskPanel') freehandTaskPanel.syncInput();
    if ($('workflow').hidden) {
      stream?.abort();
      if (path) ++request;
      path = projectList = null;
      return;
    }
    if (!view.overview || view.overview.projects === projectList) return;
    projectList = view.overview.projects;
    // The organizer can finish in a different conversation, outside the open chat's idle stream.
    for (const lane of lanes) {
      if (lane.organizing && !view.busyIds.has(lane.organizing)) {
        delete lane.organizing;
        refreshCounts([lane]);
      }
    }
    const list = projectList.filter(p => !p.unloaded);
    const current = [path, selected.path, view.cwd].find(p => list.some(item => item.path === p)) || list[0]?.path;
    projects.replaceChildren(...list.map(p => {
      const b = button('wf-project', p.path, icon('folder'), el('bdi', 'raw', p.name));
      b.setAttribute('aria-pressed', String(current === p.path));
      b.onclick = guard(() => load(p.path));
      return b;
    }));
    if (current && path !== current) guard(load)(current);
    if (!current) {
      stream?.abort();
      ++request;
      path = null;
      lanes = [];
      addFlow.remove();
      board.replaceChildren();
    }
  }
  async function load(project, manual = false) {
    stream?.abort();
    const ticket = ++request;
    if (path !== project) {
      path = project;
      expanded = '';
      lanes = [];
      addFlow.remove();
      board.replaceChildren(el('p', 'empty', tr('Loading…')));
      for (const b of projects.children) b.setAttribute('aria-pressed', String(b.title === path));
    }
    if (!project) return;
    // Only an explicit refresh settles finished turns and rechecks the open task's input mode.
    const session = view.state?.workflow_stage && view.state.project === path ? view.session : null;
    let data;
    try {
      data = manual ? await act('refresh', {session}, project) : await api(url + query(project));
    } catch (err) {
      if (ticket !== request) return;
      lanes = [];
      addFlow.remove();
      let message = tr('The request failed.');
      if (err.code === 'flow_layout') message = err.message = tr('Cannot read file: ') + 'conversation-tree.json';
      board.replaceChildren(el('p', 'empty wb-error', message));
      throw err;
    }
    if (ticket !== request) return;
    if (data.state && data.state.id === view.session) {
      setState(data.state);
      refreshTask();
    }
    if (data.flows.length) refresh.before(addFlow);
    else addFlow.remove();
    const changed = applyUpdates(data.flows);
    refreshCounts(manual ? lanes : changed);
    if (expanded === 'versions') await refreshVersions(lanes);
    if (ticket === request && lanes.some(f => f.watching)) {
      stream = new AbortController();
      guard(watch)(stream.signal);
    }
  }
  const refreshVersions = guard(async flows => {
    const heads = Object.fromEntries(flows.map(f => [f.id, f.versions?.history[0]?.node || null]));
    const changes = await act('versions', {heads});
    for (const f of flows) if (changes[f.id]) f.versions = changes[f.id];
    if (expanded === 'versions' && lanes.includes(flows[0]) && Object.keys(changes).length) paint();
  });
  function taskBadge(flow, summary = flow.taskSummary) {
    flow.taskSummary = summary;
    const {count = 0, todo} = summary || {};
    const manager = flow.rows.find(row => row.stage === 'pinned');
    const badge = flow.badge ??= button('wf-todos raw', '');
    // A muted count still opens the flow's panel via the context menu.
    badge.classList.toggle('muted', !manager || !todo);
    badge.classList.toggle('zero', !count);
    badge.textContent = count > 99 ? '99+' : String(count);
    const hint = [tr('Task panel: $1 unfinished', count)];
    if (!todo) hint.push(tr('No tasks to start.'));
    else if (manager) {
      hint.push(`${todo.priority || tr('Not set')} · ${todo.title}`, tr('Add to the draft in “$1”', name(manager)));
    }
    hint.push(tr('Right-click to open the task panel'));
    badge.title = hint.join('\n');
    badge.setAttribute('aria-label', badge.title);
    badge.onclick = manager && todo ? guard(() => draftTask(flow, manager.id)) : null;
    badge.oncontextmenu = event => {
      event.preventDefault();
      showLane(flow, 'taskPanel');
    };
    return badge;
  }
  async function draftTask(flow, sid) {
    // The task may have started in another window since the badge was drawn.
    const from = view.session;
    if (!await refreshCounts([flow]) || from !== view.session || !path || !lanes.includes(flow)) return;
    const todo = flow.taskSummary?.todo;
    if (!todo || flow.rows.find(row => row.stage === 'pinned')?.id !== sid) return;
    return fillTaskDraft(sid, todo);
  }
  async function fillTaskDraft(sid, todo) {
    if (!await open(sid) || view.session !== sid || !view.state?.workflow_pinned || input.disabled) return;
    if (input.value.includes(todo.id)) return input.focus();
    const draft = tr("Please arrange this task:\n\nTitle: $1\nPriority: $2\nTask ID: $3\nTask file: $4\n\n"
      + "Read the task details and user notes, then plan the work in the current workflow.",
      todo.title, todo.priority || tr('Not set'), todo.id, `.tasks/active/${todo.filename}`);
    setInput(input.value ? `${input.value}\n\n${draft}` : draft);
    grow();
    saveDrafts();
  }
  const refreshCounts = guard(async flows => {
    if (!flows.length) return;
    const pending = act('task-counts', {flows: flows.map(f => f.id)});
    for (const f of flows) f.countRequest = pending;
    const counts = await pending;
    for (const f of flows) {
      if (f.countRequest !== pending) continue;
      f.countRequest = null;
      taskBadge(f, counts[f.id] ?? null);
    }
    return true;
  });
  function panelTasksChanged(cwd, summary) {
    const flow = path && lanes.find(f => f.worktree === cwd);
    if (!flow) return;
    if (summary === undefined) return refreshCounts([flow]);
    flow.countRequest = null;
    taskBadge(flow, summary);
  }
  function applyUpdates(flows, live = false) {
    // A peer may add or remove a lane while another one is executing.
    const previous = new Map(lanes.map(f => [f.id, f]));
    const changed = [];
    lanes = flows.map(next => {
      const lane = previous.get(next.id);
      if (!lane) {
        changed.push(next);
        return next;
      }
      if (live && next.problem && next.problem !== lane.problem) toast(`${lane.title}: ${next.problem}`);
      const running = lane.rows.find(r => r.stage === 'running');
      if (running && !next.rows.some(r => r.id === running.id && r.stage === 'running')) changed.push(lane);
      return Object.assign(lane, next);
    });
    paint();
    return changed;
  }
  async function watch(signal) {
    try {
      const response = await fetch(url + '/events' + query(path), {headers: window.freehandAuthHeaders(), signal});
      if (!response.ok) return readResponse(response);
      let buffer = '';
      for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
        if (signal.aborted) break;
        const lines = (buffer + chunk).split('\n');
        buffer = lines.pop();
        for (const line of lines) if (line) {
          const changed = applyUpdates(JSON.parse(line).flows, true);
          refreshCounts(changed);
          if (expanded === 'versions' && changed.length) await refreshVersions(changed);
        }
      }
    } catch (err) { if (!signal.aborted) throw err; }
  }
  async function change(action, data) {
    const current = path;
    await act(action, data);
    if (current === path) await load(current);
  }
  const open = guard(id => {
    const show = () => {
      if (view.drawer === 'emptyNode' || view.drawer === 'flowInfo') closeDrawer();
      if (path) { select(id); paint(true); }
      return view.session === id || openSession(id);
    };
    return view.session !== id || view.drawer === 'flowInfo' ? freehandTaskPanel.leave(show) : show();
  });
  function menu(b, items) {
    b.oncontextmenu = event => {
      event.preventDefault();
      popMenu(b, items(), 'wf-menu', event);
    };
  }
  async function add() {
    const project = path, data = await act('options', {});
    const choices = data.worktrees.flatMap(w => {
      const title = `${baseName(w.path)} / ${w.branch || 'HEAD'}`;
      const existing = lanes.some(f => f.worktree === w.path);
      const register = {label: `${tr('Add existing')} · ${title}`, detail: w.path, value: {w}};
      const create = {label: `${tr('Branch from')} · ${title}`, detail: w.path, value: {w, create: true}};
      return existing ? [create] : [register, create];
    });
    const choice = await choose(tr('Add flow'), '', choices);
    if (!choice) return;
    const {w} = choice;
    const create = async fields => {
      const result = await act('add', {source: w.path, identity: w.identity, node: w.node, ...fields}, project);
      await loadOverview();
      if (path === project) { select(result.id); await load(project); }
    };
    if (!choice.create) return create({});
    await freehandWorktreeForm({tr, button, source: {...w, worktrees: data.worktrees}, hg: data.vcs === 'hg', create});
  }
  async function remove(project, flow, title) {
    const check = el('input'), extra = el('div', 'wf-delete'), wrap = el('label');
    check.type = 'checkbox';
    const preview = await act('preview', {flow}, project);
    check.disabled = !preview.confirmation;
    wrap.append(check, ' ', tr('Also delete worktree'));
    extra.append(wrap);
    if (preview.path) extra.append(el('p', 'raw', preview.path));
    if (preview.reason) extra.append(el('p', 'wb-error', preview.reason));
    if (!await confirmDialog(tr('Delete flow?'), `${title} · ` + tr('Children move up one level.'),
      tr('Delete'), {danger: true, extra})) return;
    await act('delete', {flow, confirmation: check.checked ? preview.confirmation : null}, project);
    if (view.projectView?.nodeId === flow) clearSession();
    if (detail?.id === flow && view.drawer === 'flowInfo') closeDrawer();
    await loadOverview();
    if (path === project) await load(path);
  }
  function plus(f) {
    const create = guard(async (merge = false) => {
      const {id} = await act('create', {flow: f.id, merge});
      await loadOverview();
      await load(path);
      await open(id);
    });
    const b = button('wf-plus', tr('New conversation') + ` · ${f.title}`, icon('plus'));
    b.onclick = () => create();
    menu(b, () => [[tr('New merge conversation'), () => create(true)]]);
    return b;
  }
  // Only the queue runs bottom-up. Keep screen order local to this render, never reverse the server snapshot.
  function laneView(flow) {
    const byStage = {pinned: [], archive: flow.archived};
    for (const stage of stages) byStage[stage] = [];
    let wide = selected.id === flow.id || (!!expanded && flow.archived.some(row => row.id === selected.id));
    for (const row of flow.rows) {
      byStage[row.stage === 'stopped' ? 'running' : row.stage].push(row);
      if (row.id === selected.id) wide = true;
    }
    byStage.queued.reverse();
    return {flow, byStage, wide};
  }
  function move(flow, id, stage, anchor, belowAnchor) {
    const after = stage === 'queued' && anchor ? !belowAnchor : belowAnchor;
    return change('move', {flow, id, stage, anchor, after});
  }
  function tasksChanged({id, project, client: sender}) {
    if (id === view.session) refreshTask();
    else if (!id && sender !== client && project === view.state?.project) {
      document.querySelector('.wf-task')?.dispatchEvent(new Event('refresh'));
    }
    if (project !== path || sender === client) return;
    if (!id && lanes.some(f => f.watching)) return;  // The running board already has a stream.
    return load(path);
  }
  addEventListener('focus', guard(() => {
    if (path) return load(path);
  }));
  function conversationMenu(f, row, list) {
    const {id, stage} = row;
    const items = [[tr('Open'), () => open(id)]];
    if (expanded && stage !== 'pinned') return items;
    if (stage === 'prep' || stage === 'pinned') {
      const pinned = stage === 'pinned';
      items.push([pinned ? tr('Unpin') : tr('Pin'), guard(async () => {
        await change(pinned ? 'unpin' : 'pin', {flow: f.id, id});
        refreshTask();
      })]);
    }
    if (stage !== 'running' && stage !== 'pinned') {
      const jump = target => guard(() => move(f.id, id, target));
      if (stage !== 'queued') items.push([stage === 'prep' ? tr('Queue for execution')
        : tr('Requeue'), jump('queued')]);
      if (stage !== 'prep') items.push([stage === 'queued' ? tr('Cancel queue')
        : tr('Back to prep'), jump('prep')]);
      if (stage !== 'done') items.push([tr('Mark done'), jump('done')]);
      const i = list.indexOf(row);
      const shift = at => !list[at] || i === at ? null : guard(() => move(f.id, id, stage, list[at].id, i < at));
      const top = stage === 'queued' ? tr('Move to back of queue') : tr('Move to first');
      const bottom = stage === 'queued' ? tr('Move to front of queue') : tr('Move to bottom');
      items.push('-', [top, shift(0)], [tr('Move up'), shift(i - 1)],
        [tr('Move down'), shift(i + 1)], [bottom, shift(list.length - 1)]);
    }
    if (stage !== 'running') items.push('-', [tr('Archive'), () => flagSession(id, 'archived', true)]);
    items.push([tr('Rename'), () => renameSession(id, row.title)],
      [tr('Delete'), () => deleteSession(id, row.title), 'danger']);
    return items;
  }
  function drag(b, row, flow) {
    b.draggable = true;
    b.ondragstart = e => {
      dragging = {row, flow};
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('application/x-freehand-workflow', row.id);
    };
    b.ondragend = () => { dragging = null; clearTarget(); };
  }
  function clearTarget() {
    board.querySelectorAll('.wf-over,.wf-before,.wf-after').forEach(n =>
      n.classList.remove('wf-over', 'wf-before', 'wf-after'));
  }
  function drop(box, stage, flow) {
    if (stage === 'running' || stage === 'pinned') return;
    const destination = e => {
      if (!dragging || (expanded && (dragging.row.stage !== 'archive' || stage !== 'prep'))) return;
      const {row, flow: from} = dragging;
      if (stage !== 'archive' && from !== flow) return;
      const target = e.target.closest('.wf-dot');
      const anchor = stage === row.stage && target?.dataset.id;
      if (anchor === row.id) return;
      e.preventDefault();
      if (!anchor) return {row};
      const rect = target.getBoundingClientRect();
      return {row, target, anchor, after: e.clientY > rect.top + rect.height / 2};
    };
    box.ondragover = e => {
      const dest = destination(e);
      clearTarget();
      if (!dest) return;
      if (dest.anchor) dest.target.classList.add(dest.after ? 'wf-after' : 'wf-before');
      else box.classList.add('wf-over');
    };
    box.ondragleave = clearTarget;
    box.ondrop = guard(async e => {
      const dest = destination(e);
      clearTarget();
      dragging = null;
      if (!dest) return;
      const {row, anchor, after} = dest;
      if (stage === 'archive') return flagSession(row.id, 'archived', true);
      if (row.stage === 'archive') {
        await act('move', {flow, id: row.id, stage});
        return flagSession(row.id, 'archived', false);
      }
      if (stage !== row.stage || anchor) await move(flow, row.id, stage, anchor, after);
    });
  }
  function circle(f, row, wide, list) {
    const title = name(row), face = el('span', wide ? 'wf-pill' : 'raw');
    if (row.stage === 'pinned' && wide) face.append(icon('pin'));
    face.append(wide ? el('bdi', 'raw', title) : Array.from(title)[0]);
    const stop = row.stop;
    const waiting = row.waiting && tr('Waiting for the current conversation to finish');
    const hint = [title, waiting, row.blocked && interrupted(), stop && stopLabel(stop), stop?.detail]
      .filter(Boolean).join('\n');
    const b = button(`wf-dot ${row.stage} raw`, hint, face);
    if (waiting || row.blocked || stop) {
      const glyph = waiting ? 'hourglass' : {paused: 'pause', restart: 'refresh'}[stop?.reason] ?? 'exclamation';
      const badge = icon(glyph);
      badge.classList.add(waiting ? 'wf-wait' : 'wf-stop');
      b.append(badge);
    }
    b.dataset.id = row.id;
    b.setAttribute('aria-pressed', String(selected.id === row.id));
    b.onclick = () => open(row.id);
    menu(b, () => conversationMenu(f, row, list));
    if (row.stage !== 'running' && row.stage !== 'pinned') drag(b, row, f.id);
    return b;
  }
  function drawVersions(cell, versions, timeline, wide) {
    if (versions?.error) {
      const warning = el('span', 'wb-error', '⚠');
      warning.title = versions.error;
      cell.append(warning);
    }
    for (const c of versions?.history || []) {
      const pin = button('wf-pin', '');
      const subject = c.message.split('\n')[0];
      pin.setAttribute('aria-label', `${c.node.slice(0, 7)}  ${subject}`);
      if (wide) pin.append(el('span', 'wf-ref raw', subject));
      pin.dataset.node = c.node;
      if (c.parents[1]) pin.dataset.merge = c.parents[1];
      const card = el('div', 'wf-commit raw');
      card.popover = 'auto';
      card.tabIndex = -1;
      pin.popoverTargetElement = card;
      card.onbeforetoggle = event => {
        if (event.newState === 'closed') return card.replaceChildren();
        const meta = el('div', 'wf-commit-meta');
        const date = new Date(c.time * 1000).toLocaleString(dateLocale());
        meta.append(el('code', '', c.node.slice(0, 12)), ` · ${c.author}`, el('div', '', date));
        card.append(el('div', 'wf-commit-text', c.message), meta);
      };
      cell.append(pin, card);
      timeline.push({pin, time: c.time});
    }
  }
  function connect(area) {
    if (!area?.isConnected) return;
    area.querySelector(':scope > svg')?.remove();
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', area.scrollWidth);
    svg.setAttribute('height', area.scrollHeight);
    const nodes = [...area.querySelectorAll('[data-node]')];
    const parent = area.getBoundingClientRect();
    const position = b => {
      const rect = b.getBoundingClientRect();
      return [rect.left - parent.left + rect.width / 2, rect.top - parent.top + rect.height / 2];
    };
    for (const b of area.querySelectorAll('[data-merge]')) {
      const cell = b.closest('.wf-cell');
      const source = nodes.find(other => other.dataset.node === b.dataset.merge && other.closest('.wf-cell') !== cell);
      if (!source) continue;
      const [x, y] = position(b), [u, v] = position(source), line = document.createElementNS(ns, 'path');
      line.setAttribute('d', `M${x} ${y} C${x} ${v},${u} ${y},${u} ${v}`);
      svg.append(line);
    }
    if (svg.childElementCount) area.append(svg);
  }
  function section(stage, withLabel) {
    const area = el('div', 'wf-area');
    area.dataset.stage = stage;
    if (withLabel) area.append(el('span', 'wf-label', label(stage)));
    return area;
  }
  function stageCell({flow: f, byStage, wide}, stage, timeline) {
    const cell = el('div', 'wf-cell');
    cell.dataset.flow = f.id;
    if (stage === 'versions') {
      drawVersions(cell, f.versions, timeline, wide);
      return cell;
    }
    const items = byStage[stage];
    if (expanded && stage !== 'archive' && stage !== 'pinned') {
      const count = button('wf-count', label(stage), String(items.length));
      count.disabled = !items.length;
      const choices = () => items.map(r => [tr('Open') + ' · ' + name(r), () => open(r.id)]);
      count.onclick = () => popMenu(count, choices());
      menu(count, choices);
      cell.append(count);
    } else {
      for (const row of items) {
        const item = el('div', 'wf-item');
        item.append(circle(f, row, wide, items));
        cell.append(item);
      }
    }
    drop(cell, stage, f.id);
    return cell;
  }
  function columns(views) {
    const body = el('div', 'wf-grid wf-columns');
    views.forEach((lane, i) => {
      const column = el('div', 'wf-column');
      const before = el('div', 'wf-stack'), after = el('div', 'wf-stack');
      const area = stage => {
        const node = section(stage, i === 0);
        node.append(stageCell(lane, stage));
        return node;
      };
      if (lane.byStage.pinned.length) before.append(area('pinned'));
      before.append(area('prep'), area('queued'));
      after.append(area('running'), area('done'));
      column.append(before, after);
      body.append(column);
    });
    return body;
  }
  function summaries(views) {
    const pinned = views.some(v => v.byStage.pinned.length) ? ['pinned'] : [];
    return [...pinned, ...stages, expanded].map(stage => {
      const area = section(stage, true), timeline = [];
      area.classList.add('wf-grid');
      for (const lane of views) area.append(stageCell(lane, stage, timeline));
      if (stage === 'versions') {
        // Stable ties keep lane and history order, even for the same commit in multiple worktrees.
        timeline.sort((a, b) => b.time - a.time).forEach(({pin}, i) => { pin.style.gridRow = i + 1; });
        area.onkeydown = event => {
          if (event.key === 'Escape' && area.querySelector(':popover-open')) event.stopPropagation();
        };
      }
      return area;
    });
  }
  function laneControls({flow: f, wide}) {
    const controls = el('div', wide ? 'wf-controls wf-wide' : 'wf-controls');
    const title = f.active ? tr('Pause') : f.held ? tr('Continue') : tr('Start');
    const run = button('wf-control' + (f.held ? ' held' : ''), f.problem ? `${title}\n${f.problem}` : title,
      f.active ? '⏸' : f.problem ? '⚠' : icon('play'));
    run.onclick = guard(async () => {
      run.disabled = true;
      const project = path;
      try { await act(f.active ? 'pause' : 'start', {flow: f.id}); }
      finally {
        run.disabled = false;
        if (path === project) await load(project);
      }
    });
    const hint = `${tr('Worktree')}: ${f.worktree}\n${tr('Branch')}: ${f.branch || 'HEAD'}`;
    const b = button('wf-lane', hint, el('bdi', 'raw', baseName(f.worktree)));
    if (wide) b.prepend(icon('treeFlow'));
    b.dataset.flow = f.id;
    b.setAttribute('aria-pressed', String(f.id === selected.id));
    b.onclick = () => showLane(f, 'flowInfo');
    menu(b, () => [[tr('Delete flow'), guard(() => remove(path, f.id, f.title)), 'danger']]);
    controls.append(run, b);
    return controls;
  }
  function columnSizes(width) {
    const style = getComputedStyle(board);
    const px = name => parseFloat(style.getPropertyValue(`--wf-${name}`));
    const narrow = px('narrow-width'), wide = px('wide-width');
    const base = px('label-width') + narrow * lanes.length, step = wide - narrow;
    const count = Math.max(0, Math.min(lanes.length, Math.floor((width - base) / step)));
    return {count, base, step};
  }
  function fitColumns(track, views) {
    fittedWidth = frame.clientWidth;
    const {count, base, step} = columnSizes(fittedWidth);
    wideCount = count;
    // Reserve the selected flow first, even when this requires horizontal scrolling.
    const selectedLane = views.find(lane => lane.wide);
    let remaining = count - (selectedLane ? 1 : 0);
    const widths = views.map(lane => {
      if (!lane.wide && remaining > 0) {
        lane.wide = true;
        remaining--;
      }
      return `calc(var(--wf-${lane.wide ? 'wide' : 'narrow'}-width) + var(--wf-extra))`;
    });
    const used = base + step * Math.max(count, selectedLane ? 1 : 0);
    track.style.setProperty('--wf-extra', `max(0px, (100cqw - ${used}px) / ${views.length})`);
    track.style.setProperty('--wf-cols', widths.join(' '));
  }
  function revealSelected() {
    if (wideCount) return;
    frame.querySelector('.wf-controls.wf-wide')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }
  function laneFooter(views) {
    const bottom = el('div', 'wf-grid wf-bottom');
    bottom.append(el('span'));
    for (const lane of views) bottom.append(laneControls(lane));
    const footer = el('div', 'wf-footer');
    const count = lanes.reduce((total, f) => total + f.archived.length, 0);
    const archive = expanded === 'archive' ? tr('Collapse archive') : tr('Expand archive');
    const versions = expanded === 'versions' ? tr('Collapse versions') : tr('Expand versions');
    for (const [stage, title] of [['archive', `${archive} ${count}`], ['versions', versions]]) {
      const toggle = button(`wf-toggle wf-${stage}`, title);
      if (stage === 'archive') toggle.innerHTML = glyph('archive');
      else toggle.append(icon('branch'));
      toggle.setAttribute('aria-expanded', String(expanded === stage));
      toggle.onclick = guard(async () => {
        expanded = expanded === stage ? '' : stage;
        paint();
        if (expanded === 'versions') await refreshVersions(lanes);
      });
      if (stage === 'archive') drop(toggle, stage);
      footer.append(toggle);
    }
    footer.append(bottom);
    return footer;
  }
  function boardTrack() {
    const track = el('div', 'wf-track');
    if (!lanes.length) {
      const empty = button('wf-empty', '', icon('plus'), tr('Add first flow'));
      empty.onclick = guard(add);
      track.append(empty);
      return track;
    }
    const views = lanes.map(laneView);
    fitColumns(track, views);
    const top = el('div', 'wf-grid wf-top');
    top.append(el('span'));
    for (const lane of views) {
      const header = el('div', lane.wide ? 'wf-top-cell wf-wide' : 'wf-top-cell');
      const f = lane.flow;
      header.append(plus(f), taskBadge(f));
      top.append(header);
    }
    track.append(top);
    if (expanded) track.append(...summaries(views));
    else track.append(columns(views));
    track.append(laneFooter(views));
    return track;
  }
  // Keep the pressed task in the DOM through the click following pointerup, as in the conversation tree.
  let pressed = null, deferred = false;
  board.addEventListener('pointerdown', e => {
    if (e.isPrimary && e.button === 0 && e.target.closest('.wf-dot')) pressed = e.pointerId;
  });
  function release(e) {
    if (pressed === null || (e.pointerId != null && pressed !== e.pointerId)) return;
    pressed = null;
    if (deferred) {
      deferred = false;
      setTimeout(() => { if (viewport.isConnected) paint(); }, 0);
    }
  }
  addEventListener('pointerup', release, true);
  addEventListener('pointercancel', release, true);
  addEventListener('blur', release);
  board.addEventListener('dragstart', release);
  function paint(reveal = false) {
    if (!path) return;
    if (pressed !== null) { deferred = true; return; }
    if (detail?.path === path && detail.body.isConnected) {
      const lane = lanes.find(f => f.id === detail.id);
      if (lane && detail.tab === 'taskPanel') detail.body.updateFlow?.(lane);
      else if (lane && detail.toggle) describe(detail.body, lane, lanes);
    }
    const state = scroll.get(path) || {};
    scroll.set(path, state);
    if (!viewport.isConnected) board.replaceChildren(viewport);
    const track = boardTrack();
    frame.replaceChildren(track);
    const position = expanded || 'top';
    viewport.onscroll = () => {
      state.left = viewport.scrollLeft;
      state[position] = viewport.scrollTop;
    };
    viewport.scrollLeft = state.left || 0;
    viewport.scrollTop = state[position] || 0;
    if (reveal) revealSelected();
    if (expanded === 'versions') requestAnimationFrame(() => connect(track.querySelector('[data-stage=versions]')));
  }
  function refreshTask(event = 'refresh') {
    document.querySelectorAll('.wf-task, .wf-composer').forEach(node => node.dispatchEvent(new Event(event)));
  }
  addEventListener('freehand-language', () => {
    if (viewport.isConnected) paint();
    refreshTask('freehand-language');
  });
  // The composer and drawer can mount independently, even while the previous write is in flight.
  const edits = new Map();
  function syncComposer() {
    for (const [id, edit] of edits) {
      if (id !== view.session && !edit.saving && !edit.timer) edits.delete(id);
    }
    const st = view.state, current = document.querySelector('.wf-composer');
    const sid = st?.workflow_stage === 'prep' && !st.archived && log.querySelector('.welcome') ? st.id : null;
    if (current && current.dataset.sid !== sid) current.remove();
    if (!sid || current?.dataset.sid === sid) return;
    const body = el('div', 'wf-composer');
    body.dataset.sid = sid;
    body.hidden = true;
    $('dock').append(body);
    guard(taskPanel)(body, sid, true);
  }
  addEventListener('freehand-state', syncComposer);
  // A task owns auto-commit; the same flow switch can appear in either drawer.
  const optionWrites = new Map();
  let optionRevision = 0;
  function showOption(owner, target) {
    const {control, data, key} = target;
    const pending = optionWrites.get(owner);
    // Refreshes and drawer switches can replace both the control and the displayed snapshot.
    if (pending) pending.target = target;
    control.setAttribute('aria-checked', String(pending?.enabled ?? (data[key] === true)));
    control.disabled = !!pending || data.stage === 'running';
  }
  async function saveOption(owner, target, enabled, write) {
    const pending = {enabled, target};
    optionWrites.set(owner, pending);
    showOption(owner, target);
    try {
      await write(enabled);
      const {data, key} = pending.target;
      data[key] = enabled;
      optionRevision++;
    } finally {
      optionWrites.delete(owner);
      showOption(owner, pending.target);
    }
  }
  async function setFlowWorktree(project, flow, enabled) {
    await act('ai-worktree', {flow, enabled}, project);
    const lane = path === project && lanes.find(item => item.id === flow);
    if (lane) lane.aiWorktree = enabled;
  }
  async function taskPanel(body, sid, inline = false) {
    const project = view.state.project;
    const fields = el('dl', 'project-info'), text = el('textarea', inline ? 'raw' : 'wf-message raw');
    if (inline) text.rows = 3;
    const title = el('span'), status = el('small', 'wf-save');
    status.setAttribute('role', 'status');
    const heading = el('div', 'wf-heading'), commit = el('div', 'wf-heading wf-auto-commit');
    const worktree = el('div', 'wf-heading wf-auto-worktree');
    heading.append(title, status);
    const edit = edits.get(sid) || {version: 0};
    edits.set(sid, edit);
    let data, seq = 0;
    function display() {
      if (edit.value !== undefined && text.value !== edit.value) text.value = edit.value;
      status.textContent = edit.status || '';
    }
    function report(message) {
      edit.status = message;
      if (view.session === sid) refreshTask('message');
      else if (!edit.saving && !edit.timer) edits.delete(sid);
    }
    const field = (key, value, cls = '') => fields.append(el('dt', '', key), el('dd', 'raw ' + cls, value));
    async function update() {
      const ticket = ++seq, version = edit.version, revision = optionRevision;
      const next = await api(`/api/sessions/${sid}/flow`);
      if (ticket !== seq || !body.isConnected || view.session !== sid) return;
      // A response started before the save can still carry a new stage or queue position.
      if (!inline && revision !== optionRevision) return update();
      data = next;
      text.readOnly = data.stage === 'pinned';
      if (!edit.dirty && !edit.saving && edit.version === version && edit.saved !== data.run) {
        edit.value = edit.saved = data.run;
        report('');
      } else display();
      if (inline) body.hidden = data.stage !== 'prep';
      render();
    }
    // Relabel the last snapshot without refetching the task or replacing an unsaved message.
    function render() {
      title.textContent = tr('Execution message');
      text.setAttribute('aria-label', title.textContent);
      if (inline || !data) return;
      fields.replaceChildren();
      field(tr('Flow'), data.title);
      field(tr('Stage'), data.stop ? stopLabel(data.stop) : label(data.stage), data.stage);
      if (data.stop?.detail) field(tr('Reason'), data.stop.detail, 'stopped');
      if (data.blocked) field(tr('Status'), data.held && data.position === 1
        ? tr('Get a reply here before continuing.')
        : interrupted(), 'blocked');
      if (data.position) field(tr('Queue position'), tr('#$1', data.position));
      if (data.queued_at) field(tr('Queued at'), new Date(data.queued_at * 1000).toLocaleString(dateLocale()));
      body.toggleAttribute('data-pinned', text.readOnly);
      if (text.readOnly) field(tr('Purpose'), tr('Manual chat only; not queued.'));
      else {
        option(commit, sid, 'auto_commit', tr('AI auto-commit'), enabled =>
          act('edit', {id: sid, flow: data.flow, auto_commit: enabled}, project));
        option(worktree, data.flow, 'aiWorktree', tr('AI development in a separate worktree'), enabled =>
          setFlowWorktree(project, data.flow, enabled));
        worktree.title = tr('Applies to all tasks in this flow.');
      }
    }
    function option(row, owner, key, name, saveValue) {
      const control = toggle(data[key], guard(enabled => saveOption(owner, target, enabled, saveValue)), name);
      const target = {control, data, key};
      showOption(owner, target);
      row.replaceChildren(el('span', '', name), control);
    }
    async function save() {
      clearTimeout(edit.timer);
      edit.timer = null;
      if (edit.saving || !edit.dirty || text.readOnly) return;
      const run = edit.value.trim();
      if (!run) return report(tr('Enter a message'));
      edit.saving = true;
      report(tr('Saving…'));
      try {
        await act('edit', {id: sid, flow: data.flow, run}, project);
      } catch (err) {
        edit.saving = false;
        const message = tr('Not saved: ') + tr(err.message);
        report(message);
        if (!body.isConnected || view.session !== sid) toast(message);
        return;
      }
      edit.saving = false;
      edit.version++;
      edit.saved = run;
      edit.dirty = edit.value.trim() !== run;
      if (edit.dirty) return save();
      report(tr('Saved'));
    }
    text.oninput = () => {
      edit.value = text.value;
      edit.dirty = edit.saving || edit.value.trim() !== edit.saved;
      clearTimeout(edit.timer);
      edit.timer = edit.dirty ? setTimeout(save, 400) : null;
      report(edit.dirty ? tr('Unsaved') : '');
    };
    text.onblur = save;
    if (!inline) body.classList.add('wf-task');
    body.addEventListener('message', display);
    body.addEventListener('refresh', guard(update));
    body.addEventListener('freehand-language', render);
    await update();
    if (inline) body.replaceChildren(heading, text);
    else body.replaceChildren(fields, commit, worktree, heading, text);
  }
  function describe(body, f, all) {
    const main = all.find(lane => lane.worktree === detail.path);
    const details = el('dl', 'project-info');
    const field = (key, value) => details.append(el('dt', '', key), el('dd', 'raw', value || '—'));
    field(tr('Worktree'), f.worktree);
    field(tr('Branch'), f.branch);
    field(tr('Mainline'), main?.branch);
    if (f.problem) field(tr('Flow stopped'), f.problem);
    body.replaceChildren(el('h2', 'raw', f.title), details);
    detail.option = {control: detail.toggle, data: f, key: 'aiWorktree'};
    showOption(f.id, detail.option);
  }
  function showLane(flow, tab) {
    return freehandTaskPanel.leave(() => {
      select(flow.id);
      paint(true);
      return info(path, flow.id, lanes, tab);
    });
  }
  function showTab(tab) {
    const {path: project, id} = detail;
    if (tab === detail.tab) return;
    return freehandTaskPanel.leave(() => info(project, id, path === project ? lanes : null, tab));
  }
  async function info(project, id, all, tab = 'flowInfo') {
    const tasks = tab === 'taskPanel';
    const panel = el('div', tasks ? 'workbench' : 'workbench project-panel wf-info');
    const body = tasks ? panel : el('div');
    if (tasks) body.dataset.section = 'taskPanel';
    else panel.append(body);
    detail = {path: project, id, body, tab};
    openDrawer('flowInfo', tasks ? tr('Task panel') : tr('Flow info'), [], [panel]);
    try {
      const data = all || (await api(url + query(project))).flows;
      if (detail.body !== body || !body.isConnected) return;
      const f = data.find(lane => lane.id === id);
      if (!f) return;
      if (tasks) return await freehandTaskPanel.open(body, null, {project, flow: f});
      // Board updates replace only the summary, not an active memory editor.
      const section = el('section', 'bot-panel wf-auto-worktree'), head = el('div', 'project-heading');
      const title = tr('AI development in a separate worktree');
      const toggle = detail.toggle = freehandBotPanel.modeSwitch(title, false, false);
      head.append(el('h3', '', title), toggle);
      section.append(head, el('div', 'bot-hint',
        tr('During execution, AI commits in a temporary worktree and merges back, even if task auto-commit is off.')));
      describe(body, f, data);
      toggle.onclick = guard(async () => {
        const enabled = toggle.getAttribute('aria-checked') !== 'true';
        await saveOption(id, detail.option, enabled, value => setFlowWorktree(project, id, value));
      });
      panel.append(section);
      await freehandBotPanel.flush(id);
      const memory = await act('memory', {flow: id, action: 'get'}, project);
      if (detail.body === body && panel.isConnected) freehandBotPanel.sharedMemory(panel, project, memory, id);
    } catch (err) { if (body.isConnected) toast(err.message); }
  }
  return {client, sync, info, remove, taskPanel, refreshTask, tasksChanged, panelTasksChanged,
    selectedTab: () => detail.tab, showTab, fillTaskDraft};
})();
