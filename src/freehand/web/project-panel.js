// A selected project owns no conversation, terminal, or checkout binding.
window.freehandProject = (() => {
  const tr = (en, zh) => document.documentElement.lang === 'zh-CN' ? zh : en;
  const pages = [['project', 'Project', '项目'], ['projectTrees', 'Worktrees', '工作树'],
    ['projectBranches', 'Branches', '分支']];
  const tabs = () => view.projectView.nodeId ? [] : [
    ...(view.projectView.vcs ? pages : pages.slice(0, 1)), ['projectSkills', 'Network skills', '网络技能库']];
  const { button, get } = freehandPanels;
  function select(p, nodeId = null) {
    return freehandTaskPanel.leave(() => {
      ++folderLoad;
      view.opening = null;
      const moved = view.cwd !== p.path;
      const project = { path: p.path, name: p.name, nodeId };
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
    const [kind, en, zh] = tabs().find(([id]) => id === key) || pages[0];
    const body = el('div', 'workbench project-panel');
    body.dataset.section = kind;
    const current = () => project === view.projectView && body.isConnected && view.drawer === kind;
    const reload = button('icon refresh', tr('Refresh', '刷新'), icon('refresh'));
    reload.onclick = () => open(kind);
    openDrawer(kind, tr(en, zh), [reload], [body]);
    if (kind === 'projectSkills') return window.freehandNetSkills.panel(body, project.path);
    body.append(el('p', 'lede', tr('Loading…', '加载中…')));
    const action = { project: 'project-info', projectTrees: 'worktree-snapshot', projectBranches: 'project-branches' };
    try {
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
    field(tr('Project name', '项目名称'), project.name).classList.add('project-name');
    const path = field(tr('Project folder', '项目目录'), folder);
    const copyPath = button('icon', tr('Copy path', '复制路径'), icon('copy'));
    copyPath.onclick = () => copy(folder, 'path copied');
    path.append(copyPath);
    const vcs = { hg: 'Hg', git: 'Git' };
    field(tr('Version control', '版本管理'), vcs[data.vcs] || tr('None', '未初始化'));
    if (data.main) field(tr('Main worktree', '主工作树'), data.main);
    body.append(details);
    if (data.init) {
      const box = el('div');
      freehandProjectInit({ tr, button, current, reload: () => open() }).show({ cwd: folder, init: data.init }, box);
      body.append(box);
    }
    const heading = el('div', 'project-heading');
    const edit = button('btn', '', tr('Edit', '编辑'));
    const list = el('div', 'project-scripts');
    heading.append(el('h3', '', tr('Project scripts', '项目脚本')), edit);
    const draw = () => {
      list.replaceChildren();
      for (const item of data.scripts) list.append(el('b', '', item.name), el('code', 'raw', item.command));
      if (!data.scripts.length) list.append(el('p', 'lede', tr('No scripts yet', '暂无脚本')));
    };
    edit.onclick = guard(async () => {
      const saved = await freehandPanels.editScripts(data.scripts);
      if (saved && current()) { data.scripts = saved; draw(); }
    });
    draw();
    body.append(heading, list, el('h3', '', tr('Task source folders', '任务资料目录')));
    sources(body, folder, data, current);
    agents(body, folder, data, current);
  }
  function sources(body, folder, data, current) {
    if (data.directory_error) { body.append(el('p', 'wb-error', data.directory_error)); return; }
    const form = el('form', 'project-sources');
    const fieldInput = el('input', 'wb-filter');
    fieldInput.placeholder = tr('Relative paths separated by ;', '相对路径，分号分隔');
    fieldInput.setAttribute('aria-label', tr('Task source folders', '任务资料目录'));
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
        toast(tr('Folders saved', '资料目录已保存'));
      } finally { form.inert = false; }
    };
    form.onsubmit = guard(event => { event.preventDefault(); return save(); });
    const choose = button('btn', '', tr('Choose', '选择'));
    choose.onclick = guard(async () => {
      const picked = desktop?.pickFolder ? await desktop.pickFolder()
        : await askText(tr('Add source folder', '追加资料目录'), fieldInput.placeholder);
      if (picked) await save(picked);
    });
    form.append(fieldInput, choose, el('button', 'btn', tr('Save', '保存')));
    body.append(form, el('p', 'lede', tr('Shared by all worktrees. Separate relative paths with semicolons.',
      '所有工作树共用。填写相对路径，多个目录用分号分隔。')));
  }
  function agents(body, folder, data, current) {
    const section = el('section', 'project-agents');
    const heading = el('div', 'project-heading');
    const actions = el('div', 'wb-row');
    const content = el('div');
    heading.append(el('h3', '', 'AGENTS.md'), actions);
    section.append(heading, content);
    body.append(section);
    if (data.agents_error) {
      content.append(el('p', 'wb-error', tr('Cannot read AGENTS.md: ', '无法读取 AGENTS.md：') + data.agents_error));
      return;
    }
    function editText() {
      const input = el('textarea', 'raw');
      input.setAttribute('aria-label', 'AGENTS.md');
      input.value = data.agents ?? '';
      const cancel = button('btn', '', tr('Cancel', '取消'));
      const save = button('btn ink', '', tr('Save', '保存'));
      cancel.onclick = draw;
      save.onclick = guard(async () => {
        section.inert = true;
        try {
          const result = await api('/api/workbench/project-agents', {
            folder, previous: data.agents, text: input.value,
          });
          if (current()) { data.agents = result.agents; draw(); }
        } finally { section.inert = false; }
      });
      actions.replaceChildren(cancel, save);
      content.className = 'wb-field';
      content.replaceChildren(input);
      input.focus();
    }
    function draw() {
      const text = data.agents;
      const edit = button('btn', '', text === null ? tr('Create', '创建') : tr('Edit', '编辑'));
      edit.onclick = editText;
      actions.replaceChildren(edit);
      if (!text) {
        content.className = '';
        const empty = text === null ? tr('No AGENTS.md yet', '暂无 AGENTS.md') : tr('No content', '暂无内容');
        content.replaceChildren(el('p', 'lede', empty));
        return;
      }
      const copyText = button('icon', tr('Copy Markdown', '复制 Markdown'), icon('copy'));
      copyText.onclick = () => copy(text, tr('Copied', '已复制'), copyText);
      actions.prepend(copyText);
      content.className = 'say raw';
      content.innerHTML = markdown(text);
      bindReplyImages(content);
    }
    draw();
  }
  function branches(body, data, reload) {
    const search = el('input', 'wb-filter');
    search.type = 'search';
    search.placeholder = data.refs ? tr('Search branches and bookmarks', '搜索分支和书签')
      : tr('Search branches', '搜索分支');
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
        group(tr('Named branches', '命名分支'), data.refs.branches, 'branch');
        group(tr('Bookmarks · ', '书签 · ') + data.root, data.refs.bookmarks, 'bookmark');
      } else group('', data.branches.map(branch => ({ branch, date: [data.branch_dates[branch]] })), 'branch');
      if (!list.childElementCount) list.append(el('p', 'lede', tr('No branches found', '未找到分支')));
    };
    search.oninput = draw;
    body.append(freehandWorkbench.branchHeader(search, reload), list);
    draw();
  }
  return { select, open, tabs };
})();
