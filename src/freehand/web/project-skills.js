window.freehandProjectSkills = (body, project, current, tr) => {
  const { button, get } = freehandPanels;
  const heading = el('div', 'project-heading');
  const title = el('h3', '', tr('Project skills'));
  const tools = el('div', 'wb-row');
  const toggle = button('btn skills-toggle', '', tr('Expand'), icon('chev'));
  const refresh = button('icon skills-refresh', tr('Refresh'), icon('refresh'));
  const list = el('section', 'project-skills');
  list.hidden = refresh.hidden = true;
  toggle.setAttribute('aria-expanded', 'false');
  tools.append(refresh, toggle);
  heading.append(title, tools);
  body.append(heading, list);

  async function load() {
    const { trusted, items } = await get('project-skills');
    if (!current()) return;
    title.textContent = trusted ? `${tr('Project skills')} · ${items.length}` : tr('Project skills');
    list.replaceChildren(...items.map(row));
    if (!trusted) list.append(el('p', 'lede', tr('Trust this project to load its skills.')));
    else if (!items.length) list.append(el('p', 'lede', tr('No project skills')));
  }

  function busy(action) {
    return guard(async () => {
      toggle.disabled = refresh.disabled = list.inert = true;
      try { await action(); }
      finally { toggle.disabled = refresh.disabled = list.inert = false; }
    });
  }
  refresh.onclick = busy(load);
  toggle.onclick = busy(async () => {
    const expand = list.hidden;
    if (expand && !list.childElementCount) await load();
    list.hidden = refresh.hidden = !expand;
    toggle.setAttribute('aria-expanded', String(expand));
    toggle.replaceChildren(expand ? tr('Collapse') : tr('Expand'), icon('chev'));
  });

  function row(skill) {
    const { name, path, description } = skill;
    const act = (action, extra) => api('/api/workbench/project-skills', {
      folder: project.path, name, path, version: skill.version, action, ...extra,
    });
    const item = el('div', 'project-skill');
    const check = el('input');
    check.type = 'checkbox';
    check.checked = skill.model_invocation;
    check.title = tr('Allow model invocation');
    check.setAttribute('aria-label', `${check.title}: ${name}`);
    check.onchange = busy(async () => {
      try {
        const result = await act('invocation', { enabled: check.checked });
        skill.version = result.version;
        skill.model_invocation = check.checked;
      } finally { check.checked = skill.model_invocation; }
    });
    const label = el('b', 'raw', name);
    label.title = name;
    const open = button('icon', tr('Open folder'), icon('folderOpen'));
    open.onclick = busy(() => act('open'));
    const copy = button('icon', tr('Copy folder'), icon('copy'));
    copy.onclick = busy(async () => {
      await act('copy');
      toast(tr('Folder copied: $1', name));
    });
    const remove = button('icon skill-delete', tr('Delete'), icon('trash'));
    remove.onclick = busy(async () => {
      const note = tr('Move the skill folder and all its files to the Trash.');
      if (!await confirmDialog(tr('Delete “$1”?', name), note, tr('Delete'), { danger: true }) || !current()) return;
      await act('delete', { confirm: true });
      toast(tr('Deleted “$1”', name));
      if (!current()) return;
      loadCommands(project.path);
      await load();
    });
    item.append(check, label, el('span', 'raw', description), open, copy, remove);
    return item;
  }
};
