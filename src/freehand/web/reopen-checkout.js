// Refresh the views of the validated checkout, never switch a branch from the browser on open.
(() => {
  function beforeOpen() {
    // Opening clears the state for history replay and closes the drawer when changing sessions.
    return { state: view.state, worktrees: window.freehandPanels?.gitTab() === "Worktrees" };
  }

  function sync(previous, state, opening) {
    const from = opening ? opening.state : previous;
    if (!from || !state) return;
    const same = from.id === state.id;
    const panels = window.freehandPanels;
    if (same && from.cwd && from.cwd !== state.cwd) {
      // Live switches and reopens invalidate the same folder-bound views, not the draft or event stream.
      closeMenus();
      const panel = view.drawer === "workbench" ? window.freehandWorkbench?.selected() : view.drawer;
      const worktrees = opening?.worktrees ?? (panels?.gitTab() === "Worktrees");
      if (view.drawer) closeDrawer();
      if (["git", "files", "changes"].includes(panel)) panels?.openPanel(panel, { worktrees });
      setChanges(null);
      refreshChanged();
      loadCommands();
      loadOverview().catch(() => {});
    } else if (opening) {
      // A different session or folder already schedules a summary refresh through freehand-state.
      if (same) panels?.scheduleRefresh(0);
      if (opening.worktrees && (same || (from.project && from.project === state.project))) {
        panels?.openPanel("git", { worktrees: true });
      }
    }
  }

  window.freehandCheckout = { beforeOpen, sync };
})();
