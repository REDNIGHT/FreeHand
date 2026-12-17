// This view shares rows and drafts with the recent list, but never applies its activity or pin ranking.
function initConversationTree() {
  const root = $("sessions"), groups = $("tree-groups"), composer = $("composer");
  const folded = new Set(recall("freehand.treeFolded", []));
  const scroll = [0, 0];
  let nodes = new Map(), lastOpened = null, drag = null, hover, timer, animation, velocity = 0;
  const save = () => keep("freehand.treeFolded", [...folded]);
  const projectKey = p => `project:${p.path || ""}`;
  const updateButtons = () => {
    $("list-view").setAttribute("aria-pressed", String(!view.tree));
    $("tree-view").setAttribute("aria-pressed", String(view.tree));
    $("quick").hidden = view.tree;
  };
  view.tree = recall("freehand.treeView", false) === true;
  updateButtons();
  const switchTo = guard(async tree => {
    if (tree === view.tree) return;
    scroll[Number(view.tree)] = root.scrollTop;
    view.tree = tree;
    if (tree) {
      lastOpened = null;
      find.parentNode.hidden = true;
      find.value = view.filter = "";
    }
    keep("freehand.treeView", tree);
    updateButtons();
    await loadOverview();
    if (tree === view.tree) root.scrollTop = scroll[Number(tree)];
  });
  $("list-view").prepend(icon("menu"));
  $("tree-view").prepend(icon("tree"));
  $("list-view").onclick = () => switchTo(false);
  $("tree-view").onclick = () => switchTo(true);
  $("tree-add").append(icon("plus"));
  $("tree-add").onclick = () => $("add-project").click();

  const glyphs = [null, ["pencil", "draft in its input"], ["checkCircle", "Finished, unread"],
    ["failed", "Conversation failed"], ["running", "working"]];
  const rank = s => s.busy ? 4 : s.status === "failed" ? 3 : unreadRow(s) ? 2 : hasDraft(s.id) ? 1 : 0;
  function status(node, level) {
    if (!level) return;
    const [name, title] = glyphs[level], mark = el("span", `tree-status ${name}`);
    mark.title = title;
    mark.setAttribute("aria-label", title);
    mark.setAttribute("role", "img");
    mark.append(icon(name));
    node.append(mark);
  }
  function toggle(id) {
    if (folded.has(id)) folded.delete(id); else folded.add(id);
    save();
    drawSessions();
  }
  function descendants(node, collapse) {
    const pending = [node];
    while (pending.length) {
      const next = pending.pop();
      if (collapse) folded.add(next.id); else folded.delete(next.id);
      pending.push(...next.children);
    }
    save();
    drawSessions();
  }
  function menu(id) {
    const node = nodes.get(id);
    if (!node) return [];
    return [
      ...(!node.project.missing ? [["New child conversation", () => newChild(node)]] : []),
      ...(node.count ? [["Expand descendants", () => descendants(node, false)],
                        ["Collapse descendants", () => descendants(node, true)]] : []),
    ];
  }
  function newChild(node) {
    $("app").classList.remove("nav");
    drawSideButtons();
    if (node.project.path === view.cwd) clearSession(false, node.id);
    else openFolder(node.project.path, node.id);
  }
  function button(name, label, cls, action) {
    const b = el("button", "icon " + cls);
    b.type = "button";
    b.title = label;
    b.setAttribute("aria-label", label);
    b.append(icon(name));
    b.onclick = e => { e.stopPropagation(); action(); };
    return b;
  }
  function makeRow(node) {
    const {s, id, project, count} = node, closed = count && folded.has(id);
    const row = sessionRow({...s, pinned: false}, closed ? String(count) : "");
    row.querySelector(".dot, .draft")?.remove();
    row.dataset.sid = id;
    row.classList.add("tree-row");
    row.draggable = true;
    if (count) {
      row.setAttribute("aria-expanded", String(!closed));
      row.prepend(button(closed ? "chev" : "down", closed ? "Expand conversation" : "Collapse conversation",
                         "tree-fold", () => toggle(id)));
    } else row.prepend(el("span", "tree-fold"));
    if (!project.missing) {
      row.append(button("plus", "New child conversation", "tree-new", () => newChild(node)));
    }
    status(row, closed ? node.level : rank(s));
    row.addEventListener("keydown", e => {
      if (e.target !== row || !count) return;
      if ((e.key === "ArrowLeft" && !closed) || (e.key === "ArrowRight" && closed)) toggle(id);
    });
    row.ondragstart = e => {
      drag = {node, revision: view.overview.tree_revision};
      view.treeDragging = true;
      e.dataTransfer.effectAllowed = "copyMove";
      e.dataTransfer.setData("application/x-freehand-conversation", id);
    };
    row.ondragend = endDrag;
    dropTarget(row, node);
    return row;
  }
  function render() {
    if (!view.session) lastOpened = null;
    const data = view.overview;
    if (data?.tree_revision === undefined) return;
    nodes = new Map();
    const content = document.createDocumentFragment();
    const projects = sessionGroups(data).filter(p => p.path || p.count || p.archived);
    let reveal;
    for (const project of projects) {
      const id = projectKey(project);
      const top = {id, project, children: [], count: 0, level: 0, depth: 0};
      const ordered = [];
      // The server sends parents before their children, including children promoted past archived rows.
      for (const s of project.sessions) {
        const parent = nodes.get(s.parent) || top;
        if (!(s.id in seen)) markSeen(s.id, s.updated);
        const n = {id: s.id, s, project, parent, children: [], count: 0, level: rank(s), depth: parent.depth + 1};
        parent.children.push(n);
        nodes.set(n.id, n);
        ordered.push(n);
        if (n.id === view.session && lastOpened !== n.id) {
          for (let p = parent; p; p = p.parent) folded.delete(p.id);
          lastOpened = n.id;
          reveal = n;
          save();
        }
      }
      for (let i = ordered.length - 1; i >= 0; i--) {
        const n = ordered[i];
        n.parent.count += n.count + 1;
        n.parent.level = Math.max(n.level, n.parent.level);
      }
      const open = !folded.has(id);
      const box = el("section", "proj" + (project.path === view.cwd ? " here" : "") + (open ? " open" : ""));
      const head = projectHead(project, open, () => toggle(id));
      head.setAttribute("aria-expanded", String(open));
      if (!open) status(head, top.level);
      box.append(head);
      dropTarget(head, top);
      top.box = el("div", "tree-children");
      top.box.hidden = !open;
      box.append(top.box);
      if (!ordered.length) {
        top.box.append(el("div", "none", project.archived ? "Only archived sessions" : "No sessions yet"));
      }
      for (const n of ordered) {
        n.row = makeRow(n);
        n.parent.box.append(n.row);
        if (n.count) {
          n.box = el("div", "tree-children" + (n.depth > 6 ? " deep" : ""));
          n.box.hidden = folded.has(n.id);
          n.parent.box.append(n.box);
        }
      }
      content.append(box);
    }
    if (!projects.length) content.append(el("div", "none", "No projects yet"));
    groups.replaceChildren(content);
    if (reveal) reveal.row.scrollIntoView({block: "nearest"});
  }

  function unhighlight() {
    if (hover) delete hover.dataset.drop;
    clearTimeout(timer);
    hover = null;
  }
  function endDrag() {
    if (!drag) return;
    drag = null;
    unhighlight();
    cancelAnimationFrame(animation);
    animation = null;
    composer.classList.remove("drop");
    view.treeDragging = false;
    drawSessions();
  }
  function scrollEdge() {
    root.scrollTop += velocity;
    animation = requestAnimationFrame(scrollEdge);
  }
  root.addEventListener("dragover", e => {
    if (!drag) return;
    const rect = root.getBoundingClientRect();
    velocity = e.clientY < rect.top + 32 ? -6 : e.clientY > rect.bottom - 32 ? 6 : 0;
    if (!animation) scrollEdge();
  });
  root.addEventListener("dragleave", e => { if (!root.contains(e.relatedTarget)) velocity = 0; });
  function dropTarget(row, n) {
    row.ondragover = e => {
      if (!drag || drag.node.project.path !== n.project.path) return;
      for (let p = n; p; p = p.parent) if (p === drag.node) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      const rect = row.getBoundingClientRect(), at = (e.clientY - rect.top) / rect.height;
      const placement = !n.s ? "root" : at < .25 ? "before" : at > .75 ? "after" : "inside";
      if (row === hover && row.dataset.drop === placement) return;
      unhighlight();
      hover = row;
      row.dataset.drop = placement;
      if (n.box?.hidden && (placement === "inside" || placement === "root")) {
        // Keep the native drag source attached while opening a destination.
        timer = setTimeout(() => {
          folded.delete(n.id);
          n.box.hidden = false;
          row.setAttribute("aria-expanded", "true");
          row.querySelector(".tree-fold")?.replaceChildren(icon("down"));
          save();
        }, 600);
      }
    };
    row.ondragleave = e => { if (hover === row && !row.contains(e.relatedTarget)) unhighlight(); };
    row.ondrop = guard(async e => {
      if (!drag || hover !== row) return;
      e.preventDefault();
      const {node, revision} = drag, placement = row.dataset.drop;
      endDrag();
      try {
        await api("/api/tree/move", {id: node.id, target: n.id, project: n.project.path, placement, revision});
        if (placement === "inside" || placement === "root") { folded.delete(n.id); save(); }
      } finally { await loadOverview(); }
    });
  }

  function attach(ref) {
    if (!view.files.some(file => file.conversation === ref.conversation)) view.files.push(ref);
  }
  composer.addEventListener("dragover", e => {
    if (!drag) return;
    e.preventDefault();
    const ok = view.cwd === drag.node.project.path;
    e.dataTransfer.dropEffect = ok ? "copy" : "none";
    composer.classList.toggle("drop", ok);
  });
  composer.addEventListener("dragleave", e => {
    if (drag && !composer.contains(e.relatedTarget)) composer.classList.remove("drop");
  });
  composer.addEventListener("drop", e => {
    if (!drag) return;
    e.preventDefault();
    const {node} = drag;
    endDrag();
    if (view.cwd !== node.project.path) return toast("Only conversations in this project can be referenced");
    attach({conversation: node.id, name: node.s.title || node.id});
    drawThumbs();
    input.focus();
  });
  function chip(ref, index) {
    const box = el("span", "conversation-chip"), open = el("button", "reference");
    open.type = "button";
    open.title = ref.name;
    open.append(icon("tree"), el("span", "", ref.name));
    open.onclick = guard(() => openSession(ref.conversation));
    box.append(open);
    if (index !== undefined) {
      box.append(button("close", "Remove reference", "", () => {
        view.files.splice(index, 1);
        drawThumbs();
        input.focus();
      }));
    }
    return box;
  }
  function split(text) {
    const match = /(?:^|\n\n)<conversation_references>(\[[^<]*\])<\/conversation_references>$/.exec(text);
    if (match) {
      try {
        const refs = JSON.parse(match[1]);
        if (refs.length && refs.every(r => /^[\w-]+$/.test(r.id) && typeof r.title === "string")) {
          const items = refs.map(r => ({conversation: r.id, name: r.title || r.id}));
          return {text: text.slice(0, match.index), items};
        }
      } catch { /* ordinary text */ }
    }
    return {text, items: []};
  }
  return {render, switchTo, menu, attach, chip, split, hasChildren: id => Boolean(nodes.get(id)?.count)};
}
