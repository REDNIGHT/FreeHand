// A selected project owns no conversation, terminal, or checkout binding.
window.freehandProject = (() => {
  const { tr } = window.freehandI18n;
  const pages = [['project', 'Project'], ['projectTrees', 'Worktrees'],
    ['projectBranches', 'Branches'], ['projectRemotes', 'Remotes'], ['projectCommits', 'Commit stats']];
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
  async function open(key = 'project', branchFilter = '') {
    const project = view.projectView;
    if (!project) return;
    if (project.nodeId) {
      const group = view.overview.projects.find(p => p.path === project.path);
      if (group?.empty_nodes?.some(n => n.id === project.nodeId && n.flow)) {
        return freehandWorkflow.info(project.path, project.nodeId);
      }
      return openDrawer('emptyNode', '', [], []);
    }
    const [kind, en] = tabs().find(([id]) => id === key) || pages[0];
    const body = el('div', 'workbench project-panel');
    body.dataset.section = kind;
    const current = () => project === view.projectView && body.isConnected && view.drawer === kind;
    const reload = button('icon refresh', tr('Refresh'), icon('refresh'));
    reload.onclick = guard(async () => {
      const field = body.querySelector('.project-agents textarea');
      if (field && !await field.confirmDiscard()) return;
      if (current()) return open(kind);
    });
    openDrawer(kind, tr(en), [reload], [body]);
    body.append(el('p', 'lede', tr('Loading…')));
    const action = { project: 'project-info', projectTrees: 'worktree-snapshot',
      projectBranches: 'project-branches', projectRemotes: 'project-remotes', projectCommits: 'project-commits' };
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
      } else if (kind === 'projectBranches') branches(body, data, reload, branchFilter);
      else if (kind === 'projectRemotes') freehandWorkbench.projectRemotes(body, data, current, () => open(kind));
      else if (kind === 'projectCommits') freehandCommitStats(body, data, reload);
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
    field(tr('Trust status'), data.trusted === null ? tr('Not set') : data.trusted ? tr('Trusted') : tr('Not trusted'));
    body.append(details);
    if (data.init) {
      const box = el('div');
      freehandProjectInit({ tr, button, current, reload: () => open() }).show({ cwd: folder, init: data.init }, box);
      body.append(box);
    }
    const heading = el('div', 'project-heading');
    const edit = panelButton('pencil', tr('Edit'));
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
    body.append(heading, list);
    additionalFolders(body, data.additional_directories, current);
    body.append(el('h3', '', tr('Task source folders')));
    sources(body, folder, data, current);
    freehandBotPanel.sharedMemory(body, folder, data.memory);
    freehandProjectSkills(body, project, current, tr);
    freehandProjectRules(body, project, current, tr);
  }
  function additionalFolders(body, paths, current) {
    const heading = el('div', 'project-heading');
    const edit = panelButton('pencil', tr('Edit'));
    const list = el('div', 'project-folders');
    heading.append(el('h3', '', tr('Additional folders')), edit);
    const draw = directories => {
      list.replaceChildren(...directories.map(path => el('div', 'raw', path)));
      if (!directories.length) list.append(el('p', 'lede', tr('No additional folders.')));
    };
    edit.onclick = async () => {
      const directories = await additionalDirectories('manage');
      if (directories && current()) draw(directories);
    };
    draw(paths);
    body.append(heading, list);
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
    const choose = panelButton('folderOpen', tr('Choose'));
    choose.onclick = guard(async () => {
      const picked = desktop?.pickFolder ? await desktop.pickFolder()
        : await askText(tr('Add source folder'), fieldInput.placeholder);
      if (picked) await save(picked);
    });
    const submit = panelButton('save', tr('Save'));
    submit.type = 'submit';
    form.append(fieldInput, choose, submit);
    body.append(form, el('p', 'lede', tr('Shared by all worktrees. Separate relative paths with semicolons.')));
  }
  function branches(body, data, reload, branchFilter) {
    const search = el('input', 'wb-filter');
    search.type = 'search';
    search.value = branchFilter;
    reload.onclick = () => open('projectBranches', search.value);
    search.placeholder = data.refs ? tr('Search branches and bookmarks')
      : tr('Search branches');
    const list = el('div', 'project-refs');
    const branches = data.refs ? data.refs.branches
      : data.branches.map(branch => ({ branch, date: [data.branch_dates[branch]] }));
    function group(title, items, key, query) {
      const found = items.filter(item => item[key].toLowerCase().includes(query));
      if (!found.length) return;
      if (title) list.append(el('h3', '', title));
      for (const item of found) {
        list.append(freehandCheckoutActivity.ref(item[key], item.date?.[0], key === 'bookmark'));
      }
    }
    function draw() {
      list.replaceChildren();
      const query = search.value.trim().toLowerCase();
      group(data.refs ? tr('Named branches') : '', branches, 'branch', query);
      if (data.refs) group(tr('Bookmarks · ') + data.root, data.refs.bookmarks, 'bookmark', query);
      if (!list.childElementCount) list.append(el('p', 'lede', tr('No branches found')));
    }
    search.oninput = draw;
    body.append(freehandWorkbench.branchHeader(search, reload), list);
    draw();
  }
  async function manageRemotes() {
    const project = view.overview.projects.find(p => p.path === view.state?.project);
    if (!project) return toast(tr('Choose a project'));
    await select(project);
    if (view.projectView?.path === project.path && view.drawer === 'project') return open('projectRemotes');
  }
  return { select, open, tabs, manageRemotes };
})();
