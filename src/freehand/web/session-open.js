// A selection is tentative until its history arrives. Keep the displayed conversation live in the meantime.
let pendingSession = null;

function cancelSessionOpen() {
  pendingSession?.controller.abort();
  pendingSession = null;
}

function reloadCurrentSession(id) {
  // A reconnect must not override a newer selection. Recover the old session only if that selection fails.
  if (view.session !== id) return;
  if (pendingSession) pendingSession.reload = id;
  else guard(openSession)(id);
}

function openSession(id, carry = false, onOpen) {
  if (pendingSession?.id === id) return pendingSession.promise;
  clearTimeout(changedTimer);  // Cancel the old file refresh without disconnecting the displayed conversation.
  const request = { id, controller: new AbortController(), reload: pendingSession?.reload };
  cancelSessionOpen();
  pendingSession = request;
  request.promise = fetchSession(request, carry, onOpen);
  return request.promise;
}

async function fetchSession(request, carry, onOpen) {
  const { id, controller } = request;
  const focusStart = document.activeElement;
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const data = await api(`/api/sessions/${id}?page=recent`, undefined, controller.signal);
    // Even an aborted fetch can finish parsing a response already received.
    if (pendingSession !== request) return false;
    if (!data?.asset_ticket) {
      throw new Error("This page is from a server that does not issue session tickets; reload it.");
    }
    if (data.state?.id !== id || !Array.isArray(data.history)) throw new Error("The request failed.");
    return displaySession(id, data, carry, focusStart, onOpen);
  } catch (err) {
    if (pendingSession !== request) return false;
    pendingSession = null;
    if (request.reload && request.reload !== id) reloadCurrentSession(request.reload);
    if (controller.signal.aborted) throw new Error("Opening the conversation timed out. Select it again to retry.");
    throw err;
  } finally {
    clearTimeout(timer);
    if (pendingSession === request) pendingSession = null;
  }
}
