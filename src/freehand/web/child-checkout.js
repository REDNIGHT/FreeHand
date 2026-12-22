window.freehandCheckoutSuffix = (prefix, names, ref, refs) => {
  let next = 1;
  for (const [head, choices] of [[prefix, names], [ref, refs]]) {
    for (const name of choices) {
      if (!name.startsWith(head + '-')) continue;
      const n = name.slice(head.length + 1);
      if (/^\d+$/.test(n) && Number.isSafeInteger(+n)) next = Math.max(next, +n + 1);
    }
  }
  return String(next).padStart(2, '0');
};

// Only the new-worktree button on an unsent child asks for a parent checkout.
window.freehandChildCheckout = ({ tr, button, p, tree, source, names, stem, namedBranch, parentBranch }) => {
  const hg = p.hg;
  const prefix = stem.replace(/[^\p{L}\p{N}_.-]+/gu, '-');
  const ref = !source.branch || ['main', 'master', 'default', 'local-dev'].includes(source.branch)
    ? prefix : source.branch;
  const refs = hg ? [...(p.branches || []).map(b => b.branch), ...(tree.refs?.bookmarks || []).map(b => b.bookmark)]
    : p.names;
  const suffix = window.freehandCheckoutSuffix(prefix, names, ref, refs);
  const base = p.explicitTree ? tree : source;
  const parentSource = base === source ? source : undefined;
  const here = hg && parentSource ? { ...source, branch: namedBranch, parent_branch: parentBranch,
    bookmark: source.branch !== namedBranch ? source.branch : '' } : base;
  return window.freehandWorktreeForm({ tr, button, hg, source: here, prefix, ref, suffix, child: true, parentSource });
};
