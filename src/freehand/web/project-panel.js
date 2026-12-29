// A selected project owns no conversation, terminal, or checkout binding.
window.freehandProject = (() => {
  const { tr } = window.freehandI18n;
  const pages = [['project', 'Project'], ['projectTrees', 'Worktrees'],
    ['projectBranches', 'Branches']];
  const tabs = () => view.projectView.nodeId ? [] : view.projectView.vcs ? pages : pages.slice(0, 1);
  const { button, get } = freehandPanels;
  function select(p, nodeId = null) {
    return freehandTaskPanel.leave(() => {
      ++folderLoad;
      view.opening = null;
      const moved = view.cwd !== p.path;
      const origin = view.session && view.state?.project === p.path ? view.session
        : view.projectView?.path === p.path ? view.projectView.origin : null;
      const project = { path: p.path, name: p.name, nodeId, origin };
      clearSession(false, null, p.path, project);
      freehandPanels.terminal.hide();
      // Keep the clicked row in place for a second click to rename it.
      if (!nodeId || moved) {
        loadCommands(p.path);
        loadOverview(p.path, () => project === view.projectView).catch(err => toast(err.message));
      }
      return open();
    });
  }
  $('log').addEventListener('click', () => {
    if (view.projectView && $('drawer').hidden) open();
  });
  async function open(key = 'project') {
    const project = view.projectView;
    if (!project) return;
    if (project.nodeId) {
      const group = view.overview.projects.find(p => p.path === project.path);
      if (group?.empty_nodes?.some(n => n.id === project.nodeId && n.flow)) {
        return freehandWaterfall.info(project.path, project.nodeId);
      }
      return openDrawer('emptyNode', '', [], []);
    }
    const [kind, en] = tabs().find(([id]) => id === key) || pages[0];
    const body = el('div', 'workbench project-panel');
    body.dataset.section = kind;
    const current = () => project === view.projectView && body.isConnected && view.drawer === kind;
    const reload = button('icon refresh', tr('Refresh'), icon('refresh'));
    reload.onclick = () => open(kind);
    openDrawer(kind, tr(en), [reload], [body]);
    body.append(el('p', 'lede', tr('Loading…')));
    const action = { project: 'project-info', projectTrees: 'worktree-snapshot', projectBranches: 'project-branches' };
    try {
      if (kind === 'project') await freehandBotPanel.flush(project.path);
      if (!current()) return;
      const data = await get(action[kind]);
      if (!current()) return;
      body.replaceChildren();
      if (kind === 'project') {
        project.vcs = data.vcs;
        freehandPanels.drawTabs(kind);
        settings(body, project, data, current);
      } else if (kind === 'projectBranches') branches(body, data, reload);
      else if (data.repo) freehandWorkbench.projectTrees(body, data);
      else return open();
    } catch (err) {
      if (current()) body.replaceChildren(el('p', 'wb-error', err.message));
    }
  }
  function settings(body, project, data, current) {
    const folder = project.path;
    const details = el('dl', 'project-info');
    const field = (label, value) => {
      const line = el('dd', 'raw', value);
      details.append(el('dt', '', label), line);
      return line;
    };
    field(tr('Project name'), project.name).classList.add('project-name');
    const path = field(tr('Project folder'), folder);
    const copyPath = button('icon', tr('Copy path'), icon('copy'));
    copyPath.onclick = () => copy(folder, 'path copied');
    path.append(copyPath);
    const vcs = { hg: 'Hg', git: 'Git' };
    field(tr('Version control'), vcs[data.vcs] || tr('None'));
    if (data.main) field(tr('Main worktree'), data.main);
    body.append(details);
    if (data.init) {
      const box = el('div');
      freehandProjectInit({ tr, button, current, reload: () => open() }).show({ cwd: folder, init: data.init }, box);
      body.append(box);
    }
    const heading = el('div', 'project-heading');
    const edit = button('btn', '', tr('Edit'));
    const list = el('div', 'project-scripts');
    heading.append(el('h3', '', tr('Project scripts')), edit);
    const draw = () => {
      list.replaceChildren();
      for (const item of data.scripts) list.append(el('b', 'raw', item.name), el('code', 'raw', item.command));
      if (!data.scripts.length) list.append(el('p', 'lede', tr('No scripts yet')));
    };
    edit.onclick = guard(async () => {
      const saved = await freehandPanels.editScripts(data.scripts);
      if (saved && current()) { data.scripts = saved; draw(); }
    });
    draw();
    body.append(heading, list, el('h3', '', tr('Task source folders')));
    sources(body, folder, data, current);
    freehandBotPanel.projectMemory(body, folder, data.memory);
    preferences(body, data.preferences);
    freehandProjectRules(body, project, current, tr);
  }
  function preferences(body, data) {
    const list = el('dl', 'project-info project-preferences');
    const row = (label, key, value) => {
      const term = el('dt', '', label);
      term.append(el('code', 'raw', key));
      const line = el('dd', 'raw', value);
      list.append(term, line);
      return line;
    };
    const onOff = value => value ? tr('On') : tr('Off');
    row(tr('Proactive questions'), 'request_user_input', onOff(data.request_user_input));
    row(tr('Model catalog auto-refresh'), 'model_catalog_auto', onOff(data.model_catalog_auto));
    row(tr('Project'), 'web_projects.unloaded', data.unloaded ? tr('Unloaded') : tr('Loaded'));
    const icons = row(tr('Connection icon'), 'connections.*.icon', data.icons.length ? '' : tr('Default'));
    for (const { name, icon } of data.icons) {
      const mark = brandTile([], name, icon);
      mark.title = name;
      icons.append(mark);
    }
    const { enabled, threshold_percent: percent, threshold_tokens: tokens } = data.compaction;
    const threshold = percent != null ? `${percent}%` : tokens != null ? `${tokens} tokens` : tr('Auto');
    row(tr('Compaction threshold'), percent != null ? 'compaction.threshold_percent' : 'compaction.threshold_tokens',
      enabled ? threshold : tr('Off'));
    body.append(el('h3', 'raw', 'config.json'), list);
  }
  function sources(body, folder, data, current) {
    if (data.directory_error) { body.append(el('p', 'wb-error', data.directory_error)); return; }
    const form = el('form', 'project-sources');
    const fieldInput = el('input', 'wb-filter');
    fieldInput.placeholder = tr('Relative paths separated by ;');
    fieldInput.setAttribute('aria-label', tr('Task source folders'));
    fieldInput.value = data.directories.join(';');
    const save = async picked => {
      if (!current() || form.inert) return;
      form.inert = true;
      try {
        const result = await api('/api/workbench/project-sources', { folder, directory: fieldInput.value,
          directories: data.directories, picked });
        if (!current()) return;
        data.directories = result.directories;
        fieldInput.value = data.directories.join(';');
        toast(tr('Folders saved'));
      } finally { form.inert = false; }
    };
    form.onsubmit = guard(event => { event.preventDefault(); return save(); });
    const choose = button('btn', '', tr('Choose'));
    choose.onclick = guard(async () => {
      const picked = desktop?.pickFolder ? await desktop.pickFolder()
        : await askText(tr('Add source folder'), fieldInput.placeholder);
      if (picked) await save(picked);
    });
    form.append(fieldInput, choose, el('button', 'btn', tr('Save')));
    body.append(form, el('p', 'lede', tr('Shared by all worktrees. Separate relative paths with semicolons.')));
  }
  function branches(body, data, reload) {
    const search = el('input', 'wb-filter');
    search.type = 'search';
    search.placeholder = data.refs ? tr('Search branches and bookmarks')
      : tr('Search branches');
    const list = el('div', 'project-refs');
    const draw = () => {
      list.replaceChildren();
      const query = search.value.trim().toLowerCase();
      const group = (title, items, key) => {
        const found = items.filter(item => item[key].toLowerCase().includes(query));
        if (!found.length) return;
        if (title) list.append(el('h3', '', title));
        for (const item of found) {
          const name = el('code', 'file-name', item[key]);
          name.title = item[key];
          list.append(freehandCheckoutActivity.ref(name, item.date?.[0], key === 'bookmark'));
        }
      };
      if (data.refs) {
        group(tr('Named branches'), data.refs.branches, 'branch');
        group(tr('Bookmarks · ') + data.root, data.refs.bookmarks, 'bookmark');
      } else group('', data.branches.map(branch => ({ branch, date: [data.branch_dates[branch]] })), 'branch');
      if (!list.childElementCount) list.append(el('p', 'lede', tr('No branches found')));
    };
    search.oninput = draw;
    body.append(freehandWorkbench.branchHeader(search, reload), list);
    draw();
  }
  return { select, open, tabs };
})();
