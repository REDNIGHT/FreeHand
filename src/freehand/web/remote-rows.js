// Project rows manage repository addresses without a branch selection.
window.freehandRemoteRows = ({ pane, data, op, iconButton, danger, preview }) => {
  const { tr } = freehandI18n;
  const expected = data.remotePanel, hg = data.vcs === 'hg';
  const list = el('div', 'remote-list');
  pane.append(list);
  for (const item of expected.items) {
    const { name, address } = item;
    const entry = el('div', 'remote-entry');
    entry.dataset.name = name;
    const submit = (action, extra) => op(action, { confirm: true, name, expected, ...extra });
    const alias = el('span', 'remote-alias raw', name);
    alias.title = name;
    const title = el('div', 'remote-title');
    title.append(icon('cloud'), alias);
    const tools = el('div', 'remote-tools');
    const duplicate = iconButton('copy', tr('Copy link address'), () => copy(address), 'remote-copy');
    duplicate.disabled = !address;
    if (expected.branch !== undefined) {
      const push = expected.push === name, pull = expected.pull === name, both = push && pull;
      entry.dataset.selected = both ? 'both' : push ? 'push' : pull ? 'pull' : '';
      const choose = direction => submit('remote-select', { direction });
      const left = iconButton('check', tr('Use for push and pull'), () => choose('both'), 'remote-both');
      left.setAttribute('aria-pressed', String(both));
      left.disabled = !expected.branch;
      for (const direction of ['push', 'pull']) {
        const send = direction === 'push';
        const label = send ? tr('Set push destination') : tr('Set pull source');
        const button = iconButton(direction + 'Arrow', label, () => choose(direction), 'remote-' + direction);
        button.setAttribute('aria-pressed', String(send ? push : pull));
        button.disabled = !expected.branch;
        tools.append(button);
      }
      entry.append(left);
      tools.append(el('span', 'remote-divider'), duplicate);
    } else {
      const warning = tr('This affects all branches and worktrees using this remote.');
      const edit = iconButton('pencil', tr('Edit'), async () => {
        const url = await askText(tr('Remote URL'), `${name}\n${warning}`, address, { action: tr('Save') });
        if (url && url !== address) await submit('remote-edit', { url });
      }, 'remote-edit');
      edit.disabled = !item.editable;
      const remove = iconButton('trash', tr('Remove'), async () => {
        const note = hg ? address : tr('Local branches and commits are kept.');
        const title = hg ? tr('Remove path?') : tr('Remove remote?');
        if (await danger(title, `${name}\n${note}\n${warning}`, tr('Remove'))) {
          await submit('remote-remove', hg ? { url: item.url, mainPaths: true } : {});
        }
      }, 'remote-remove');
      tools.append(edit, duplicate, remove);
    }
    const url = el('div', 'remote-address raw', address || tr('Unavailable'));
    url.title = address;
    if (item.pushAddress && item.pushAddress !== address) {
      url.title = `${tr('Push')}: ${item.pushAddress}\n${tr('Pull')}: ${address}`;
    }
    entry.append(title, tools, url);
    if (preview) preview(entry, item);
    entry.onpointerdown = e => {
      if (e.pointerType === 'touch' && !e.target.closest('button')) {
        entry.querySelector('button:enabled')?.focus({ preventScroll: true });
      }
    };
    list.append(entry);
  }
};
