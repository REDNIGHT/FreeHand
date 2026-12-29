// Project rule management never changes which instructions a session loads.
window.freehandProjectRules = (body, project, current, tr) => {
  const { button, get } = freehandPanels;
  const heading = el('div', 'project-heading');
  const toggle = button('btn rule-toggle', '', tr('Expand'), icon('chev'));
  const controls = el('div', 'wb-row');
  const section = el('section', 'project-agents');
  controls.append(toggle);
  heading.append(el('h3', '', tr('AI project rules')), controls);
  body.append(heading, section);
  section.hidden = true;
  toggle.setAttribute('aria-expanded', 'false');
  toggle.onclick = guard(async () => {
    const expand = section.hidden;
    if (expand && !section.childElementCount) {
      toggle.disabled = true;
      try {
        const rules = await get('project-agents');
        if (!current()) return;
        renderRules(section, controls, project, rules, current, tr);
      } finally { toggle.disabled = false; }
    }
    project.rulesExpanded = expand;
    section.hidden = !expand;
    toggle.setAttribute('aria-expanded', String(expand));
    toggle.replaceChildren(expand ? tr('Collapse') : tr('Expand'), icon('chev'));
  });
  if (project.rulesExpanded) toggle.click();
};

function renderRules(section, controls, project, rules, current, tr) {
  const { button, get } = freehandPanels;
  const folder = project.path, target = 'AGENTS.md';
  const add = button('icon rule-new', tr('New rule file'), icon('plus'));
  const tools = el('div', 'rule-tools');
  const actions = el('div', 'wb-row');
  const content = el('div');
  section.append(tools, actions, content);
  const { files, templates } = rules;
  if (!files) {
    content.append(el('p', 'wb-error', rules.error));
    return;
  }
  controls.prepend(add);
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
      const missing = result.text === null ? tr('File missing. Refresh the project.') : null;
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
    select.setAttribute('aria-label', tr('Rule file'));
    for (const file of new Set([...files, selected])) select.add(new Option(file, file));
    select.value = selected;
    select.onchange = guard(async () => {
      const next = select.value;
      select.value = selected;
      if (dirty?.() && !await confirmDialog(tr('Discard changes?'),
        tr('Switching files will discard your edits.'),
        tr('Discard'), { danger: true })) return;
      if (current()) await busy(() => load(next));
    });
    return select;
  }
  function edit(file, old) {
    const field = el('textarea', 'raw');
    field.setAttribute('aria-label', file);
    field.value = old ?? '';
    const initial = field.value;
    const cancel = button('btn', '', tr('Cancel'));
    const submit = button('btn ink', '', tr('Save'));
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
    let file = await choose(tr('New AI project rule'), '', choices);
    if (!file || !current()) return;
    if (file.includes('*')) {
      const stem = await askText(tr('Rule name'), file);
      if (!stem || !current()) return;
      if (/[\\/:*]/.test(stem)) throw new Error(tr('Enter a file name, not a path.'));
      const [dir, suffix] = file.split('*');
      file = dir + stem + (stem.endsWith(suffix) ? '' : suffix);
      if (files.includes(file)) throw new Error(tr('File already exists.'));
    }
    edit(file, null);
  });
  async function importFile() {
    const overwrite = targetText !== null;
    const message = overwrite ? tr("Replace all of AGENTS.md with $1?", name)
      : tr("Create AGENTS.md from $1?", name);
    const confirm = overwrite ? tr('Overwrite') : tr('Create');
    const confirmed = await confirmDialog(message, tr('The source file will not change.'),
      confirm, { danger: overwrite });
    if (confirmed && current()) await save({ name: target, text, previous: targetText, source: name });
  }
  async function organize() {
    const textFor = (en, zh) => document.documentElement.lang === 'zh-CN' ? zh : en;
    const task = name === target ? textFor('Review AGENTS.md for duplicates, conflicts and outdated commands.',
      '请检查 AGENTS.md 中的重复规则、冲突和失效命令。')
      : textFor(`Adapt ${JSON.stringify(name)} for FreeHand. Merge with AGENTS.md if present; preserve the source.`,
        `请将 ${JSON.stringify(name)} 整理为 FreeHand 项目规则，与已有的 AGENTS.md（如有）合并，不修改源文件。`);
    const draft = textFor(`Project root: ${JSON.stringify(folder)}\n${task}\nKeep valid project conventions `
      + 'and commands. '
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
    if (input.disabled) return toast(tr('Input is disabled.'));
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
      const create = button('btn', '', tr('Create AGENTS.md'));
      create.onclick = () => edit(target, null);
      tools.append(el('span', 'lede', tr('No AI project rules yet')), create);
      return;
    }
    tools.append(picker());
    if (error) {
      content.append(el('p', 'wb-error', tr('Cannot read file: ') + error));
      return;
    }
    const modify = button('btn', '', tr('Edit'));
    modify.onclick = () => edit(name, text);
    if (text) {
      const copyText = button('icon rule-copy', tr('Copy Markdown'), icon('copy'));
      copyText.onclick = () => copy(text, tr('Copied'), copyText);
      tools.append(copyText);
    }
    tools.append(modify);
    if (!text) {
      content.append(el('p', 'lede', tr('No content')));
      return;
    }
    if (name !== target) {
      const label = targetText === null ? tr('Import to AGENTS.md') : tr('Overwrite');
      const direct = button('btn rule-import', '', label);
      direct.disabled = targetText === undefined;
      direct.onclick = guard(importFile);
      actions.append(direct);
    }
    const ai = button('btn rule-ai', tr('Add to draft'), icon('skill'),
      name === target ? tr('Organize with AI') : tr('Import with AI'));
    ai.onclick = guard(organize);
    actions.append(ai);
    content.className = 'say raw';
    const meta = /^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/.exec(text);
    content.innerHTML = markdown(text.slice(meta?.[0].length || 0));
    if (meta) content.prepend(el('pre', 'rule-meta', meta[0]));
    bindReplyImages(content);
  }
  show(files[0], rules.text, rules.error);
}
