// A project selection here is local to the board. It never replaces the conversation or its draft.
window.freehandWaterfall = (() => {
  const tr = (en, zh) => document.documentElement.lang === 'zh-CN' ? zh : en;
  const {button} = freehandPanels;
  const board = $('wf-board'), projects = $('wf-projects'), url = '/api/waterfall/flows';
  const stages = ['prep', 'queued', 'running', 'done'];
  const label = stage => ({prep: tr('Prep', '准备'), queued: tr('Queue', '排队'), running: tr('Run', '执行中'),
    done: tr('Done', '结束'), stopped: tr('Stopped', '已停止')})[stage];
  const group = stage => stage === 'stopped' ? 'running' : stage;
  const rows = (flow, stage) => flow.rows.filter(r => group(r.stage) === stage);
  const name = r => r.title || tr('New conversation', '新对话');
  const query = path => `?path=${encodeURIComponent(path)}`;
  let selected = recall('freehand.waterfallSelected', {}), path, lanes = [], archived = [], expanded = false;
  let stream, request = 0, dragging, detail, projectList;
  const scroll = new Map();
  const refresh = button('icon', tr('Refresh flows', '刷新流'), icon('refresh'));
  refresh.onclick = guard(() => load(path));
  $('waterfall').querySelector('.side-tools').append(refresh);
  const act = (action, data, project = path) => api(`${url}/${action}`, {path: project, ...data});
  const select = id => {
    selected = {path, id};
    keep('freehand.waterfallSelected', selected);
  };
  function sync() {
    if ($('waterfall').hidden) {
      stream?.abort();
      if (path) ++request;
      path = projectList = null;
      return;
    }
    const list = view.overview?.projects;
    if (!list || list === projectList) return;
    projectList = list;
    const current = [path, selected.path, view.cwd].find(p => list.some(item => item.path === p)) || list[0]?.path;
    projects.replaceChildren(...list.map(p => {
      const b = button('wf-project raw', p.path, p.name);
      b.setAttribute('aria-pressed', String(current === p.path));
      b.onclick = guard(() => load(p.path));
      return b;
    }));
    if (current && path !== current) guard(load)(current);
    if (!current) board.replaceChildren();
  }
  async function load(project) {
    stream?.abort();
    const ticket = ++request;
    if (path !== project) {
      path = project;
      expanded = false;
      lanes = archived = [];
      board.replaceChildren(el('p', 'empty', tr('Loading…', '加载中…')));
      for (const b of projects.children) b.setAttribute('aria-pressed', String(b.title === path));
    }
    if (!project) return;
    const [data, archive] = await Promise.all([api(url + query(path)), api('/api/archived' + query(path))]);
    if (ticket !== request) return;
    lanes = data.flows;
    archived = archive.hits;
    paint();
    if (lanes.some(f => f.active)) {
      stream = new AbortController();
      guard(watch)(stream.signal);
    }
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
          const update = JSON.parse(line).flows;
          for (const f of lanes) Object.assign(f, update.find(item => item.id === f.id));
          paint();
        }
      }
    } catch (err) { if (!signal.aborted) throw err; }
  }
  async function change(action, data) {
    const current = path;
    await act(action, data);
    if (current === path) await load(current);
  }
  const open = guard(async id => {
    if (view.drawer === 'emptyNode') closeDrawer();
    if (path) { select(id); paint(); }
    if (view.session !== id) await openSession(id);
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
      const register = {label: `${tr('Add existing', '添加已有工作树')} · ${title}`, detail: w.path, value: {w}};
      const create = {label: `${tr('Branch from', '从此处新建')} · ${title}`, detail: w.path, value: {w, create: true}};
      return existing ? [create] : [register, create];
    });
    const choice = await choose(tr('Add flow', '新增流'), '', choices);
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
    wrap.append(check, tr(' Also delete worktree', ' 同时删除工作树'));
    extra.append(wrap);
    if (preview.path) extra.append(el('p', 'raw', preview.path));
    if (preview.reason) extra.append(el('p', 'wb-error', preview.reason));
    if (!await confirmDialog(tr('Delete flow?', '删除流？'), `${title} · ` + tr('Children move up one level.',
      '子对话将上移一级。'), tr('Delete', '删除'), {danger: true, extra})) return;
    await act('delete', {flow, confirmation: check.checked ? preview.confirmation : null}, project);
    if (view.projectView?.nodeId === flow) clearSession();
    if (detail?.id === flow && view.drawer === 'emptyNode') closeDrawer();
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
    const b = button('wf-plus', tr('New conversation', '新建对话') + ` · ${f.title}`, icon('plus'));
    b.onclick = () => create();
    menu(b, () => [[tr('New merge conversation', '新建合并对话'), () => create(true)]]);
    return b;
  }
  function edit(row, flow) {
    return openDialog((box, done) => {
      const text = el('textarea', 'wf-message'), actions = el('div', 'row');
      text.value = row.run;
      const save = button('btn ink', '', tr('Save', '保存')), cancel = button('btn', '', tr('Cancel', '取消'));
      cancel.onclick = () => done(null);
      save.onclick = guard(async () => {
        if (!text.value.trim()) return text.focus();
        await change('edit', {id: row.id, flow, run: text.value});
        done(null);
      });
      actions.append(cancel, save);
      box.append(el('h2', '', tr('Edit execution message', '编辑执行消息')), text, actions);
      text.focus();
    });
  }
  const move = (flow, id, stage, anchor, after) => change('move', {flow, id, stage, anchor, after});
  async function archive(id, on) {
    await flagSession(id, 'archived', on);
    await load(path);
  }
  function conversationMenu(f, row) {
    const {id, stage} = row;
    const items = [[tr('Open', '打开'), () => open(id)]];
    if (expanded) return items;
    if (stage !== 'running') {
      const jump = target => guard(() => move(f.id, id, target));
      if (stage !== 'queued') items.push([stage === 'prep' ? tr('Queue for execution', '排队执行')
        : tr('Requeue', '重新排队'), jump('queued')]);
      if (stage !== 'prep') items.push([stage === 'queued' ? tr('Cancel queue', '取消排队')
        : tr('Back to prep', '回到准备'), jump('prep')]);
      items.push([tr('Edit execution message', '编辑执行消息'), () => edit(row, f.id)]);
      if (stage !== 'done') items.push([tr('Mark done', '跳到结束'), jump('done')]);
      const list = rows(f, group(stage)), i = list.indexOf(row);
      const shift = at => !list[at] || i === at ? null : guard(() => move(f.id, id, stage, list[at].id, i < at));
      items.push('-', [tr('Move to top', '置顶'), shift(0)], [tr('Move up', '上移'), shift(i - 1)],
        [tr('Move down', '下移'), shift(i + 1)], [tr('Move to bottom', '置底'), shift(list.length - 1)],
        '-', [tr('Archive', '归档'), guard(() => archive(id, true))]);
    }
    const thenUpdate = fn => guard(async () => { await fn(id, row.title); await load(path); });
    items.push([tr('Rename', '重命名'), thenUpdate(renameSession)],
      [tr('Delete', '删除'), thenUpdate(deleteSession), 'danger']);
    return items;
  }
  function drag(b, row, flow) {
    b.draggable = true;
    b.ondragstart = e => {
      dragging = {row, flow};
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('application/x-freehand-waterfall', row.id);
    };
    b.ondragend = () => { dragging = null; clearTarget(); };
  }
  function clearTarget() {
    board.querySelectorAll('.wf-over,.wf-before,.wf-after').forEach(n =>
      n.classList.remove('wf-over', 'wf-before', 'wf-after'));
  }
  function drop(box, stage, flow) {
    if (stage === 'running') return;
    const destination = e => {
      if (!dragging || (expanded && (!dragging.row.archived || stage !== 'prep'))) return;
      const {row, flow: from} = dragging;
      if (stage !== 'archive' && from && from !== flow) return;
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
      if (stage === 'archive') return archive(row.id, true);
      if (row.archived) {
        await act('move', {flow, id: row.id, stage});
        return archive(row.id, false);
      }
      if (stage !== row.stage || anchor) await move(flow, row.id, stage, anchor, after);
    });
  }
  function circle(f, row, wide) {
    const title = name(row), b = button(`wf-dot ${row.stage}`, title, el('span', 'raw', Array.from(title)[0]));
    b.dataset.id = row.id;
    if (wide) b.append(el('bdi', 'raw', title));
    b.setAttribute('aria-pressed', String(selected.id === row.id));
    b.onclick = () => open(row.id);
    menu(b, () => conversationMenu(f, row));
    if (row.stage !== 'running') drag(b, row, f.id);
    return b;
  }
  const summary = c => `${c.node.slice(0, 7)}  ${c.message.split('\n')[0]}`;
  const date = c => new Date(c.time * 1000).toLocaleString();
  function showCommit(c) {
    openDialog((box, done) => {
      const close = button('btn', '', tr('Close', '关闭'));
      close.onclick = () => done(null);
      box.append(el('h2', '', c.node.slice(0, 12)), el('p', 'raw', `${c.author} · ${date(c)}`),
        el('p', 'wf-commit-text raw', c.message),
        el('p', 'wf-commit-text raw', [c.node, ...c.parents].join('\n')), close);
    });
  }
  function pin(c) {
    const b = button('wf-pin', summary(c));
    b.dataset.node = c.node;
    if (c.parents[1]) b.dataset.merge = c.parents[1];
    b.onclick = () => showCommit(c);
    return b;
  }
  function connect(area) {
    if (!area.isConnected) return;
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', area.scrollWidth);
    svg.setAttribute('height', area.scrollHeight);
    const position = b => {
      const rect = b.getBoundingClientRect(), parent = area.getBoundingClientRect();
      return [rect.left - parent.left + rect.width / 2, rect.top - parent.top + rect.height / 2 + area.scrollTop];
    };
    for (const b of area.querySelectorAll('[data-merge]')) {
      const source = [...area.querySelectorAll('[data-node]')].find(other =>
        other.dataset.node === b.dataset.merge && other.closest('.wf-cell') !== b.closest('.wf-cell'));
      if (!source) continue;
      const [x, y] = position(b), [u, v] = position(source), line = document.createElementNS(ns, 'path');
      line.setAttribute('d', `M${x} ${y} C${x} ${v},${u} ${y},${u} ${v}`);
      svg.append(line);
    }
    if (svg.childElementCount) area.append(svg);
  }
  function paint() {
    if (!path) return;
    if (detail?.path === path && detail.body.isConnected) {
      const lane = lanes.find(f => f.id === detail.id);
      if (lane) describe(detail.body, lane, lanes);
    }
    const track = el('div', 'wf-track'), top = el('div', 'wf-grid wf-top'), bottom = el('div', 'wf-grid wf-bottom');
    const state = scroll.get(path) || {};
    scroll.set(path, state);
    const wide = f => selected.id === f.id || f.rows.some(r => r.id === selected.id);
    const widths = lanes.map(f => wide(f) ? '120px' : '39px');
    track.style.setProperty('--wf-cols', `var(--wf-label-width) ${widths.join(' ')} 32px`);
    track.classList.toggle('wf-summary', expanded);
    top.append(el('span'));
    bottom.append(el('span'));
    for (const f of lanes) {
      top.append(plus(f));
      const controls = el('div', 'wf-controls');
      const title = f.active ? tr('Pause', '暂停') : f.held ? tr('Continue', '继续') : tr('Start', '开始');
      const run = button('wf-control' + (f.held ? ' held' : ''), title, wide(f) ? title : f.active ? '⏸' : '▶');
      run.disabled = !f.held && !f.active && !rows(f, 'queued').length;
      run.onclick = guard(async () => {
        run.disabled = true;
        const project = path;
        try { await act(f.active ? 'pause' : 'start', {flow: f.id}); }
        finally {
          run.disabled = false;
          if (path === project) await load(project);
        }
      });
      const b = button('wf-lane', `${f.worktree}\n${f.branch}`, el('bdi', 'raw', f.title),
        el('bdi', 'raw', f.branch || 'HEAD'));
      b.dataset.flow = f.id;
      b.setAttribute('aria-pressed', String(f.id === selected.id));
      b.onclick = () => freehandTaskPanel.leave(() => {
        select(f.id);
        paint();
        info(path, f.id, lanes);
      });
      menu(b, () => [[tr('Delete flow', '删除流'), guard(() => remove(path, f.id, f.title)), 'danger']]);
      controls.append(run, b);
      bottom.append(controls);
    }
    const addFlow = button('wf-add', tr('Add flow', '新增流'), icon('plus'));
    addFlow.onclick = guard(add);
    bottom.append(addFlow);
    track.append(top);
    const areas = stages.map((stage, index) => {
      const area = el('div', 'wf-area wf-grid');
      area.dataset.stage = stage;
      area.style.flexGrow = [30, 12, 18, 40][index];
      area.append(el('span', 'wf-label', label(stage)));
      for (const f of lanes) {
        const cell = el('div', 'wf-cell'), items = rows(f, stage);
        cell.dataset.flow = f.id;
        if (expanded) {
          const count = button('wf-count', label(stage), String(items.length));
          count.disabled = !items.length;
          const choices = () => items.map(r => [tr('Open', '打开') + ' · ' + name(r), () => open(r.id)]);
          count.onclick = () => popMenu(count, choices());
          menu(count, choices);
          cell.append(count);
        } else {
          const history = new Map(stage === 'done' ? f.history.map(c => [c.node, c]) : []);
          for (const row of items) {
            const item = el('div', 'wf-item');
            if (row.commit) {
              const c = history.get(row.commit) || f.history.find(c => c.node === row.commit);
              if (c) { item.append(pin(c)); history.delete(row.commit); }
            }
            item.append(circle(f, row, wide(f)));
            cell.append(item);
          }
          for (const c of history.values()) {
            const entry = el('div', 'wf-item wf-history');
            entry.append(pin(c));
            if (wide(f)) {
              const title = button('wf-ref raw', summary(c), c.message.split('\n')[0]);
              title.onclick = () => showCommit(c);
              entry.append(title);
            }
            cell.append(entry);
          }
        }
        drop(cell, stage, f.id);
        area.append(cell);
      }
      area.onscroll = () => { state[stage] = area.scrollTop; };
      track.append(area);
      return area;
    });
    const toggle = button('wf-toggle', `${tr('Archive', '归档')} ${archived.length}`);
    toggle.innerHTML = glyph('archive');
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.onclick = () => { expanded = !expanded; paint(); };
    drop(toggle, 'archive');
    if (expanded) {
      const tray = el('div', 'wf-tray'), list = el('div', 'wf-archives');
      const close = button('wf-collapse', '', tr('Collapse', '收起'));
      close.onclick = toggle.onclick;
      for (const row of archived) {
        const b = button('wf-old raw', name(row), name(row));
        b.onclick = () => open(row.id);
        drag(b, row);
        list.append(b);
      }
      tray.append(close, list);
      track.append(tray);
    }
    track.append(toggle, bottom);
    const viewport = el('div', 'wf-viewport');
    viewport.append(track);
    viewport.onscroll = () => { state.left = viewport.scrollLeft; };
    if (!lanes.length && !expanded) {
      const empty = button('wf-empty', '', icon('plus'), tr('Add first flow', '添加第一条流'));
      empty.onclick = guard(add);
      track.replaceChildren(empty, toggle);
    }
    board.replaceChildren(viewport);
    viewport.scrollLeft = state.left || 0;
    for (const area of areas) area.scrollTop = state[area.dataset.stage] || 0;
    if (!expanded) requestAnimationFrame(() => connect(areas[3]));
  }
  function describe(body, f, all) {
    const details = el('dl', 'project-info');
    const field = (key, value) => details.append(el('dt', '', key), el('dd', 'raw', value || '—'));
    field(tr('Worktree', '工作树'), f.worktree);
    field(tr('Branch', '分支'), f.branch);
    field('HEAD', f.history.length ? summary(f.history[0]) : f.error);
    const list = el('div', 'wf-stages');
    for (const stage of stages) {
      const line = el('div', 'wf-line');
      line.append(el('span', '', label(stage)));
      const items = el('div');
      for (const row of rows(f, stage)) {
        const b = button(`wf-link raw ${row.stage}`, name(row), name(row));
        b.onclick = () => open(row.id);
        items.append(b);
        if (stage === 'queued') {
          const run = el('div', 'wf-run raw', row.run);
          run.title = row.run;
          items.append(run);
        }
      }
      if (!items.childElementCount) items.textContent = '—';
      line.append(items);
      list.append(line);
    }
    body.replaceChildren(details, list, el('h3', '', tr('Commit history', '提交历史')));
    for (const c of f.history) {
      const b = button('wf-log', summary(c), el('code', '', c.node.slice(0, 7)),
        el('bdi', 'raw', c.message.split('\n')[0]), el('time', '', date(c)));
      if (c.parents[1]) {
        const source = all.find(o => o !== f && o.history.some(h => h.node === c.parents[1]));
        b.append(el('small', 'raw', `${source?.title || c.parents[1].slice(0, 7)} → ${f.title}`));
      }
      b.onclick = () => showCommit(c);
      body.append(b);
    }
  }
  async function info(project, id, all) {
    openDrawer('emptyNode', '', [], []);
    const body = el('div', 'workbench project-panel wf-info');
    detail = {path: project, id, body};
    try {
      const data = all || (await api(url + query(project))).flows;
      if (detail.body !== body || view.drawer !== 'emptyNode') return;
      const f = data.find(lane => lane.id === id);
      if (!f) return;
      const reload = button('icon refresh', tr('Refresh', '刷新'), icon('refresh'));
      reload.onclick = guard(async () => {
        if (path === project) await load(project);
        else await info(project, id);
      });
      describe(body, f, data);
      openDrawer('emptyNode', `${f.title} / ${f.branch || 'HEAD'}`, [reload], [body]);
    } catch (err) { if (detail.body === body) toast(err.message); }
  }
  return {sync, info, remove};
})();
