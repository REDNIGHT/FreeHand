// Initialization belongs to the project, not a conversation. Keep the active draft and model in place.
window.freehandProjectInit = ({ tr, button, current, reload }) => {
  const entry = button('', '');
  entry.id = 'project-init';
  let close;
  function reset() {
    entry.onclick = null;
    entry.remove();
    entry.disabled = false;
    close?.(null);
    close = null;
  }
  function show(page, host = $('composer-tools')) {
    const { tools } = page.init;
    const label = tools.git && tools.hg ? tr('Set up version control', '创建版本管理')
      : tools.git ? tr('Create Git repository', '创建 Git 仓库') : tr('Create Hg repository', '创建 Hg 仓库');
    entry.title = label;
    entry.setAttribute('aria-label', label);
    entry.setAttribute('aria-haspopup', 'dialog');
    entry.replaceChildren('＋', el('span', '', label));
    entry.onclick = guard(() => open(page, label));
    host.prepend(entry);
  }
  function open(page, label) {
    if (!current(page) || page.creating || view.sending) return;
    const { identity, tools, trust } = page.init;
    let owner;
    return openDialog((box, done) => {
      close = owner = done;
      const form = el('form', 'init-form');
      const path = el('div', 'trust-folder');
      path.append(icon('folder'), el('bdi', 'raw', page.cwd));
      form.append(el('h2', '', label), path);
      const choices = el('div', 'init-options');
      const names = { git: 'Git', hg: 'Mercurial' };
      let tool = tools.git ? 'git' : 'hg';
      const values = { ...tools };
      for (const id of Object.keys(tools)) {
        const option = el('label'), radio = el('input');
        radio.type = 'radio'; radio.name = 'vcs'; radio.value = id;
        radio.checked = id === tool;
        radio.onchange = () => {
          values[tool] = branch.value;
          tool = id;
          branch.value = values[tool];
          update();
        };
        option.append(radio, names[id]);
        choices.append(option);
      }
      if (choices.childElementCount > 1) form.append(choices);
      const field = (type, name, text) => {
        const wrap = el('label'), input = el('input'), caption = el('span', '', text);
        input.name = name; input.type = type;
        if (type === 'text') {
          input.autocomplete = 'off'; input.spellcheck = false;
          wrap.append(caption, input);
        } else wrap.append(input, caption);
        form.append(wrap);
        return input;
      };
      const branch = field('text', 'branch', '');
      branch.required = true;
      branch.value = values[tool];
      const empty = field('checkbox', 'empty', tr('Create an initial empty commit', '创建初始空提交'));
      const hint = el('p');
      form.append(hint);
      const withMark = field('checkbox', 'withBookmark', tr('Create an initial bookmark', '创建初始书签'));
      const bookmark = field('text', 'bookmark', tr('Bookmark name', '书签名称'));
      bookmark.maxLength = 80;
      const consent = field('checkbox', 'trust', tr('Trust this project and allow its AGENTS.md and skills to load',
        '信任此项目，允许加载它的 AGENTS.md 和技能'));
      consent.parentElement.hidden = trust === true;
      consent.required = trust !== true;
      const error = el('p', 'wb-error');
      error.setAttribute('role', 'alert');
      const actions = el('div', 'row');
      const cancel = button('btn', '', tr('Cancel', '取消'));
      cancel.onclick = () => done(null);
      const submit = el('button', 'btn ink', tr('Create', '确认创建'));
      actions.append(cancel, submit);
      form.append(el('p', '', tr('Local only. No existing files will be added or uploaded.',
        '仅在本地初始化，不添加或上传现有文件。')), error, actions);
      function update() {
        const hg = tool === 'hg';
        branch.previousSibling.textContent = hg ? tr('Initial named branch', '初始命名分支')
          : tr('Initial branch', '初始分支');
        branch.maxLength = hg ? 80 : 200;
        hint.textContent = hg ? tr('A first commit is required for a Share or bookmark.', '创建 Share 或书签需要首次提交。')
          : tr('A first commit is required for a worktree.', '创建独立工作树需要首次提交。');
        withMark.parentElement.hidden = !hg;
        withMark.disabled = !empty.checked;
        if (!empty.checked) withMark.checked = false;
        bookmark.required = hg && withMark.checked;
        bookmark.disabled = bookmark.parentElement.hidden = !bookmark.required;
        error.textContent = '';
      }
      empty.onchange = withMark.onchange = update;
      update();
      form.onsubmit = async event => {
        event.preventDefault();
        if (!current(page) || page.creating || view.sending) return;
        if (!branch.value.trim()) return branch.focus();
        if (bookmark.required && !bookmark.value.trim()) return bookmark.focus();
        const data = { folder: page.cwd, identity, vcs: tool, branch: branch.value.trim(), empty: empty.checked,
          bookmark: bookmark.required ? bookmark.value.trim() : '', trust: consent.checked, confirm: true };
        page.creating = true;
        entry.disabled = true;
        form.inert = true;
        submit.textContent = tr('Creating…', '创建中…');
        error.textContent = '';
        try {
          await api('/api/workbench/project-init', data);
          if (!current(page)) return;
          done(true);
          reload();
        } catch (err) {
          if (!current(page)) return;
          if (dialogResolve === done) error.textContent = err.message;
          else toast(err.message);
        } finally {
          page.creating = false;
          if (current(page)) entry.disabled = false;
          form.inert = false;
          submit.textContent = tr('Create', '确认创建');
        }
      };
      box.append(form);
    }).finally(() => { if (close === owner) close = null; });
  }
  return { show, reset };
};
