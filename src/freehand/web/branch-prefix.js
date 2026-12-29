// Suggestions come from successful creations in this browser, never from the project's branch list.
window.freehandBranchPrefix = ({ tr, button }) => {
  const key = 'freehand.branchPrefixes';
  const common = ['feat', 'feature', 'features', 'fix', 'bugfix', 'hotfix', 'refactor', 'perf', 'optimize',
    'style', 'ui', 'ux', 'docs', 'test', 'chore', 'build', 'ci', 'release', 'revert', 'merge', 'sync', 'update',
    'upgrade', 'deps', 'dev', 'experiment', 'wip', 'temp', 'task'];

  function remember(prefix) {
    if (prefix) keep(key, [prefix, ...recall(key, []).filter(name => name !== prefix)]);
  }

  function choices(list, query, choose) {
    const recent = recall(key, []);
    const group = (heading, names) => {
      if (!query && names.length) list.append(el('div', 'sub', heading));
      for (const name of names) {
        if (!name.toLowerCase().startsWith(query)) continue;
        const option = button('', name, name);
        option.tabIndex = -1;
        option.onclick = () => choose(name);
        list.append(option);
      }
    };
    group(tr('Recently used', '最近使用'), recent);
    group(tr('Common prefixes', '常用前缀'), common.filter(name => !recent.includes(name)));
  }

  return { choices, remember };
};
