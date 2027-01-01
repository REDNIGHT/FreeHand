"use strict";
(() => {
  const { tr } = window.freehandI18n;
  const request = (action, data = {}) => api("/api/net-skills", { action, ...data });
  const button = (text, click, style = "") => {
    const b = el("button", `btn ${style}`, text);
    b.type = "button";
    b.onclick = guard(click);
    return b;
  };
  function editor(title, fields, submit, save) {
    return openDialog((box, done) => {
      const error = el("p", "net-error"), actions = el("div", "net-actions");
      const confirm = button(submit, async () => {
        // Neither Esc nor a backdrop click can cancel the request once sent.
        box.closedBy = "none";
        const controls = box.querySelectorAll("button,input,textarea");
        for (const control of controls) control.disabled = true;
        error.textContent = "";
        confirm.textContent = tr("Saving…");
        try { await save(); done(true); }
        catch (e) {
          error.textContent = e.message;
          box.closedBy = "closerequest";
          for (const control of controls) control.disabled = false;
          confirm.textContent = submit;
        }
      }, "ink");
      box.addEventListener("pointerdown", event => {
        if (confirm.disabled) event.stopImmediatePropagation();
      });
      actions.append(button(tr("Cancel"), () => done(null)), confirm);
      box.append(el("h2", "", title), ...fields, error, actions);
    }, "net-editor");
  }

  function edit(change, lib = {}) {
    const url = el("input"), name = el("input"), description = el("textarea");
    url.type = "url";
    url.placeholder = "https://github.com/affaan-m/ECC";
    url.value = lib.url || "";
    url.readOnly = !!lib.id;
    name.value = lib.name || "";
    url.oninput = () => { name.placeholder = url.value.split("/")[4]?.replace(/\.git$/, "") || ""; };
    url.oninput();
    description.rows = 3;
    description.value = lib.description || "";
    const fields = [[tr("Public GitHub URL"), url], [tr("Name"), name],
      [tr("Library description"), description]].map(([label, field]) => {
      const line = el("label", "net-field", label);
      line.append(field);
      return line;
    });
    if (!lib.id) fields.push(el("p", "", tr("Only add libraries you trust.")));
    return editor(lib.id ? tr("Edit library") : tr("Add library"), fields,
      lib.id ? tr("Save") : tr("Add"), () => change(lib.id ? "edit" : "add", {
        id: lib.id, url: url.value, name: name.value, description: description.value }));
  }

  function settings(pane) {
    const initial = el("div", "net-settings");
    pane.append(initial);
    async function change(action, data) {
      const result = await request(action, data);
      pending = null;
      commands = null;
      // Settings may have been closed and reopened while the download was in flight.
      const current = document.querySelector("dialog.settings[open] .net-settings");
      if (current) draw(current, result);
      drawCommandMarks();
    }
    function draw(root, { libraries, errors }) {
      const header = el("div", "net-actions");
      header.append(button(tr("+ Add library"), () => edit(change), "ink net-add"));
      root.replaceChildren(header);
      for (const { id, error } of errors) {
        root.append(el("p", "wb-error raw", `${tr("Cannot read file: ")}${id}/config.json\n${error}`));
      }
      if (!libraries.length && !errors.length) root.append(el("div", "card empty", tr("No libraries yet.")));
      for (const lib of libraries) {
        const card = el("div", "card net-library"), what = el("div", "what"), actions = el("div", "net-actions");
        const error = el("p", "net-error wb-error");
        const apply = async (action, data = {}) => {
          error.textContent = "";
          try { await change(action, { id: lib.id, ...data }); }
          catch (e) { error.textContent = e.message; }
        };
        const toggle = el("label", "net-toggle"), active = el("input");
        active.type = "checkbox";
        active.checked = lib.enabled;
        active.setAttribute("aria-label", tr("Activate $1", lib.name));
        active.onchange = guard(async () => {
          active.disabled = true;
          await apply("activate", { enabled: active.checked });
          active.checked = lib.enabled;
          active.disabled = false;
        });
        toggle.append(active, el("b", "raw", lib.name));
        what.append(toggle, el("span", "mono", lib.url));
        if (lib.description) what.append(el("span", "raw", lib.description));
        what.append(el("span", "", tr("$1 skills", lib.total)));
        const update = button(tr("Update"), async () => {
          update.disabled = true;
          update.textContent = tr("Updating…");
          await apply("update");
          update.disabled = false;
          update.textContent = tr("Update");
        });
        actions.append(button(tr("Edit"), () => edit(change, lib)), update,
          button(tr("Remove"), async () => {
            if (await confirmDialog(lib.name, tr("Remove this library and its cache?"),
              tr("Remove"), { danger: true })) await apply("remove");
          }));
        card.append(what, error, actions);
        root.append(card);
      }
    }
    request("list").then(data => {
      if (!initial.childElementCount) draw(initial, data);
    }).catch(e => { if (!initial.childElementCount) initial.textContent = e.message; });
  }

  let commands = null, pending = null;
  function load(refresh = false) {
    if (refresh || !pending) {
      const current = request("commands").then(data => {
        if (pending !== current) return;
        commands = data.commands;
        return true;
      }).catch(e => {
        if (pending === current) { pending = null; toast(e.message); }
      });
      pending = current;
    }
    return pending;
  }
  window.freehandNetSkills = { settings, load, get commands() { return commands; } };
})();
