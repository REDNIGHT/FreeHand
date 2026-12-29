// Suggestions come from successful creations in this browser, never from the project's branch list.
window.freehandBranchPrefix = ({ tr, button }) => {
  const key = 'freehand.branchPrefixes';
  const common = ['feat', 'feature', 'features', 'fix', 'bugfix', 'hotfix', 'refactor', 'perf', 'optimize',
    'style', 'ui', 'ux', 'docs', 'test', 'chore', 'build', 'ci', 'release', 'revert', 'merge', 'sync', 'update',
    'upgrade', 'deps', 'dev', 'experiment', 'wip', 'temp', 'task'];

  function remember(prefix) {
    if (prefix) keep(key, [prefix, ...recall(key, []).filter(name => name !== prefix)]);
  }

  function attach(field, choose) {
    const host = el('span', 'draft-prefix');
    const arrow = button('prefix-toggle', tr('Choose a prefix', '选择前缀'), icon('down'));
    arrow.tabIndex = -1;
    host.append(field, arrow);
    field.setAttribute('role', 'combobox');
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-controls', 'draft-prefix-list');
    field.setAttribute('aria-expanded', 'false');

    function show() {
      closeMenus();
      const query = field.value.trim().toLowerCase();
      const recent = recall(key, []);
      const pop = el('div', 'pop draft-prefix-menu');
      pop.id = 'draft-prefix-list';
      pop.setAttribute('role', 'listbox');
      const group = (heading, names) => {
        if (!query && names.length) pop.append(el('div', 'sub', heading));
        for (const name of names) {
          if (!name.toLowerCase().startsWith(query)) continue;
          const option = button('', '', name);
          option.id = `prefix-${pop.childElementCount}`;
          option.tabIndex = -1;
          option.setAttribute('role', 'option');
          option.onclick = () => {
            closeMenus();
            choose(name);
            field.focus();
          };
          pop.append(option);
        }
      };
      group(tr('Recently used', '最近使用'), recent);
      group(tr('Common prefixes', '常用前缀'), common.filter(name => !recent.includes(name)));
      if (!pop.childElementCount) return;
      view.menuFrom = field;
      field.setAttribute('aria-expanded', 'true');
      document.body.append(pop);
      const box = host.getBoundingClientRect();
      const below = innerHeight - box.bottom;
      const down = below >= Math.min(280, pop.offsetHeight) + 12 || below >= box.top;
      pop.style.maxHeight = `${Math.min(280, (down ? below : box.top) - 12)}px`;
      pop.style.left = `${Math.max(8, Math.min(box.left, innerWidth - pop.offsetWidth - 8))}px`;
      pop.style.top = `${down ? box.bottom + 4 : box.top - pop.offsetHeight - 4}px`;
      watchMenu(pop, host);
      const cleanup = pop._cleanup;
      pop._cleanup = () => { field.removeAttribute('aria-activedescendant'); cleanup(); };
    }

    arrow.onclick = () => {
      field.focus();
      if (view.menuFrom === field) closeMenus(); else show();
    };
    field.addEventListener('input', show);
    field.onkeydown = event => {
      if (composing(event)) return;
      const selected = $(field.getAttribute('aria-activedescendant'));
      if (event.key === 'Enter' && selected) {
        event.preventDefault();
        selected.click();
      }
      if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      if (view.menuFrom !== field) show();
      const options = [...document.querySelectorAll('#draft-prefix-list button')];
      if (!options.length) return;
      const at = options.indexOf(selected);
      const next = event.key === 'ArrowDown' ? at + 1 : selected ? at - 1 : -1;
      const item = options.at(next % options.length);
      selected?.removeAttribute('aria-selected');
      field.setAttribute('aria-activedescendant', item.id);
      item.setAttribute('aria-selected', 'true');
      item.scrollIntoView({ block: 'nearest' });
    };
    return host;
  }

  return { attach, remember };
};
