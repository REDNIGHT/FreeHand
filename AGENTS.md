# Rules for coding agents in this repository

Freehand itself loads this file into the first message of a session started here. Other agents that read `AGENTS.md`
do the same.

## Commands

```bash
uv sync --extra dev                                # set up
uv run pyflakes src tests .github/scripts          # lint; must print nothing
uv run pytest -q tests/test_runtime.py -k <name>   # targeted test (fast: run this while iterating)
uv run pytest -q tests/test_web_e2e.py --require-browser  # targeted real-browser test file
# Broad local core check (3 parallel shards, ~1.5-2 min); avoid single-threaded `pytest -q` (~15 min with Chrome):
uv run --no-sync python .github/scripts/ci.py parallel --shards 3 -- uv run --no-sync pytest -q --suite=core
```

While iterating locally, run `pyflakes` and only the directly affected test file(s); leave the full cross-OS and full
browser suite to GitHub CI rather than running single-threaded `uv run pytest -q` after every edit.

When changing `src/freehand/runtime/`, verify stdlib-only Python 3.9 imports:

```bash
uv run --no-project --python 3.9 python -I -c \
  "import sys; sys.path.insert(0, 'src/freehand/runtime'); import agent, providers, auth, shellenv, wsclient, calltrace"
```

When changing `desktop/`, run `python3 ../.github/scripts/npm_audit.py`, `npm run test:build-deps`, and
`npm run test:updates` inside `desktop/`.

## Layout

- `src/freehand/runtime/`: the agent loop and providers. Standard library only, and it must import on Python 3.9,
  because it is copied into benchmark containers. Do not add a dependency or 3.10+ syntax here
  (`from __future__ import annotations` is what makes the type hints work).
- `src/freehand/`: the command line and the interactive interface (prompt_toolkit, rich), Python 3.10+.
- `src/freehand/control.py`, `server.py`, `web/`: the browser interface (`freehand web`). Standard library and plain
  JavaScript, no build step and no dependency. `desktop/` is an Electron shell around it and holds no agent code.
- `src/freehand/mcp.py`: the MCP client behind `freehand mcp`. Servers are reached from bash; they are never turned
  into tools of the model.
- `src/freehand/prompt.md`: the system prompt.
- `tests/`: offline tests. `fakes.py` and `fake_providers.py` script the model APIs; `repl_driver.py` drives the
  interactive interface in a pseudo-terminal.

## Rules

- **明确授权**：未经用户明确指令，不得动手；提问和讨论不视为授权。
- What the model sees (`prompt.md`, the tool descriptions in `tool_specs`, the status line, harness notes, the
  first message's context block in `session.context_block`) is not changed as part of another task. Ask first.
- Do not add a feature that decides something for the model: no plan mode, todo tool, sub-agent tool, automatic
  compaction or approval prompt.
- A change in behaviour comes with a test. Never call a real model API from a test.
- The version lives in four places that must match: `__version__` in `src/freehand/__init__.py`, `VERSION` in
  `src/freehand/runtime/agent.py`, `version` in `desktop/package.json`, and `desktop/package-lock.json`.
- Do not edit `CHANGELOG.md` in ordinary pull requests; maintainers update it at release time to avoid merge conflicts.
- Lines are at most 120 characters. Comments say why, not what.
- Never write credentials, tokens or the contents of `~/.freehand/auth.json` to a log, transcript or test fixture.
- Do not commit temporary debugging or reproduction artifacts (such as local `reproductions/` scripts or screenshots).
- After implementing a feature and verifying that its tests pass, commit your changes for that feature.
- Commit only your own changes; leave unrelated or pre-existing changes untouched unless explicitly asked to
  include them.
- Do not push or tag unless asked.

## 本地定制开发规范

**开发全过程原则：简单、实用、最小实现。** 适用于需求分析、方案设计、编码、修复、重构和提交前自检。

- 只做当前明确需求所必需的改动。不擅自增加功能、配置项、开关或交互流程，不为假想的未来需求预留架构。无关问题只报告，不顺手修复。
- 优先复用现有代码，能局部解决就不扩大重构范围。方案效果相同时，选改动少、维护成本低的；确需复杂方案时，先说明简单方案为何不可行。
- 避免过度防御：保留必要的安全和数据完整性保护，不为假想的极端情况叠加校验、限制或兜底逻辑。
- 提交前逐项检查差异：是否超出需求？是否有多余的抽象、重复校验或无关改动？能否更简单？精简后复验，需求满足且相关测试通过即停止扩展。

**禁止兼容旧版逻辑和数据：** 除非用户明确要求，否则只支持当前版本，不为向后兼容新增或保留旧接口、旧数据格式、
旧字段映射、兼容分支、自动迁移或回退到旧实现的逻辑。旧数据无法读取时须明确提示，不得静默删除、覆盖或重置。

**FreeHand 对话保护：** 严格按微软官方原版 FreeHand 的对话保护规则执行，不额外增加保护措施或操作限制。

### 1. 保护官方 Agent 内核

- 新增定制功能原则上不改 `src/freehand/runtime/`。未经明确授权，不改系统提示词、模型工具定义、Agent 主循环或模型请求协议。
- 确需修改内核时，先说明原因、替代方案和影响范围，获得用户确认后再实施。禁止用全局 Monkey Patch 替换官方 Agent 方法。
- 不得通过改变模型上下文、裁剪历史或改变推理行为来优化界面性能。
- 保留现有 HTTP 400 工具配对与上下文完整性保护，除非已验证替代实现具有等价保护。

### 2. 独立扩展优先

- 独立扩展适用于职责独立的功能。简单修复和局部修改不为满足架构形式而新增文件、模块、接口或抽象层。
- 业务功能独立成模块；Agent 适配放在 `src/freehand/extensions/`。由扩展适配内核，内核不得反向依赖应用扩展。
- 前端优先独立 JS、CSS；HTTP 处理、桌面能力和回归测试分别放入对应的独立模块。
- 尽量少改 `control.py`、`session.py`、`server.py`、`ui.py`、`web/app.js`、`web/app.css` 和 `desktop/main.js`。
  这些公共文件优先只做必要的注册、调用和集成。

### 3. 优先兼容官方版本

- 复用官方能力和接口，减少额外依赖。官方提供相似功能时，先对比完整性，再决定是否替换本地实现。
- 不得为方便合并而删除已有定制功能。同步官方版本后，按 [扩展架构与升级检查](docs/extensions.zh-CN.md) 核对内核差异和扩展兼容性。

### 4. 维护定制功能登记表

- 开发前查阅 [本地功能清单](docs/local-features.md)。新增、修改或移除定制功能时同步更新登记；架构变化时同步更新扩展文档。
- 同步官方版本时，按登记表逐项检查受影响的功能并执行相关回归测试。

### 开发流程

- 新增功能须有测试，验证通过再合并。
- 凡涉及 UI 的功能或修复，验收时必须截取改动后的实际界面，并在交付时展示截图。临时截图不提交到 Git。
- 用隔离目录、临时仓库和模拟服务测试，不使用真实会话、凭据或用户项目。
- 每次构建或打包前，先向用户列出尚未合入 `local-dev` 的分支和工作树（含分离 HEAD），并单列各工作树的未提交改动。
  即使没有也要明确说明；无法核实的项目标为未确认。先展示结果再开始构建，不擅自合并或纳入改动。
- 构建产物统一放在项目 `dist/`。未经授权不推送、不打包、不安装。
