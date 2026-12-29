// Project rule management never changes which instructions a session loads.
window.freehandProjectRules = (body, project, rules, current, tr) => {
  const { button, get } = freehandPanels;
  const folder = project.path, target = 'AGENTS.md';
  const section = el('section', 'project-agents');
  const heading = el('div', 'project-heading');
  const add = button('icon rule-new', tr('New rule file', '新建规则文件'), icon('plus'));
  heading.append(el('h3', '', tr('AI project rules', 'AI 项目规则')), add);
  const tools = el('div', 'rule-tools');
  const actions = el('div', 'wb-row');
  const content = el('div');
  section.append(heading, tools, actions, content);
  body.append(section);
  const { files, templates } = rules;
  if (!files) {
    add.remove();
    content.append(el('p', 'wb-error', rules.error));
    return;
  }
  let name, text, error;
  // Keep the import target snapshot while viewing another file. null means absent, undefined means unreadable.
  let targetText = null;

  async function busy(fn) {
    section.inert = true;
    try { await fn(); } finally { section.inert = false; }
  }
  function save(change) {
    return busy(async () => {
      const result = await api('/api/workbench/project-agents', { folder, ...change });
      if (!current()) return;
      if (!files.includes(change.name)) files.push(change.name);
      show(change.name, result.text);
    });
  }
  async function load(file) {
    try {
      const result = await get('project-agents', { name: file });
      if (!current()) return;
      const missing = result.text === null ? tr('File missing. Refresh the project.', '文件已不存在，请刷新项目。') : null;
      show(file, result.text, missing);
    } catch (err) {
      if (current()) show(file, undefined, err.message);
    }
  }
  function show(file, value, problem) {
    name = file;
    text = value;
    error = problem;
    if (file === target) targetText = error ? undefined : text;
    draw();
  }
  function picker(selected = name, dirty) {
    const select = el('select', 'raw');
    select.setAttribute('aria-label', tr('Rule file', '规则文件'));
    for (const file of new Set([...files, selected])) select.add(new Option(file, file));
    select.value = selected;
    select.onchange = guard(async () => {
      const next = select.value;
      select.value = selected;
      if (dirty?.() && !await confirmDialog(tr('Discard changes?', '放弃未保存的修改？'),
        tr('Switching files will discard your edits.', '切换文件后将丢失本次编辑。'),
        tr('Discard', '放弃修改'), { danger: true })) return;
      if (current()) await busy(() => load(next));
    });
    return select;
  }
  function edit(file, old) {
    const field = el('textarea', 'raw');
    field.setAttribute('aria-label', file);
    field.value = old ?? '';
    const initial = field.value;
    const cancel = button('btn', '', tr('Cancel', '取消'));
    const submit = button('btn ink', '', tr('Save', '保存'));
    cancel.onclick = draw;
    submit.onclick = guard(() => save({ name: file, text: field.value, previous: old }));
    add.hidden = true;
    tools.replaceChildren(picker(file, () => field.value !== initial), cancel, submit);
    actions.replaceChildren();
    content.className = 'wb-field';
    content.replaceChildren(field);
    field.focus();
  }
  add.onclick = guard(async () => {
    const choices = templates.filter(path => !files.includes(path)).map(path => ({ label: path, value: path }));
    let file = await choose(tr('New AI project rule', '新建 AI 项目规则'), '', choices);
    if (!file || !current()) return;
    if (file.includes('*')) {
      const stem = await askText(tr('Rule name', '规则名称'), file);
      if (!stem || !current()) return;
      if (/[\\/:*]/.test(stem)) throw new Error(tr('Enter a file name, not a path.', '请输入文件名而非路径。'));
      const [dir, suffix] = file.split('*');
      file = dir + stem + (stem.endsWith(suffix) ? '' : suffix);
      if (files.includes(file)) throw new Error(tr('File already exists.', '文件已存在。'));
    }
    edit(file, null);
  });
  async function importFile() {
    const overwrite = targetText !== null;
    const message = overwrite ? tr(`Replace all of AGENTS.md with ${name}?`, `用 ${name} 覆盖 AGENTS.md 的全部内容？`)
      : tr(`Create AGENTS.md from ${name}?`, `将 ${name} 原样导入新建的 AGENTS.md？`);
    const confirm = overwrite ? tr('Overwrite', '确认覆盖') : tr('Create', '确认创建');
    const confirmed = await confirmDialog(message, tr('The source file will not change.', '原始文件不会被修改。'),
      confirm, { danger: overwrite });
    if (confirmed && current()) await save({ name: target, text, previous: targetText, source: name });
  }
  async function organize() {
    const task = name === target ? tr('Review AGENTS.md for duplicates, conflicts and outdated commands.',
      '请检查 AGENTS.md 中的重复规则、冲突和失效命令。')
      : tr(`Adapt ${JSON.stringify(name)} for FreeHand. Merge with AGENTS.md if present; preserve the source.`,
        `请将 ${JSON.stringify(name)} 整理为 FreeHand 项目规则，与已有的 AGENTS.md（如有）合并，不修改源文件。`);
    const draft = tr(`Project root: ${JSON.stringify(folder)}\n${task}\nKeep valid project conventions and commands. `
      + 'Remove tool-specific instructions and duplicates. Show proposed changes and conflicts first. '
      + 'Wait for my confirmation before creating or replacing AGENTS.md in that root.',
      `项目根目录：${JSON.stringify(folder)}\n${task}\n保留有效的项目规范、架构说明、构建和测试命令，`
      + '去除其他工具专属指令和重复内容。先展示整理方案并列出冲突，等我确认后再创建或覆盖该目录的 AGENTS.md。');
    if (project.origin) {
      if (!await openSession(project.origin) || view.session !== project.origin) return;
    } else {
      await openFolder(folder);
      if (view.session || view.cwd !== folder || view.projectView) return;
    }
    if (input.disabled) return toast(tr('Input is disabled.', '当前对话已禁止输入。'));
    setInput(input.value ? `${input.value}\n\n${draft}` : draft);
    grow(); keepDraft(); saveDrafts();
  }
  function draw() {
    add.hidden = false;
    tools.replaceChildren();
    actions.replaceChildren();
    content.className = '';
    content.replaceChildren();
    if (!name) {
      const create = button('btn', '', tr('Create AGENTS.md', '创建 AGENTS.md'));
      create.onclick = () => edit(target, null);
      tools.append(el('span', 'lede', tr('No AI project rules yet', '暂无 AI 项目规则')), create);
      return;
    }
    tools.append(picker());
    if (error) {
      content.append(el('p', 'wb-error', tr('Cannot read file: ', '无法读取文件：') + error));
      return;
    }
    const modify = button('btn', '', tr('Edit', '编辑'));
    modify.onclick = () => edit(name, text);
    if (text) {
      const copyText = button('icon rule-copy', tr('Copy Markdown', '复制 Markdown'), icon('copy'));
      copyText.onclick = () => copy(text, tr('Copied', '已复制'), copyText);
      tools.append(copyText);
    }
    tools.append(modify);
    if (!text) {
      content.append(el('p', 'lede', tr('No content', '暂无内容')));
      return;
    }
    if (name !== target) {
      const label = targetText === null ? tr('Import to AGENTS.md', '直接导入 AGENTS.md') : tr('Overwrite', '直接导入覆盖');
      const direct = button('btn rule-import', '', label);
      direct.disabled = targetText === undefined;
      direct.onclick = guard(importFile);
      actions.append(direct);
    }
    const ai = button('btn rule-ai', tr('Add to draft', '追加到对话草稿'), icon('skill'),
      name === target ? tr('Organize with AI', 'AI 整理') : tr('Import with AI', 'AI 整理导入'));
    ai.onclick = guard(organize);
    actions.append(ai);
    content.className = 'say raw';
    const meta = /^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/.exec(text);
    content.innerHTML = markdown(text.slice(meta?.[0].length || 0));
    if (meta) content.prepend(el('pre', 'rule-meta', meta[0]));
    bindReplyImages(content);
  }
  show(files[0], rules.text, rules.error);
};
