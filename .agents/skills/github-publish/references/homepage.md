# REDNIGHT 首页维护与验收

## 先确认展示内容

- 以 GitHub `fork/local-dev` 的实际代码和文档为发布基线。查 `docs/local-features.md`、当前六语 README、
  实现和测试，区分已展示、缺图、仅在开发分支存在的功能。不能把尚未上线的能力写进默认首页。
- 只预览时从已核实的基线导出临时副本，输出图文预览、截图和遗漏清单。不要提交临时 HTML、脚本、压缩包。
- 修改时从用户确认的版本出发。优先展示能看见的操作和结果，不列修复日志、内部优化或命令教程。
  每章介绍用途、操作改进、新增功能和示例。主图直接展示，其余操作和杂项使用 GitHub 原生 `<details>`。
- 核心功能不设固定数量。每个已上线、可独立展示的新功能各占一章，有多少就展示多少；不要为凑数拆分，也不要为维持旧数量合并或遗漏。
  已有功能的改进归入原章，小功能放入杂项逐项折叠。保留已有章节的相对顺序，新章按用途插入或追加，连续编号并同步目录与快捷链接。
  以 `README.zh-CN.md` 的实际章节和配图顺序核对其他五语。杂项数量、配图数和验收统计也按实际内容确定。
  网络技能展示启用库及 `//` 选择，不单列命令和调度。项目、Bot、流记忆分别放在各自章节。
- 同步英文、简中、日、韩、法、西六个 README 的导航、标题、锚点、图注和功能说明。保留安装、权限与费用、
  基准数据、品牌、分支说明、上游和许可证链接。行宽不超过 120 字符。根据实际变更同步离线校验与反例。

## 配图与提交范围

复用 `docs/assets/rednight/` 的匹配实拍。新图用隔离的 HOME、FREEHAND_HOME、临时 Git 项目、模拟服务和浏览器，
参考 `tests/browser_ui.py` 及对应 `tests/test_web_*.py`。使用虚构项目和数据，不读真实会话、不调用付费模型。
裁剪后核对文字、语言、操作结果、清晰度和隐私，避免本地路径、真实账号、会话 ID。中文用 `-zh`，其他五语用 `-en`。

只暂存审核过的具体路径。范围为六个 `README*.md`、上述目录的中英文 PNG/GIF、必要时的
`scripts/check_readme_i18n.py` 和 `tests/test_readme_i18n.py`。不包含技能本身、产品代码或 CI。
检查 `git diff --cached --check` 和完整差异。验证后只在 `sync/upstream-stability` 提交本次首页改动。

## 逐份验证

在工作副本及每份待发布的首页快照验证。用 `git archive <已核实的树或提交>` 导出到独立临时目录，
不要为此切分支或创建工作树。复用仓库现有虚拟环境，在快照根目录运行；`PYTHONPATH` 应指向该快照的 `src`。

```bash
python3 -I -S scripts/check_readme_i18n.py
python -B -m pyflakes scripts/check_readme_i18n.py tests/test_readme_i18n.py
python -B -m pytest -q -p no:cacheprovider tests/test_readme_i18n.py tests/test_brand_assets.py \
  tests/test_release_workflows.py::test_desktop_build_node_requirement_matches_the_toolchain_and_docs
```

另查所有相对路径和页内锚点（含其他文档的锚点）、图片可解码、语言配对、折叠标签闭合和私有信息。
数量以当次内容为准，不套用旧提交的统计。失败则不发布。

## 发布后

通过 Ego Lite 打开 https://github.com/REDNIGHT/FreeHand ，沿语言链接访问另外五页。
比对线上目录、章节顺序、跳转与各自 README 一致。展开折叠区，检查图片实际加载且自然宽度大于零；
GitHub 可能为 GIF 生成重复节点，按唯一图片路径对比。浏览器无法验证时标明未验证，不重复推送。

维护技能自身时，运行 `python -m pytest -q .agents/skills/github-publish/tests` 离线检查首页隔离与冲突保护。
