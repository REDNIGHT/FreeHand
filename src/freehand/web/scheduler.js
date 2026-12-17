// One UI for Web and desktop. All times and revision checks are authoritative on the server.
(() => {
  const tr = (en, zh) => document.documentElement.lang.startsWith("zh") ? zh : en;
  const request = (action, data = {}) => api(`/api/scheduler/${action}`, data);
  const status = (s) => ({
    queued: tr("Waiting", "等待中"), start: tr("Starting", "启动中"), running: tr("Running", "运行中"),
    success: tr("Completed", "已完成"), failed: tr("Failed", "失败"), timeout: tr("Timed out", "超时"),
    unknown: tr("Outcome unknown", "结果不明"), interrupted: tr("Interrupted", "已中断"),
    budget: tr("Daily budget reached", "达到每日预算"), denied: tr("Access denied", "权限受限"),
    skip: tr("Skipped", "已跳过"), busy: tr("Busy · skipped", "忙碌跳过"),
  })[s] || "—";
  function date(stamp, zone) {
    if (!stamp) return "—";
    const instant = new Date(stamp * 1000);
    try {
      return instant.toLocaleString(document.documentElement.lang, {
        dateStyle: "medium", timeStyle: "short", timeZone: zone,
      });
    } catch { return instant.toISOString(); } // Browser and host timezone databases can differ.
  }
  const kindNames = () => ({ once: tr("Once", "单次"), minutes: tr("Minutes", "每隔分钟"),
    hours: tr("Hours", "每隔小时"), daily: tr("Daily", "每日"), weekly: tr("Weekly", "每周"),
    monthly: tr("Monthly", "每月"), cron: tr("Custom Cron", "自定义 Cron") });
  const button = (text, fn, style = "") => {
    const b = el("button", `btn ${style}`, text);
    b.type = "button";
    b.onclick = fn;
    return b;
  };
  const target = (job) => ({ id: job.id, revision: job.revision });
  const nav = $("scheduler");
  ICONS.schedule = "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18M12 7v5l3 2";
  nav.prepend(icon("schedule"));
  nav.onclick = () => openDialog((box, done) => {
    const header = el("div", "schedule-bar"), title = el("h2"), actions = el("div", "schedule-actions");
    const error = el("p", "schedule-error"), content = el("div", "schedule-content");
    const close = button(tr("Close", "关闭"), () => done());
    error.setAttribute("role", "alert");
    header.append(title, actions, close);
    box.append(header, error, content);
    let generation = 0, listing = false, previous;
    function page(name) {
      generation++;
      listing = false;
      title.textContent = name;
      box.setAttribute("aria-label", name);
      actions.replaceChildren();
      content.replaceChildren();
      content.scrollTop = 0;
      error.textContent = "";
    }
    async function list(action = "list", data = {}, refresh = false) {
      if (!refresh) listing = false;
      const seq = ++generation;
      try {
        const state = await request(action, data);
        if (generation !== seq || !box.contains(content)) return;
        const snapshot = JSON.stringify(state);
        if (refresh && previous === snapshot) return;
        const top = refresh ? content.scrollTop : 0;
        previous = snapshot;
        page(tr("Scheduled tasks", "定时任务"));
        listing = true;
        error.textContent = state.error;
        actions.append(button(tr("New task", "新建任务"), () => edit(), "ink"));
        if (!state.jobs.length) content.append(el("p", "schedule-empty",
          tr("No tasks yet. Start with a daily project report.", "还没有定时任务。试试每天生成一份项目日报。")));
        for (const job of state.jobs) {
          const s = job.spec, row = el("section", "schedule-item"), bar = el("div", "schedule-bar");
          const active = job.active;
          bar.append(el("strong", "raw", s.name), el("span", job.due ? "scheduled" : "",
            job.due ? tr("Enabled", "已启用") : tr("Off", "未启用")));
          row.append(bar, el("p", "raw", [s.project, kindNames()[s.kind], s.zone,
            s.access === "read" ? tr("Read only", "只读") : tr("Can edit", "可修改")].join(" · ")),
            el("p", "", `${tr("Next", "下次")}  ${date(job.due, s.zone)}  ·  ${tr("Last", "上次")}  `
              + `${status(job.last?.status)}  ·  ${tr("Calls today", "今日调用")} ${job.used}/${s.budget}`));
          const choices = el("div", "schedule-actions");
          const change = (action) => list(action, target(job));
          const run = button(tr("Run now", "立即运行"), () => change("run"));
          const toggle = button(job.due ? tr("Pause", "暂停") : tr("Enable", "启用"), () => {
            if (job.due) change("pause");
            else if (confirm(tr("Allow this task to run unattended?", "允许此任务按设置无人值守运行？"))) change("enable");
          });
          const modify = button(tr("Edit", "编辑"), () => edit(job));
          const remove = button(tr("Delete", "删除"), () => {
            if (confirm(tr("Delete task and history? Sessions will be kept.", "删除任务及记录？相关会话将保留。"))) {
              change("delete");
            }
          }, "danger");
          modify.disabled = remove.disabled = run.disabled = !!active;
          choices.append(run, toggle, modify, button(tr("History", "运行历史"), () => history(job)), remove);
          row.append(choices);
          content.append(row);
        }
        const foot = el("section", "schedule-foot");
        foot.append(el("p", "", tr("Without a login agent, schedules run only while the local service is running.",
          "未启用后台唤起时，仅在本地服务运行期间调度。暂停不会打断已经开始的执行。")));
        if (state.wake) {
          const wake = (mode) => {
            if (confirm(tr("Change this Freehand home's macOS login agent?",
              "确认更改当前 FreeHand 数据目录的 macOS 用户级登录启动项？"))) list("wake", { mode, confirm: true });
          };
          foot.append(el("p", "", tr("macOS · Check every minute while logged in and awake, even with the app closed.",
            "macOS · 用户登录且系统可运行时每分钟检查一次，关闭 App 后仍可执行，不会唤醒睡眠中的电脑。")));
          const controls = el("div", "schedule-actions");
          controls.append(state.wake === "enabled"
            ? button(tr("Disable background wake", "停用后台唤起"), () => wake("disable"))
            : button(tr("Enable background wake", "启用后台唤起"), () => wake("enable")));
          if (state.wake !== "absent") controls.append(button(tr("Uninstall login agent", "卸载启动项"),
            () => wake("remove"), "danger"));
          foot.append(controls);
        }
        content.append(foot);
        content.scrollTop = top;
      } catch (e) {
        error.textContent = e.message;
        if (action !== "save") listing = true;
      }
    }
    function history(job) {
      page(`${job.spec.name} · ${tr("History", "运行历史")}`);
      actions.append(button(tr("Back", "返回"), () => list()));
      const seq = generation;
      async function load(before) {
        try {
          const { runs } = await request("history", { id: job.id, before });
          if (generation !== seq) return;
          if (!runs.length) content.append(el("p", "", tr("No more runs", "没有更多记录")));
          for (const run of runs) {
            const item = el("section", "schedule-item");
            item.append(el("strong", "", `${date(run.queued, job.spec.zone)} · ${status(run.status)}`),
              el("p", "", `${run.slot ? date(run.slot, job.spec.zone) : tr("Manual", "手动")}  ·  `
                + `${tr("Calls", "调用")} ${run.calls}  ·  ${tr("Retries", "重试")} ${run.retries}`));
            if (run.session) item.append(button(tr("Open session", "打开会话"), () => {
              done(); guard(openSession)(run.session);
            }));
            content.append(item);
          }
          if (runs.length === 50) content.append(button(tr("Older", "更早记录"), (event) => {
            event.currentTarget.remove(); load(runs.at(-1).id);
          }));
        } catch (e) { error.textContent = e.message; }
      }
      load(0);
    }
    function edit(job) {
      page(job ? tr("Edit task", "编辑任务") : tr("New task", "新建任务"));
      const form = el("form", "schedule-grid"), s = job?.spec || {}, fields = {};
      const help = (en, zh) => form.append(el("p", "schedule-full", tr(en, zh)));
      function field(name, label, type, value = "", full = false) {
        const wrap = el("label", full ? "schedule-full" : "", label);
        const f = el(typeof type === "object" ? "select" : type === "textarea" ? "textarea" : "input");
        f.name = name;
        if (f.tagName === "SELECT") {
          for (const [key, text] of Object.entries(type)) f.add(new Option(text, key));
        } else if (f.tagName === "INPUT") f.type = type;
        if (type === "checkbox") f.checked = value;
        else f.value = s[name] ?? value;
        wrap.append(f);
        form.append(wrap);
        fields[name] = f;
        return f;
      }
      field("name", tr("Name", "名称"), "text").required = true;
      const projects = (view.overview?.projects || []).filter((p) => !p.missing).map((p) => p.path);
      const paths = [...new Set([s.project, view.cwd, ...projects].filter(Boolean))];
      const project = field("project", tr("Trusted project", "可信项目"),
        Object.fromEntries(paths.map((p) => [p, p])), paths[0]);
      project.required = true;
      const session = field("session", tr("Conversation", "对话"), {});
      field("model", tr("Model · blank for default", "模型 · 留空沿用默认"), "text");
      const skill = field("skill", "Skill", {});
      field("access", tr("File access", "文件权限"), { read: tr("Read only", "只读"), write: tr("Can edit", "可修改") }, "read");
      const prompt = field("prompt", tr("Prompt or Skill arguments", "提示词或 Skill 参数"), "textarea", "", true);
      prompt.rows = 3;
      const workspace = field("workspace", tr("Workspace", "工作目录"), {
        current: tr("Project folder", "当前项目目录"), isolated: tr("New Git Worktree / Hg Share", "新建 Git 工作树 / Hg Share"),
      }, "current");
      field("busy", tr("When busy", "会话或目录忙时"), {
        skip: tr("Skip", "跳过"), wait: tr("Wait up to 10 min", "最多等待 10 分钟") }, "skip");
      help("File commands only: pwd, ls, cat, head, tail, wc -l, grep. Edit: echo and cat redirection. No shell.",
        "仅支持 pwd、ls、cat、head、tail、wc -l、grep。可修改模式支持 echo 和 cat 重定向，覆盖前需先读取。禁止运行脚本、推送、合并和发布。");
      const kind = field("kind", tr("Schedule", "频率"), kindNames(), "daily");
      field("zone", tr("Time zone · IANA", "时区 · IANA"), "text",
        Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
      field("time", tr("Local time", "当地时间"), "time", "09:00");
      field("once", tr("Date and time", "日期和时间"), "datetime-local", s.kind === "once" ? s.time : "");
      field("every", tr("Interval", "间隔"), "number", 1);
      field("day", tr("Day · Mon=1, Sun=7", "日期 · 每周一至日为 1–7"), "number", 1);
      field("cron", tr("Cron · min hour day month weekday", "Cron · 分 时 日 月 周"), "text", "0 9 * * 1-5");
      field("missed", tr("Missed by over 90s", "错过超过 90 秒"), { skip: tr("Skip", "跳过"),
        latest: tr("Latest within 24 hours", "仅补最近 24 小时内最后一次") }, "skip");
      help("DST gaps and missing days are skipped; repeated times run once. Intervals use elapsed time.",
        "夏令时跳过的分钟及不存在的日期不执行，重复时刻只执行第一次。间隔按实际经过时间计算，从启用或保存时起算。");
      field("timeout", tr("Timeout · seconds", "超时 · 秒"), "number", 600);
      field("budget", tr("Daily calls · UTC", "每日模型调用上限 · UTC"), "number", 30);
      field("retries", tr("Rate limit retries · 0–3", "限流重试 · 0–3 次"), "number", 0);
      help("Up to two tasks at once. Retry only before any write on an explicit HTTP 429 rejection.",
        "最多并发 2 个任务，同一目录串行。仅写入前明确被限流（429）时可重试，结果不明不重试。完成和失败使用现有通知设置。");
      const enabled = field("enabled", tr("Allow unattended runs", "允许按此配置无人值守执行"), "checkbox", false, true);
      const save = button(tr("Save", "保存"), () => form.requestSubmit(), "ink");
      actions.append(button(tr("Cancel", "取消"), () => list()), save);
      function visibility() {
        const show = (key, on) => { fields[key].parentNode.hidden = !on; fields[key].disabled = !on; };
        show("once", kind.value === "once");
        show("time", ["daily", "weekly", "monthly"].includes(kind.value));
        show("day", ["weekly", "monthly"].includes(kind.value));
        show("every", ["minutes", "hours"].includes(kind.value));
        show("cron", kind.value === "cron");
        if (session.value) workspace.value = "current";
        workspace.disabled = !!session.value;
      }
      kind.onchange = session.onchange = visibility;
      async function options() {
        const selected = project.value;
        save.disabled = true;
        error.textContent = "";
        try {
          if (!selected) throw Error(tr("Add a trusted project first", "请先添加可信项目"));
          const data = await request("options", { project: selected });
          if (project.value !== selected || !content.contains(form)) return;
          session.replaceChildren(new Option(tr("New each run", "每次新建会话"), ""));
          skill.replaceChildren(new Option(tr("Prompt only", "仅提示词"), ""));
          for (const row of data.sessions) session.add(new Option(row.title, row.id));
          for (const name of data.skills) skill.add(new Option(name, name));
          if (s.project === selected) {
            for (const f of [session, skill]) {
              f.value = s[f.name];
              if (f.selectedIndex < 0) f.add(new Option(`${s[f.name]} · ?`, s[f.name], false, true));
            }
          }
          save.disabled = false;
          visibility();
        } catch (e) { if (content.contains(form)) error.textContent = e.message; }
      }
      project.onchange = options;
      form.onsubmit = async (event) => {
        event.preventDefault();
        if (save.disabled) return;
        const spec = {};
        for (const [name, f] of Object.entries(fields)) {
          if (f.disabled || name === "enabled") continue;
          spec[name === "once" ? "time" : name] = f.type === "number" ? f.valueAsNumber : f.value;
        }
        save.disabled = true;
        await list("save", { ...(job ? target(job) : {}), spec, enabled: enabled.checked });
        save.disabled = false;
      };
      content.append(form);
      visibility(); options(); fields.name.focus();
    }
    list();
    const refresh = setInterval(() => {
      if (!box.open || !box.contains(content)) clearInterval(refresh);
      else if (listing) list("list", {}, true);
    }, 4000);
  }, "wide schedule-dialog");

  async function notices() {
    try {
      const result = await request("notices");
      for (const item of result.notices) {
        const message = `${item.name} · ${status(item.status)}`;
        if (document.hidden || !document.hasFocus()) {
          ended(item.session, item.name, status(item.status), item.status === "success");
        } else toast(message, item.session ? [tr("Open", "打开"), () => guard(openSession)(item.session)] : null,
          item.status === "success" ? "done" : null);
      }
    } catch { /* the next heartbeat retries after reconnect */ }
  }
  setInterval(notices, 10000);
})();
