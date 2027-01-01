// Mirror browser preferences to the authenticated local service. A new HTTP port is not a new person.
(() => {
  const nativeGet = Storage.prototype.getItem, nativeSet = Storage.prototype.setItem;
  const nativeRemove = Storage.prototype.removeItem;
  const known = (key) => key.startsWith("freehand.") || ["folded", "next", "noside"].includes(key);
  const draftKeys = new Set(["freehand.drafts", "freehand.draftImages", "freehand.draftFiles"]);
  const dictionary = new Set([...draftKeys, "freehand.seen", "freehand.commitDrafts", "freehand.treePendingMerge",
    "freehand.hgMainlines"]);
  const isDictionary = key => dictionary.has(key) || key.startsWith("freehand.turnBookmarks.");
  const saved = window.freehandSavedState || {};
  const values = { ...saved };
  let pending = {}, timer = 0, flight = null, sending = null, lastError = "", seq = 0;
  const client = crypto.randomUUID();
  const returns = new Map();  // return ID -> session, retained across failed draft saves
  const imported = new Set(), received = new Set();
  // A failed bootstrap is not an empty database. Do not import a stale browser copy over it.
  const unreadable = new Set(window.freehandSavedState ? [] : draftKeys);
  const storageError = () => {
    if (!unreadable.size) return lastError;
    const tr = window.freehandI18n?.tr || (text => text);
    return `${tr("Not saved yet")} · ${tr("Could not read this file")} (${[...unreadable].join(", ")})`;
  };
  const report = () => window.dispatchEvent(new CustomEvent("freehand-storage", { detail: storageError() }));
  addEventListener("freehand-language", () => { if (unreadable.size) report(); });
  function validDraft(key, value) {
    if (key === "freehand.drafts") return typeof value === "string";
    if (!Array.isArray(value)) return false;
    return value.every(item => typeof item?.name === "string" && (key === "freehand.draftImages"
      ? typeof item.data === "string" : typeof (item.path || item.text) === "string"));
  }
  function draftMap(key, raw) {
    try {
      const data = JSON.parse(raw ?? "{}");
      if (data && typeof data === "object" && !Array.isArray(data)
        && Object.values(data).every(value => validDraft(key, value))) return data;
    } catch { /* Keep the unreadable value intact until it can be read again. */ }
    unreadable.add(key);
    report();
    return null;
  }
  const enqueue = (key, value, old) => {
    if (!known(key) || old === value) return;
    if (isDictionary(key)) {
      try {
        const decode = raw => draftKeys.has(key) ? draftMap(key, raw) : JSON.parse(raw || "{}");
        const before = decode(old), after = decode(value);
        if (!before || !after) return false;
        const delta = pending[key] || {};
        for (const name of new Set([...Object.keys(after), ...Object.keys(before)])) {
          if (JSON.stringify(before[name]) === JSON.stringify(after[name])) continue;
          if (key === "freehand.drafts") delete delta[name];  // Keep the edit order when batching saves.
          delta[name] = after[name] ?? null;
        }
        if (!Object.keys(delta).length) return;
        pending[key] = delta;
      } catch { pending[key] = value; }
    } else pending[key] = value;
    window.freehandDesktop?.saveUIState?.({ [key]: pending[key] }).catch(() => {
      lastError = "Desktop recovery backup could not be saved. Check disk space."; report();
    });
    clearTimeout(timer);
    timer = setTimeout(() => flush(), 150);
  };
  const merge = (older, newer) => {
    const result = { ...older };
    for (const [key, value] of Object.entries(newer)) {
      if (isDictionary(key) && value && typeof value === "object" && result[key]) {
        let previous = result[key];
        if (key === "freehand.drafts") {
          // Spread replaces values in place. Reinsert edits last on retry and pagehide, as in enqueue.
          previous = { ...previous };
          for (const name of Object.keys(value)) delete previous[name];
        }
        result[key] = { ...previous, ...value };
      } else result[key] = value;
    }
    return result;
  };
  async function flush(leaving = false) {
    clearTimeout(timer);
    if (flight && leaving !== true) { const ok = await flight; return ok ? flush() : false; }
    if (unreadable.size && leaving !== true) {
      // A missing damaged copy is not evidence of repair.
      const state = await api("/api/workbench/state").catch(() => null);
      for (const key of unreadable) {
        if (!state || (key in values && !(key in state)) || !draftMap(key, state[key])) break;
        if (key in state) values[key] = state[key];
        unreadable.delete(key);
      }
      if (!unreadable.size) { window.saveDrafts(); report(); }
    }
    // Unloading cannot wait for an older request. Its higher revision covers that request too, in case it dies.
    if (flight && leaving === true) pending = merge(sending, pending);
    // Draft text, attachments and return receipts belong together. Other preferences can still sync.
    const changes = pending;
    pending = {};
    if (unreadable.size) {
      for (const key of draftKeys) if (key in changes) {
        pending[key] = changes[key];
        delete changes[key];
      }
    }
    const receipts = !unreadable.size && returns.size ? Object.fromEntries(returns) : undefined;
    if (!Object.keys(changes).length && !receipts) return !storageError();
    sending = changes;
    const sent = ++seq;
    const request = (async () => {
      const abort = new AbortController();
      const timeout = setTimeout(() => abort.abort(), 15000);
      try {
        const body = JSON.stringify({ changes, client, seq: sent, returns: receipts });
        const response = await fetch("/api/workbench/state", { method: "POST",
          headers: { "Content-Type": "application/json", ...window.freehandAuthHeaders() }, body,
          signal: abort.signal, priority: "high",
          // keepalive has a shared byte quota, not a JavaScript character limit (notably for Chinese drafts).
          keepalive: leaving === true && new Blob([body]).size < 50000 });
        if (!response.ok) throw new Error((await response.json()).error || "Draft storage unavailable");
        for (const id of Object.keys(receipts || {})) {
          returns.delete(id);
          try { localStorage.removeItem(`draftReturn:${id}`); } catch { /* storage disabled */ }
        }
        await window.freehandDesktop?.ackUIState?.(changes);
        if (sent === seq) lastError = "";
      } catch (error) {
        // A pagehide save supersedes the older one; its late failure must not resurrect stale drafts or warnings.
        if (sent === seq) {
          pending = merge(changes, pending);
          const why = error.name === "AbortError" ? "the local service did not respond" : error.message;
          lastError = "Changes have not synced to the local service: " + why
            + ". Retrying automatically; keep this window open or export your draft.";
        }
      } finally { clearTimeout(timeout); }
      if (sent === seq) report();
      return !lastError;  // A successful preferences write can be followed by another even with a draft warning.
    })();
    flight = request;
    await request;
    if (flight === request) { flight = null; sending = null; }
    return !storageError();
  }
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (known(key) && !(key in saved) && !unreadable.has(key)) {
        values[key] = nativeGet.call(localStorage, key);
        if (enqueue(key, values[key], null) !== false) imported.add(key);
      }
    }
    for (const [key, value] of Object.entries(saved)) {
      if (draftKeys.has(key) && !draftMap(key, value)) continue;
      try { nativeSet.call(localStorage, key, value); } catch { /* large attachments live on the server */ }
    }
  } catch { /* memory + the server also work when browser storage is disabled */ }
  Storage.prototype.getItem = function(key) {
    if (this === localStorage && known(String(key)) && key in values) return values[key];
    return nativeGet.call(this, key);
  };
  Storage.prototype.setItem = function(key, value) {
    key = String(key); value = String(value);
    if (this === localStorage && known(key)) {
      const old = values[key] ?? nativeGet.call(this, key);
      if (unreadable.has(key) || enqueue(key, value, old) === false) return;
      values[key] = value;
      try { nativeSet.call(this, key, value); } catch { /* server remains the durable copy */ }
    } else nativeSet.call(this, key, value);
  };
  Storage.prototype.removeItem = function(key) {
    if (this === localStorage && known(key)) {
      if (unreadable.has(key) || enqueue(key, null, values[key]) === false) return;
      delete values[key];
    }
    nativeRemove.call(this, key);
  };
  addEventListener("storage", (event) => {
    if (known(event.key || "")) {
      if (draftKeys.has(event.key) && !draftMap(event.key, event.newValue)) return;
      imported.delete(event.key);
      if (isDictionary(event.key)) received.add(event.key);
      if (event.newValue === null) delete values[event.key]; else values[event.key] = event.newValue;
    }
  });
  addEventListener("pagehide", () => { window.saveDrafts?.(); flush(true); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });
  addEventListener("online", () => flush());
  setInterval(() => { if (lastError) flush(); }, 5000);
  // On reload after a failed save, text and images can come from different stores. Only skip the parts
  // actually imported from this browser's copy. Equal text in an unrelated draft is not a receipt.
  function importedReturn(id, key, sid, current) {
    if (!id) return false;
    try {
      if (!JSON.parse(localStorage.getItem(`draftReturn:${id}`) || "[]").includes(key)) return false;
      if (imported.has(key)) return true;
      if (!sid || !received.has(key)) return false;
      const value = JSON.parse(values[key] || "{}")[sid];
      return value !== undefined && JSON.stringify(value) === JSON.stringify(current);
    } catch { return false; }
  }
  function ackReturns(sid, ids, draft) {
    for (const id of ids) returns.set(id, sid);
    if (unreadable.size) return;
    // A storage event can make the restored draft look unchanged while the other tab's save is
    // still in flight. Persist our copy with the receipt even if the other tab never finishes.
    for (const [key, value] of Object.entries(draft)) {
      if (value.length && received.has(key) && !Object.hasOwn(pending[key] || {}, sid)) {
        enqueue(key, JSON.stringify({ [sid]: value }), null);
      }
    }
    try {
      const keys = Object.keys(draft).filter((key) =>
        values[key] && nativeGet.call(localStorage, key) === values[key]);
      for (const id of ids) localStorage.setItem(`draftReturn:${id}`, JSON.stringify(keys));
    } catch { /* The service still holds the return if browser storage is disabled. */ }
    void flush();
  }
  window.freehandStorage = { flush, ackReturns, importedReturn,
    get error() { return storageError(); }, get unreadable() { return unreadable.size > 0; },
    readDrafts: key => draftMap(key, values[key]),
  };
})();
