# Rules for coding agents in this repository

Freehand itself loads this file into the first message of a session started here. Other agents that read `AGENTS.md`
do the same.

## 本地核心原则

**明确授权。** 未经用户明确指令，不动手修改。提问、分析和讨论不视为开发授权。

**简单、实用、最小实现。** 从需求分析、方案设计到编码、修复、重构和提交，都遵守以下原则：

- 只做当前明确需求所必需的改动。无关问题只报告，不顺手修复；不为假想的未来需求增加功能、配置、开关或交互流程。
- 优先复用现有代码，能局部修改就不扩大重构范围。效果相同时，选改动少、维护成本低的方案；确需复杂实现时，先说明简单方案为何不可行。
- 避免过度设计和过度防御。保留必要的安全与数据完整性保护，不为假想的极端情况叠加校验、限制或兜底逻辑。
- 提交前检查差异，去掉超出需求的改动、多余抽象和重复校验。精简后复验，需求满足且相关测试通过即停止扩展。

**禁止兼容旧版逻辑和数据。** 除非用户明确要求，否则不为向后兼容新增或保留旧接口、旧数据格式、旧字段映射、兼容分支、
自动迁移或回退到旧实现的逻辑。旧数据无法读取时须明确提示，不得静默删除、覆盖或重置。
仅命令行非交互任务的 `messages.json` 回退索引按官方规则处理：JSON 解析失败或顶层不是列表时，从本轮重新记录。

**FreeHand 对话保护。** Agent 内核与已同步的微软官方版本保持一致，历史修复、轮中保存和异常恢复按官方流程处理。
上下文编辑交由模型接口校验，不在本地因工具配对提前拒绝编辑。回退与分叉按官方逻辑定位消息，不额外检查工具配对。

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

## 本地扩展开发规范

### 保护 Agent 内核

- 定制功能原则上不改 `src/freehand/runtime/`。修改内核、系统提示词、模型工具定义、Agent 主循环或模型请求协议前，
  必须说明原因、替代方案和影响范围，获得用户明确确认。禁止用全局 Monkey Patch 替换官方 Agent 方法。
- 不得通过改变模型上下文、裁剪历史或改变推理行为来优化界面性能。

### 独立扩展的适用范围

- 简单修复优先就地修改，不为形式新增文件、模块、接口或抽象层。职责独立的功能再拆分模块，前端优先独立 JS、CSS，
  HTTP 处理、桌面能力和回归测试各自独立。
- Agent 适配放在 `src/freehand/extensions/`，内核不得反向依赖应用扩展。尽量让 `control.py`、`session.py`、`server.py`、
  `ui.py`、`web/app.js`、`web/app.css` 和 `desktop/main.js` 只承担必要的注册、调用和集成。

### 官方升级与功能登记

- 优先复用官方接口，减少额外依赖。官方提供相似功能时，先对比完整性再决定是否替换；不得为方便合并而删除定制功能。
- 开发前查阅 [本地功能清单](docs/local-features.md)。仅在新增、移除功能或职责、实现位置、测试入口实质变化时更新登记，普通修复无需更新。
- 架构变化时更新 [扩展架构与升级检查](docs/extensions.zh-CN.md)。同步官方版本后，按该文档核对内核差异和扩展兼容性，按清单回归受影响的功能。

### 待办文档管理

- 待办统一放在 `docs/todo/`，按功能用中文命名，优先更新已有文档。
- 待办不代表开发授权。验证通过后再勾选对应事项，保留暂缓和待决项。

### 验收与构建

- 新增或修改界面文案（含工作流）须同步维护全部 16 种语言，使用共享词典，不翻译用户内容、命令或模型指令。
- 每次构建先运行 `uv run python scripts/web_locales.py check`。构建负责人须补齐缺译、修正格式并复检通过后再打包，
  不能只报告问题后继续出包。不要用英文占位、跳过模块或关闭检查。无法确认译文或补译与他人改动冲突时暂停并说明。
- 用隔离目录、临时仓库和模拟服务测试，不使用真实会话、凭据或用户项目。验证通过再合并。
- 涉及 UI 的功能或修复，验收时必须截取改动后的实际界面，交付时展示截图。
- 开发授权不包含打包或安装，须另获用户授权。构建产物统一放在项目 `dist/`。
- 每次构建或打包前，先向用户列出尚未合入 `local-dev` 的分支和工作树（含分离 HEAD），并单列各工作树的未提交改动。
  即使没有也要明确说明；无法核实的项目标为未确认。先展示结果再开始构建，不擅自合并或纳入改动。
