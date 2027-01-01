// This view shares rows and drafts with the recent list, but never applies its activity or pin ranking.
function initConversationTree() {
  const root = $("sessions"), groups = $("tree-groups"), composer = $("composer");
  const views = root.querySelector(".session-views");
  const folded = new Set(recall("freehand.treeFolded", []));
  const pendingMerges = recall("freehand.treePendingMerge", {});
  const scroll = {list: 0, tree: 0, workflow: 0};
  let nodes = new Map(), lastOpened = null, drag = null, hover, timer, animation, velocity = 0;
  const save = () => keep("freehand.treeFolded", [...folded]);
  const projectKey = p => `project:${p.path || ""}`;
  const panels = {list: $("projects"), tree: $("conversation-tree"), workflow: $("workflow")};
  function placeViewSwitch(active) {
    const tools = panels[view.sidebar].querySelector(".side-tools");
    if (views.parentNode === tools) return;
    tools.prepend(views);
    // Hiding the previous heading drops focus, even when the button itself is reused.
    if (views.contains(active)) active.focus({preventScroll: true});
  }
  const updateButtons = () => {
    for (const name of Object.keys(panels)) {
      $(name + "-view").setAttribute("aria-pressed", String(view.sidebar === name));
    }
  };
  view.sidebar = recall("freehand.treeView", false) ? "tree" : "list";
  if (recall("freehand.waterfall", false)) view.sidebar = "workflow";
  updateButtons();
  const switchTo = guard(async name => {
    if (name === view.sidebar) return;
    scroll[view.sidebar] = root.scrollTop;
    view.sidebarPage = null;
    view.sidebar = name;
    if (name !== "list") {
      lastOpened = null;
      cancelSearch();
      find.parentNode.hidden = true;
      find.value = view.filter = "";
    }
    keep("freehand.waterfall", name === "workflow");
    if (name !== "workflow") keep("freehand.treeView", view.tree);
    updateButtons();
    if (name === "workflow") drawSessions();
    else await loadOverview();
    if (name === view.sidebar) root.scrollTop = scroll[name];
  });
  for (const name of Object.keys(panels)) {
    const button = $(name + "-view");
    button.prepend(icon(name === "list" ? "menu" : name));
    button.onclick = () => switchTo(name);
  }
  $("tree-add").append(icon("plus"));
  $("tree-add").onclick = () => $("add-project").click();

  const labels = {pencil: "Unsent draft", mergePending: "Pending merge into main", checkCircle: "Finished, unread",
    failed: "Conversation failed", waiting: "Waiting for conversation to finish", running: "Running"};
  const statusOrder = Object.keys(labels);
  // Sync belongs to this conversation's branch, never to its folded descendants.
  const kinds = statusOrder.filter(kind => kind !== "mergePending");
  function states(s) {
    // Folding can redraw the tree after an idle event but before the new overview arrives.
    const current = s.id === view.session && view.state?.id === s.id;
    const busy = current ? atWork(view.state) : s.busy;
    const waiting = current ? view.state.queued_messages?.some(e => e.mode === "wait") : s.waiting;
    const unread = !busy && unreadRow(s);
    return {pencil: Number(hasDraft(s.id)), waiting: Number(!!waiting),
      checkCircle: Number(unread && s.status !== "failed"),
      failed: Number(unread && s.status === "failed"), running: Number(busy)};
  }
  function mergeChanged(id, pending, incoming) {
    const previous = pendingMerges[id];
    if (Boolean(previous) === pending && (!pending || previous.incoming === incoming)) return;
    if (pending) pendingMerges[id] = {incoming}; else delete pendingMerges[id];
    keep("freehand.treePendingMerge", pendingMerges);
    const node = view.tree && nodes.get(id);
    if (node) {
      // Main can advance without changing the pending label. Refresh both arrows in that case too.
      node.row.querySelector(".tree-status.mergePending")?.remove();
      showStatus(node);
    }
  }
  function showStatus(node) {
    if (node.s?.empty) return;
    const {row, own, total, id, count} = node, closed = count && folded.has(id);
    const counts = closed ? total : own;
    let after = row.querySelector(".meta") || row.querySelector(".name");
    for (const kind of statusOrder) {
      const sync = kind === "mergePending";
      const n = sync ? pendingMerges[id] : counts?.[kind];
      let mark = row.querySelector(".tree-status." + kind);
      if (!n) { mark?.remove(); continue; }
      const title = labels[kind] + (closed && !sync ? ` (${n})` : "");
      if (mark?.dataset.label !== title) {
        mark?.remove();
        mark = el("span", "tree-status " + kind);
        mark.dataset.label = mark.title = title;
        mark.setAttribute("aria-label", title);
        mark.setAttribute("role", "img");
        mark.append(sync ? mainlineIcon(false, n.incoming) : icon(kind));
        // Keep the rotation in phase across overview refreshes, like the recent list's working dot.
        if (kind === "running") mark.style.animationDelay = `-${Date.now() % 1000}ms`;
        after.after(mark);
      }
      after = mark;
    }
  }
  function update(node, next) {
    // Only touch the affected marks: the row may be focused, a menu anchor or a native drag source.
    const previous = node.own, changed = kinds.filter(k => next[k] !== previous[k]);
    if (!changed.length) return;
    node.own = next;
    for (let p = node; p; p = p.parent) {
      for (const k of changed) p.total[k] += next[k] - previous[k];
      if (p === node || folded.has(p.id)) showStatus(p);
    }
  }
  function draftChanged(id) {
    const node = nodes.get(id);
    // Attachment arrays are mutated in place before the composer saves them. Compare with the rendered state.
    if (!node) return;
    const pencil = Number(hasDraft(id));
    if (node.own.pencil !== pencil) update(node, {...node.own, pencil});
  }
  addEventListener("freehand-state", () => {
    const node = view.tree && nodes.get(view.session);
    if (node && view.state?.id === node.id) update(node, states(node.s));
  });
  function expandProject(project) {
    if (folded.delete(projectKey(project))) save();
  }
  function toggle(id, row) {
    if (row.matches(".proj-head") && !folded.has(id)) keepProjectHeader(row);
    if (folded.has(id)) folded.delete(id); else folded.add(id);
    save();
    drawSessions();
  }
  function bindFolding(row, id) {
    row.setAttribute("aria-expanded", String(!folded.has(id)));
    row.setAttribute("aria-keyshortcuts", "ArrowLeft ArrowRight");
    row.addEventListener("keydown", e => {
      if (e.target !== row || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.isComposing) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      if (folded.has(id) !== (e.key === "ArrowLeft")) toggle(id, row);
    });
  }
  function inFlow() {
    return Boolean(view.state?.workflow_stage || (view.tree && nodes.get(view.session)?.inFlow));
  }
  function menu(id, reminder) {
    const node = nodes.get(id);
    if (!node) return [];
    const items = node.project.missing || node.inFlow ? [] : [["New child conversation", () => newChild(node)]];
    if (!node.own.running && !node.own.checkCircle && !node.own.failed) items.push(reminder);
    return items;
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
  function underlineLimits() {
    const {treeMinutes = 60, treeClicks = 8} = recall("freehand.appearance", {});
    return {treeMinutes, treeClicks};
  }
  function underlines(selected) {
    if (!view.tree) return;
    const clicks = recall("freehand.treeClicks", {total: 0, last: {}});
    if (selected) {
      clicks.last[selected] = ++clicks.total;
      keep("freehand.treeClicks", clicks);
    }
    const {treeMinutes, treeClicks} = underlineLimits(), now = Date.now() / 1000;
    for (const {row, id, s, own} of nodes.values()) {
      if (s.empty) continue;
      // While running, updated can be an intermediate save rather than the end of a turn.
      if (!selected && !own.running && s.updated) {
        const age = Math.max(0, now - s.updated) / (treeMinutes * 60);
        row.style.setProperty("--tree-time", Math.max(0, 1 - age));
      }
      if (clicks.last[id]) {
        const other = clicks.total - clicks.last[id];
        row.style.setProperty("--tree-click", Math.max(0, 1 - other / treeClicks));
      }
    }
  }
  async function editEmpty(project, action, fields = {}) {
    let {id} = fields;
    try {
      const result = await api("/api/tree/node", {project: project.path, action, ...fields,
        revision: view.overview.tree_revision});
      if (action === "create") {
        id = result.created_id;
        folded.delete(fields.parent || projectKey(project));
      }
      if (action === "delete") {
        folded.delete(id);
        if (view.projectView?.nodeId === id) clearSession();
      }
      save();
    } finally { await loadOverview(); }
    if (view.tree) nodes.get(id)?.row.focus();
  }
  function emptyRow({s, id, project}, meta) {
    const row = el("div", "row tree-empty");
    const name = el("span", "name");
    name.append(s.title ? el("span", "raw", s.title) : "Empty node");
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.title = s.title || "Empty node";
    const rename = guard(async () => {
      const title = await askText("Rename node", "", name.textContent);
      if (title) await editEmpty(project, "rename", {id, title});
    });
    const remove = guard(async () => {
      if (s.flow) return freehandWorkflow.remove(project.path, id, s.title);
      if (await confirmDialog("Delete this node?", "Its children will move up one level.", "Delete", {danger: true})) {
        await editEmpty(project, "delete", {id});
      }
    });
    const more = button("more", "Node menu", "x", () => popMenu(more, [["Rename", rename], ["Delete", remove]]));
    more.dataset.menu = `node:${id}`;
    row.append(name, el("span", "meta", meta), more);
    row.onclick = () => {
      row.focus({preventScroll: true});
      return freehandProject.select(project, id);
    };
    bindRowKeys(row, row.onclick);
    name.ondblclick = rename;
    row.oncontextmenu = e => { e.preventDefault(); closeMenus(); more.click(); };
    return row;
  }
  function typeIcon(s) {
    const [kind, label] = s.flow ? ["treeFlow", "Flow node"] : s.empty ? ["diamond", "Empty node"]
      : s.bot_enabled ? ["treeBot", "Bot"] : ["treeChat", "Conversation"];
    const mark = el("span", "tree-kind");
    // The icon lives inside the raw conversation name, outside the translation observer.
    mark.title = freehandI18n.tr(label);
    mark.setAttribute("role", "img");
    mark.setAttribute("aria-label", mark.title);
    mark.append(icon(kind));
    return mark;
  }
  function botChanged(id, enabled) {
    const node = nodes.get(id);
    if (!node) return;
    node.s.bot_enabled = enabled;
    node.row.querySelector(".tree-kind").replaceWith(typeIcon(node.s));
  }
  function makeRow(node) {
    const {s, id, project, count} = node, closed = count && folded.has(id);
    const meta = closed ? String(count) : "";
    const row = s.empty ? emptyRow(node, meta) : sessionRow({...s, pinned: false}, meta, underlines);
    row.querySelector(".dot, .draft")?.remove();
    row.dataset.sid = id;
    row.classList.add("tree-row");
    row.querySelector(".name").prepend(typeIcon(s));
    if (count) {
      bindFolding(row, id);
      const label = closed ? "Expand child conversations" : "Collapse child conversations";
      const fold = button("chev", label, "tree-fold", () => {
        // Restore the row rather than its menu button when the sidebar redraws.
        row.focus({preventScroll: true});
        toggle(id, row);
      });
      fold.setAttribute("aria-expanded", String(!closed));
      row.prepend(fold);
    }
    if (!project.missing && !node.inFlow) {
      const more = row.querySelector(".x");
      if (s.empty) {
        more.before(button("diamond", "New child empty node", "tree-new-empty",
          guard(() => editEmpty(project, "create", {parent: id}))));
      }
      more.before(button("plus", "New child conversation", "tree-new", () => newChild(node)));
    }
    dragSource(row, node);
    dropTarget(row, node);
    return row;
  }
  // Replacing a pressed row before mouseup makes the browser discard the click. Coalesce redraws until release.
  let pressed = null, deferred = false;
  groups.addEventListener("pointerdown", e => {
    if (e.isPrimary && e.button === 0 && e.target.closest(".tree-row, .proj-head")) pressed = e.pointerId;
  });
  function release(e) {
    if (pressed === null || (e.pointerId != null && e.pointerId !== pressed)) return;
    pressed = null;
    if (deferred) {
      deferred = false;
      setTimeout(drawSessions, 0);  // Let the click following pointerup reach its original target.
    }
  }
  addEventListener("pointerup", release, true);
  addEventListener("pointercancel", release, true);
  addEventListener("blur", release);
  groups.addEventListener("dragstart", release);
  function markEmptySelection() {
    const row = nodes.get(view.projectView?.nodeId)?.row;
    if (!row) return;
    row.classList.add("current");
    row.setAttribute("aria-current", "page");
  }
  function showDraft() {
    // The pending overview will render fresh rows. Don't rebuild the old tree just to clear one highlight.
    const node = nodes.get(lastOpened);
    lastOpened = null;
    if (node) {
      node.row.classList.remove("current");
      node.row.removeAttribute("aria-current");
      update(node, states(node.s));
    }
    const previous = groups.querySelector(".tree-empty.current");
    previous?.classList.remove("current");
    previous?.removeAttribute("aria-current");
    markEmptySelection();
    for (const box of groups.children) box.classList.toggle("here", box.projectPath === view.cwd);
  }
  const emptyCounts = () => Object.fromEntries(kinds.map(k => [k, 0]));
  function projectNodes(project) {
    const id = projectKey(project);
    const top = {id, project, count: 0, depth: 0, total: emptyCounts()};
    const ordered = [];
    // The server sends parents before their children, including children promoted past archived rows.
    const entries = [...project.sessions];
    for (const item of project.empty_nodes || []) entries.splice(item.index, 0, {...item, empty: true});
    for (const s of entries) {
      const parent = nodes.get(s.parent) || top;
      if (!s.empty && !(s.id in seen)) markSeen(s.id, s.updated);
      const own = s.empty ? emptyCounts() : states(s);
      const n = {id: s.id, s, project, parent, count: 0, own, total: {...own}, depth: parent.depth + 1};
      n.inFlow = Boolean(s.flow || parent.inFlow);
      nodes.set(n.id, n);
      ordered.push(n);
    }
    for (let i = ordered.length - 1; i >= 0; i--) {
      const n = ordered[i];
      n.parent.count += n.count + 1;
      for (const k of kinds) n.parent.total[k] += n.total[k];
    }
    return { top, ordered };
  }

  function render() {
    if (pressed !== null) { deferred = true; return; }
    if (!view.session) lastOpened = null;
    const data = view.overview;
    if (data?.tree_revision === undefined) return;
    nodes = new Map();
    const content = document.createDocumentFragment();
    const projects = sessionGroups(data).filter(p => p.path || p.count || p.archived);
    let reveal;
    for (const project of projects) {
      const { top, ordered } = projectNodes(project);
      const id = top.id;
      const selected = nodes.get(view.session);
      if (selected?.project === project && lastOpened !== selected.id) {
        for (let p = selected.parent; p; p = p.parent) folded.delete(p.id);
        lastOpened = selected.id;
        reveal = selected;
        save();
      }
      const open = !project.unloaded && !folded.has(id);
      const box = el("section", "proj" + (project.path === view.cwd ? " here" : "") + (open ? " open" : ""));
      box.projectPath = project.path;
      const head = projectHead(project, open, () => toggle(id, head));
      if (project.path && !project.missing && !project.unloaded) {
        head.querySelector(".tools").prepend(button("diamond", "New empty node", "tree-add-empty",
          guard(() => editEmpty(project, "create"))));
      }
      if (!project.unloaded) bindFolding(head, id);
      top.row = head;
      if (!open && top.count) showStatus(top);
      box.append(projectBar(head));
      if (project.path) dragSource(head, top);
      dropTarget(head, top);
      top.box = el("div", "tree-children");
      top.box.hidden = !open;
      box.append(top.box);
      if (!ordered.length) {
        top.box.append(el("div", "none", project.archived ? "Only archived sessions" : "No sessions yet"));
      }
      for (const n of ordered) {
        n.row = makeRow(n);
        showStatus(n);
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
    underlines();
    markEmptySelection();
    groups.replaceChildren(content);
    if (reveal) reveal.row.scrollIntoView({block: "nearest"});
  }

  function dragSource(row, node) {
    if (node.inFlow) return;
    row.draggable = true;
    row.ondragstart = e => {
      drag = {node, revision: view.overview.tree_revision};
      view.treeDragging = true;
      e.dataTransfer.effectAllowed = node.s && !node.s.empty ? "copyMove" : "move";
      if (node.s?.empty) e.dataTransfer.setData("application/x-freehand-empty", node.id);
      else if (node.s) e.dataTransfer.setData("application/x-freehand-conversation", node.id);
      else e.dataTransfer.setData("application/x-freehand-project", "project");
    };
    row.ondragend = endDrag;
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
      if (!drag) return;
      const {node} = drag;
      if (node.s) {
        if (node.project.path !== n.project.path) return;
        for (let p = n; p; p = p.parent) if (p === node) return;
      } else if (n.s || !n.project.path || node === n) return;
      const rect = row.getBoundingClientRect(), at = (e.clientY - rect.top) / rect.height;
      const placement = !node.s ? (at < .5 ? "before" : "after")
        : !n.s ? "root" : at < .25 ? "before" : at > .75 ? "after" : "inside";
      const parent = placement === "inside" ? n : n.parent;
      if (parent?.inFlow) return unhighlight();
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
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
          if (n.s) row.querySelector(".meta").textContent = "";
          showStatus(n);
          save();
        }, 600);
      }
    };
    row.ondragleave = e => { if (hover === row && !row.contains(e.relatedTarget)) unhighlight(); };
    row.ondrop = guard(async e => {
      if (!drag || hover !== row) return;
      e.preventDefault();
      const {node, revision} = drag, placement = row.dataset.drop;
      const move = node.s ? {id: node.id, target: n.id, project: n.project.path}
        : {kind: "project", id: node.project.path, target: n.project.path};
      endDrag();
      try {
        await api("/api/tree/move", {...move, placement, revision});
        if (placement === "inside" || placement === "root") { folded.delete(n.id); save(); }
      } finally { await loadOverview(); }
    });
  }

  function attach(ref) {
    if (draftQuotes(input.value).some(token => token.conversation === ref.conversation)) return;
    insertQuote(rememberQuote(ref.name, ref.conversation));
  }
  composer.addEventListener("dragover", e => {
    if (!drag?.node.s || drag.node.s.empty) return;
    e.preventDefault();
    const ok = !input.disabled && view.cwd === drag.node.project.path;
    e.dataTransfer.dropEffect = ok ? "copy" : "none";
    composer.classList.toggle("drop", ok);
  });
  composer.addEventListener("dragleave", e => {
    if (drag && !composer.contains(e.relatedTarget)) composer.classList.remove("drop");
  });
  composer.addEventListener("drop", e => {
    if (!drag?.node.s || drag.node.s.empty) return;
    e.preventDefault();
    const {node} = drag;
    endDrag();
    if (input.disabled) return;
    if (view.cwd !== node.project.path) return toast("Only conversations in this project can be referenced");
    attach({conversation: node.id, name: titlePreview(node.s) || node.id});
  });
  function chip(ref) {
    // A native button prevents starting a text selection on a conversation title.
    const box = el("span", "conversation-chip"), open = el("span", "reference");
    box.dataset.conversation = ref.id;
    open.setAttribute("role", "button");
    open.tabIndex = 0;
    open.title = ref.title || ref.id;
    open.append(icon("tree"), el("span", "raw", open.title));
    open.onclick = guard(event => {
      const sel = getSelection();
      if (event.detail && !sel.isCollapsed && sel.containsNode(open, true)) return;
      return openSession(ref.id);
    });
    open.onkeydown = event => {
      if (event.defaultPrevented || (event.key !== "Enter" && event.key !== " ")) return;
      event.preventDefault();
      open.click();
    };
    box.append(open);
    return box;
  }
  async function confirmDelete(id, title) {
    let confirmation = null;
    const extra = done => {
      const group = el("div"), panel = el("section", "tree-cleanup");
      group.append(el("p", "", "The conversation will move to Freehand's trash."));
      if (nodes.get(id)?.count) group.append(el("p", "", "Child conversations will be kept and moved up one level."));
      panel.setAttribute("aria-live", "polite");
      group.append(panel);
      const review = async () => {
        confirmation = null;
        panel.replaceChildren(el("p", "", "Checking the working folder…"));
        let data;
        try { data = await api(`/api/sessions/${id}/tree-delete-preview`, {}); }
        catch { data = {reason: "Cannot safely verify the worktree and its conversations."}; }
        panel.replaceChildren();
        if (data.path) {
          const label = el("label"), check = el("input");
          check.type = "checkbox";
          check.disabled = !data.confirmation;
          check.onchange = () => { confirmation = check.checked ? data.confirmation : null; };
          label.append(check, el("span", "", "Also delete the associated worktree"));
          const hg = data.vcs === "mercurial", bookmark = hg && data.bookmark && data.bookmark !== "(none)";
          const ref = el("div", "tree-ref");
          ref.append(el("span", "", hg ? bookmark ? "Hg bookmark" : "Hg branch" : "Git branch"),
            el("strong", "raw", (bookmark ? data.bookmark : data.branch) || "—"));
          panel.append(label, ref, el("code", "", data.path));
          if (data.confirmation) {
            if (!hg) panel.append(el("p", "", "Git-ignored files will be deleted with the worktree."));
            panel.append(el("p", "", hg
              ? "The Share and its local bookmarks will move to the system Trash. Shared commits stay."
              : "The branch or bookmark stays. Restoring the conversation won't restore the worktree."));
          }
        }
        if (data.reason) {
          panel.append(el("p", "tree-reason", data.reason));
          const head = el("div", "tree-usage"), retry = el("button", "", "Check again");
          retry.type = "button";
          retry.onclick = review;
          const users = data.occupants || [];
          if (users.length) {
            head.append(el("strong", "", "Other conversations using this worktree"), el("span", "", users.length));
          }
          head.append(retry);
          panel.append(head);
          if (!users.length) return;
          const list = el("div", "tree-occupants");
          for (const user of users) {
            const link = el("button"), name = el("span", "raw", user.title);
            link.type = "button";
            link.onclick = guard(async () => { done(false); await openSession(user.id); });
            const status = {idle: "Idle", running: "Running", failed: "Failed / interrupted"}[user.status];
            link.append(name, el("small", user.status, status));
            if (user.archived) link.append(el("small", "", "Archived"));
            list.append(link);
          }
          panel.append(list);
        }
      };
      void review();
      return group;
    };
    const sure = await confirmDialog("Delete this session?", `“${title || id}”`, "Delete", {danger: true, extra});
    return sure ? {confirmation} : null;
  }
  return {render, showDraft, switchTo, expandProject, placeViewSwitch, inFlow, menu, attach, chip, draftChanged,
    mergeChanged, botChanged, confirmDelete, underlineLimits, underlines};
}
