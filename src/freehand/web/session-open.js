// A selection is tentative until its history arrives. Keep the displayed conversation live in the meantime.
let pendingSession = null;
// Invalidate a waiting project selection as soon as a conversation is chosen, not when its history arrives.
let folderLoad = 0;

function markOpening(request) {
  pendingSession = request;
  // A session can be both pinned and listed, and its row can be redrawn while history is loading.
  for (const button of $("sessions").querySelectorAll('[data-menu^="session:"]')) {
    const row = button.closest(".row");
    if (request && button.dataset.menu === `session:${request.id}`) row.setAttribute("aria-busy", "true");
    else row.removeAttribute("aria-busy");
  }
}

function cancelSessionOpen() {
  if (!pendingSession) return;
  pendingSession.controller.abort();
  markOpening(null);
}

function reloadCurrentSession(id) {
  // A reconnect must not override a newer selection. Recover the old session only if that selection fails.
  if (view.session !== id) return;
  if (pendingSession) pendingSession.reload = id;
  else guard(openSession)(id);
}

function focusSessionInput(id, fromClick, start = document.activeElement) {
  // Leave keyboard navigation in the tree, unless the sidebar closed over the conversation.
  if (input.disabled || (!fromClick && start?.matches(".tree-row") && !sideOver())) return;
  const active = document.activeElement;
  // A refresh can replace the clicked row. Don't take focus from a different control chosen meanwhile.
  const sameRow = fromClick && active?.matches(".row")
    && active.querySelector("[data-menu]")?.dataset.menu === `session:${id}`;
  if (active !== start && active !== document.body && !sameRow) return;
  input.focus({ preventScroll: true });
  if (fromClick) {
    input.setSelectionRange(input.value.length, input.value.length);
    revealLastLine();
  }
}

function openSession(id, options = {}) {
  if (pendingSession?.id === id) {
    if (options.fromClick !== undefined) pendingSession.options.fromClick = options.fromClick;
    return pendingSession.promise;
  }
  ++folderLoad;
  // Re-selecting the visible conversation cancels a slower switch without replacing its live stream.
  if (options.fromClick && view.session === id && !view.reconnecting && !pendingSession?.reload) {
    cancelSessionOpen();
    focusSessionInput(id, true);
    if (seen[id] === MANUAL_UNREAD) {
      markSeen(id);
      drawSessions();
    }
    return Promise.resolve(true);
  }
  clearTimeout(changedTimer);  // Cancel the old file refresh without disconnecting the displayed conversation.
  const request = { id, options, controller: new AbortController(), reload: pendingSession?.reload };
  pendingSession?.controller.abort();
  markOpening(request);
  request.promise = fetchSession(request);
  return request.promise;
}

async function fetchSession(request) {
  const { id, controller, options } = request;
  const focusStart = document.activeElement;
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const restore = options.restoring ? "&restore=1" : "";
    const data = await api(`/api/sessions/${id}?page=recent${restore}`, undefined, controller.signal);
    // Even an aborted fetch can finish parsing a response already received.
    if (pendingSession !== request) return false;
    if (options.restoring && data?.unloaded) return openFolder(null);
    if (!data?.asset_ticket) {
      throw new Error("This page is from a server that does not issue session tickets; reload it.");
    }
    if (data.state?.id !== id || !Array.isArray(data.history)) throw new Error("The request failed.");
    if (data.unloaded) {
      await setProjectLoaded(data.state.project, true);
      if (pendingSession !== request) return false;
    }
    pendingSession = null;  // displaySession redraws the rows with the new selection.
    return displaySession(id, data, focusStart, options);
  } catch (err) {
    if (pendingSession !== request) return false;
    markOpening(null);
    if (request.reload && request.reload !== id) reloadCurrentSession(request.reload);
    if (controller.signal.aborted) {
      const error = new Error("Opening the conversation timed out. Select it again to retry.");
      throw Object.assign(error, { code: "timeout" });
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}
