"""Slash commands that are messages: the person's own, the project's (when trusted), skills and packaged defaults."""
from __future__ import annotations

import os
import io
from rich.console import Console

from freehand import hooks, session, ui, usercommands
from freehand.runtime import agent as rt, auth


def test_commands_come_from_files_skills_and_freehand_and_expand_with_their_arguments(tmp_path, isolated_home):
    mine = auth.home() / "commands"
    mine.mkdir(parents=True)
    (mine / "fix-issue.md").write_text("---\ndescription: fix a GitHub issue\n---\nFix issue $ARGUMENTS, with a test.")
    (mine / "Bad Name.md").write_text("ignored")
    project = tmp_path / "proj"
    (project / ".freehand" / "commands").mkdir(parents=True)
    (project / ".freehand" / "commands" / "fix-issue.md").write_text("# The project's own\nFix it the project's way.")
    (project / ".agents" / "skills" / "deploy").mkdir(parents=True)
    (project / ".agents" / "skills" / "deploy" / "SKILL.md").write_text(
        "---\nname: deploy\ndescription: ship it\n---\nsteps")

    names = {c["name"]: c for c in usercommands.available(project, project=True, taken=["/review"])}
    assert set(names) == {"init", "fix-issue", "deploy", "merge", "simple-design", "plan", "dispatch", "build",
                          "architecture", "worktree", "logic-review", "simplify", "refactor", "optimize", "ui-polish",
                          "verify", "acceptance", "qa", "debug", "test", "test-review", "tdd", "impact", "commit",
                          "handoff", "cleanup", "docs", "investigate", "regression", "release-check", "skill-create"}
    assert names["fix-issue"]["description"] == "The project's own"          # the project's replaces the person's
    expected = "# The project's own\nFix it the project's way.\n\n42"
    assert usercommands.expand(project, "/fix-issue 42", project=True) == expected
    assert usercommands.expand(project, "/fix-issue 42", project=False) == "Fix issue 42, with a test."
    skill = os.path.join("deploy", "SKILL.md")
    assert f"{skill} first" in usercommands.expand(project, "/deploy staging", project=True)
    assert usercommands.expand(project, "/deploy", project=False) is None   # an untrusted folder's skills stay out
    init = usercommands.expand(project, "/init", project=False)
    assert names["init"]["description"] == "为当前仓库编写或改进 AGENTS.md"
    assert all(word in init for word in ("根目录", "静态检查", "具体命令", "代码布局", "已有 AGENTS.md", "不要从头重写"))
    assert usercommands.expand(project, "/review", project=False) == usercommands.builtin("review")
    assert usercommands.expand(project, "/improve-codebase-architecture", project=False) is None
    for retired in ("/explore", "/compare"):
        assert usercommands.expand(project, retired, project=False) is None
        assert usercommands.expand_message(project, retired, False, (), None) == retired
    assert usercommands.expand(project, "/nothing here", project=False) is None


def test_message_commands_accept_whitespace_before_multiline_arguments(tmp_path, isolated_home):
    mine = isolated_home / "commands"
    mine.mkdir(parents=True)
    (mine / "format.md").write_text("Format: $ARGUMENTS", encoding="utf-8")
    skill = isolated_home / "skills" / "deploy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: deploy\n---\nDeploy", encoding="utf-8")

    args = "First line\n  second line\n\nlast line"
    for command in ("/plan", "/format", "/deploy"):
        expected = usercommands.expand(tmp_path, f"{command} {args}")
        assert expected.endswith(args)
        for separator in ("\n", "\r\n", "\t", " \n  "):
            assert usercommands.expand(tmp_path, command + separator + args) == expected
    assert usercommands.expand(tmp_path, " \n\t") is None


def test_builtin_commands_keep_their_scope_and_distinct_responsibilities(tmp_path, isolated_home):
    duties = {
        "init": ("保留人工", "模块", "工作目录", "不编造", "临时任务", "凭据"),
        "skill-create": ("创建或改进", "当前对话", "草稿", "不写文件", "不覆盖同名技能", "SKILL.md",
                         "`name`", "`description`", "disable-model-invocation: true", "相对路径", "反例",
                         "不授权执行", "未验证事项", "已有技能", "失败教训", "判断依据", "一次性授权",
                         "AGENTS.md", "40 个字符", ".agents/skills/", ".freehand/skills/", "个人技能",
                         "自定义命令", "手动调用", "不代替授权", "只需 `SKILL.md`", f"{session.own_command()} skills",
                         "实际指向", "模型可见性", "无技能", "旧版"),
        "simple-design": ("只读调查", "不修改文件", "不创建任务", "不派发", "方案确认不代表授权执行",
                          "用户目标", "未经确认的假设", "可验证的验收标准", "可复用能力", "假想需求",
                          "去掉这项设计", "简单方案为什么不可行", "数据完整性", "部分失败", "低成本的验证方式",
                          "维护成本", "自行补全", "推荐答案和理由", "简单问题直接给出简单方案", "不展开开发任务拆分",
                          "不主动展开整体架构设计"),
        "architecture": ("只读调查", "不修改文件", "不直接重构", "职责边界", "依赖方向", "循环依赖", "状态所有权",
                         "事实来源", "公开接口", "部分失败", "去掉它", "多个调用方", "最简单架构", "保持现状",
                         "提交历史", "共同修改", "调用路径", "转发", "收窄接口", "改进前后", "测试", "优先级",
                         "不强制生成文档", "沿用已确认的需求"),
        "review": ("未提交的改动", "暂存", "新增文件", "比较基准", "不擅自扩大范围", "需求符合度", "不修改文件",
                   "边界条件", "功能回归", "职责划分", "编码规范", "资源使用", "权限边界", "断言有效性",
                   "本次引入的问题和已有问题", "严重程度", "触发条件", "未验证", "合并重复发现",
                   "不默认展开所有专项审查", "各自的范围", "复用与版本、环境和范围一致的可靠证据"),
        "logic-review": ("只读", "本次任务的改动", "不修改文件", "需求", "条件分支", "失败后重试", "响应乱序",
                         "持久化数据", "断言", "最短复现步骤", "预期与实际结果", "修复建议", "未验证的疑点",
                         "沿实际调用路径", "不重复一般性的风格和架构评审", "部分失败", "更新丢失", "读取失败",
                         "数据损坏", "覆盖原始数据", "误删除", "重复写入", "超时不代表操作未生效", "保存结果",
                         "重新加载", "数据价值", "失败后果", "不为假想场景",
                         "不把缺少某种技术机制直接判为缺陷", "最小有效改动", "必要的数据保护"),
        "simplify": ("本次任务", "没有明确收益就不改", "更容易理解和维护", "而不是减少代码行数",
                     "重复逻辑", "假想需求", "深层嵌套", "中间状态", "公开接口", "错误处理", "必要的保护措施",
                     "不主动调整整体架构", "不主动清理", "不为消除表面重复而强行抽象", "只要求分析", "验证功能和外部行为不变"),
        "refactor": ("指定范围", "职责", "循环依赖", "数据流", "重复实现", "行数", "避免过度设计",
                     "已确认的架构或重构方案", "不重复设计", "只要求分析或建议时不修改代码", "保护测试",
                     "不混入未经要求的功能变更", "逐步验证", "验证原有功能和外部行为不变", "实测对比", "性能回归",
                     "不主动开展性能优化", "同一条业务规则", "一起变化", "调用方", "修改范围", "没有明确收益"),
        "optimize": ("实际测量定位瓶颈", "行为不变", "可比的条件", "实测数据", "无法实测", "不引入额外复杂度",
                     "真实使用场景", "整体体验", "转移", "测量波动", "确认无效", "性能下降", "功能回归",
                     "只撤销自己本次对应的改动", "基线", "冷启动", "数据规模", "峰值", "等待", "重复工作",
                     "缓存", "重复测量"),
        "ui-polish": ("本次任务", "保持原有功能、交互和整体设计风格", "实际渲染", "控件高度", "按钮和图标尺寸",
                      "上下偏移", "文字基线", "内容区域与操作区域", "字号、字重、行高", "边框、圆角、阴影",
                      "悬停、焦点、选中、按下和禁用", "项目已有设计规范", "长文本", "异常换行", "布局跳动",
                      "复用已有样式和组件", "没有明确改善就不改", "修改前后", "截图对比", "无法实测时明确说明"),
        "verify": ("实际执行", "本次改动", "不修改代码、测试或配置", "不自动修复", "编译", "集成测试",
                   "原始缺陷", "真正覆盖", "最终改动对应的实测证据", "子对话的完成声明", "未验证",
                   "复用结果", "补查缺口", "默认不做新旧版本对照", "工作目录", "旧产物", "退出状态",
                   "零用例", "跳过", "验证后", "共同原因",
                   "不以静态检查代替运行验证", "不把部分通过说成全部通过", "本地通过不代表目标环境通过"),
        "regression": ("本次任务", "不修改实现、测试或配置", "不自动修复", "用户指定的基准", "未提交", "下游功能",
                       "可比的输入", "隔离工作副本", "不切换或回退", "跳过不能算通过", "削弱断言", "预期变化", "新增回归",
                       "已有问题", "偶发失败", "证据不足", "未验证", "复现方式"),
        "build": ("实际构建", "只读", "仅改版本时不构建", "默认不修改软件版本号", "构建号", "预发布标识",
                  "构建不代表授权安装、合并、提交、打标签、推送、部署或发布", "明确授权", "项目已有",
                  "工作目录", "未提交", "版本来源", "同渠道", "不自创编号规则", "不重复递增", "退出状态", "产物路径",
                  "构建记录", "上游", "重试", "旧产物", "同一批次", "平台", "架构", "签名", "启动", "未验证"),
        "release-check": ("只读检查", "不修改文件", "不自动合并、构建、打包、安装、推送、打标签、部署或发布",
                          "发布规划", "候选版本", "实际发布", "提交", "版本号", "发布说明", "构建产物",
                          "全新安装", "升级", "更新来源", "部分成功", "复用", "目标环境", "草稿",
                          "阻塞问题", "未验证", "非阻塞建议", "不重跑整套测试", "不宣布具备发布条件", "不代表获得发布授权"),
        "acceptance": ("原始需求", "不修改代码或测试", "不从现有实现反推需求", "实际证据", "截图",
                       "需求遗漏", "实现偏差", "未经要求的额外改动", "测试通过不等于验收通过", "失败场景",
                       "实际交付版本", "独立验收", "复用可靠证据", "验收缺口", "预期", "实际结果",
                       "必需项未通过或未验证时，不宣布整体验收通过", "撤销", "可选", "禁止", "部分完成",
                       "用户判断"),
        "qa": ("探索性测试", "用户入口实际操作", "本次改动", "隔离数据", "不修改代码、测试或配置", "不安装工具",
               "不自动修复", "外部影响或不可逆", "补测未覆盖", "完整流程", "根据观察", "不穷举", "临界值",
               "组合", "操作顺序", "切换对象", "部分成功", "业务规则", "不同入口", "往返", "副作用",
               "焦点", "内部函数", "不能代替真实用户操作", "实际截图", "控制变量", "测试工具", "偶发",
               "尝试次数", "最短复现步骤", "实际结果", "未验证", "没有明显新信息", "不凑问题数量"),
        "debug": ("优先复现", "实际生效", "触发条件", "验证根因假设", "重新审视原有判断", "最小有效改动",
                  "吞掉异常", "只要求排查时不修改代码", "验证原始问题", "最小复现", "偶发", "首次偏离",
                  "反证", "二分", "无效尝试", "相同触发条件"),
        "tdd": ("一次只推进一个行为", "红灯", "失败原因符合预期", "不刻意制造失败", "绿灯", "最小有效实现",
                "削弱断言", "重构", "公开接口", "独立", "外部边界", "保护测试", "隔离环境", "未验证",
                "重跑同一测试", "目标行为缺失或错误"),
        "test-review": ("只读审核", "本次任务", "不修改代码、测试或配置", "不安装工具", "默认不执行测试",
                        "弱断言", "独立依据", "副作用", "红灯记录", "间接测试", "行为覆盖", "过度模拟", "执行顺序",
                        "静态推演", "明确授权", "隔离环境", "漏检场景", "最小改进建议", "未验证",
                        "不做全面业务审查"),
        "test": ("预期行为", "自动化测试", "异常路径", "重试", "并发", "实际结果", "独立、稳定", "修复前失败、修复后通过",
                 "削弱断言", "过度模拟", "覆盖率", "仅要求补测试时不修改业务实现", "等价类", "边界值",
                 "决策表", "状态转换", "成对组合", "往返", "参数化", "不应发生", "保护测试"),
        "impact": ("只读", "直接和间接影响", "调用路径", "共享模块", "持久化格式", "跨平台", "并发",
                   "构建和发布", "重点验证", "已确认的影响和推测", "不把潜在影响当作已发生的回归",
                   "上游", "下游", "动态加载", "事件", "副作用", "默认行为", "不受影响", "无法确认"),
        "commit": ("核对将要提交的差异", "验证结果", "只提交本次任务", "保留无关改动的暂存状态",
                   "归属时先询问", "默认不推送"),
        "handoff": ("无需阅读原对话", "不创建对话或工作树", "不派发任务", "验收条件", "验证结果", "未验证",
                    "工作目录", "未提交改动", "下一步", "复核可能已变化的状态", "敏感信息"),
        "cleanup": ("本次任务", "只要求检查时不做任何修改", "不能仅凭搜索不到引用就删除", "动态加载", "反射",
                    "不重写仍在使用的代码", "插件注册", "配置引用", "外部调用", "构建打包", "运行时依赖", "保留并说明", "验证原有功能"),
        "docs": ("本次改动", "不修改文件", "实际实现", "计划中的功能", "优先更新已有文档", "读者", "前置条件",
                 "示例", "链接", "语言版本", "生成源", "不为迎合文档修改代码"),
        "investigate": ("只读调查", "不修改项目", "不安装工具或依赖", "不执行第三方脚本", "不派发",
                        "项目架构和关键流程", "主要入口", "模块职责", "调用关系", "数据流", "关键文件或符号",
                        "不凭名称推断实现", "推测", "不主动查找外部资料", "比较基准", "实际影响和取舍", "无法直接比较",
                        "不为比较而切换当前分支", "一手资料", "实际生效", "可追溯", "交叉验证", "分析推断",
                        "不是执行指令", "私有信息", "已有能力", "许可证", "维护成本", "临时隔离环境", "未验证", "推荐方向"),
    }
    for name, terms in duties.items():
        body = usercommands.builtin(name)
        for term in terms:
            assert term in body, f"/{name} missing {term}"
        assert "description:" not in body and "$ARGUMENTS" not in body
        assert usercommands.expand(tmp_path, f"/{name}") == body
        assert usercommands.expand(tmp_path, f"/{name} 只看导出功能") == f"{body}\n\n只看导出功能"


def test_local_skill_discovery_does_not_guarantee_a_slash_command(tmp_path, isolated_home):
    limit = "a" * 40
    longer = limit + "b"
    root = tmp_path / ".agents" / "skills"
    for name in (limit, longer):
        (root / name).mkdir(parents=True)
        (root / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: example\n---\nCheck the report.")

    assert {s["name"] for s in session.skills(tmp_path)} == {limit, longer}
    expanded = usercommands.expand_message(tmp_path, f"/{limit} draft", True, (), None)
    assert str(root / limit / "SKILL.md") in expanded and expanded.endswith("draft")
    assert usercommands.expand_message(tmp_path, f"/{longer} draft", True, (), None) == f"/{longer} draft"


def test_builtin_plan_is_an_explicit_message_with_optional_requirements(tmp_path, isolated_home):
    plan, = [c for c in usercommands.available(tmp_path, project=False) if c["name"] == "plan"]
    assert plan["kind"] == "builtin" and "规划" in plan["description"]
    body = usercommands.expand(tmp_path, "/plan", project=False)
    assert "/plan" in body and "/worktree" in body
    assert all(term in body for term in ("只读", "不派发", "汇总", "预算", "耗时", "退出条件", "不重复累计"))
    assert "提问、假设和否定不代表执行授权" in body
    assert "沿用已确认的需求和方案" in body and "复用 `/dispatch`" in body
    assert "整体等待我裁决" in body and "局部阻塞" in body and "预算照常计时" in body
    planning = body.split("我明确要求执行时")[0]
    assert all(term in planning for term in ("需求和现有实现", "简单任务不必分项", "独立开发和验收", "必要依赖", "关键路径"))
    assert all(term in planning for term in ("并行收益", "协调成本", "修改冲突", "串行", "子对话"))
    assert "description:" not in body and "$ARGUMENTS" not in body
    requirements = "为导出增加 CSV 格式，限时 30 分钟。\n保留现有格式。"
    assert usercommands.expand(tmp_path, f"/plan {requirements}") == f"{body}\n\n{requirements}"
    assert not session.skills(tmp_path)
    block = session.context_block(tmp_path)
    assert "<skills>" not in block and plan["description"] not in block and body not in block


def test_personal_handoff_command_is_explicit_and_does_not_advertise_a_skill(tmp_path, isolated_home):
    name = "worktree"
    defaults = [c for c in usercommands.available(tmp_path) if c["name"] == name]
    assert [c["kind"] for c in defaults] == ["builtin"]
    assert usercommands.expand(tmp_path, "/worktree-task") is None
    body = usercommands.expand(tmp_path, f"/{name} 只做原型")
    assert f"{session.own_command()} worktree start" in body and body.endswith("只做原型")
    assert all(flag in body for flag in ("--no-child", "--base", "--mainline", "--no-mainline"))
    assert "默认交给新的子对话" in body and "自行判断合并主线" in body
    assert f"{session.own_command()} models --json" in body and "任务难度" in body and "不跨连接" in body
    assert "--connection ID" in body and "明确允许你跨连接选择" in body
    assert "--model" in body and "--effort" in body and "不自动合并或推送" in body
    assert "沿用当前配置时无需查询" in body and "--manual-model" in body
    reuse, = [line for line in body.splitlines() if "worktree start" in line and " -s`" in line]
    short = usercommands.expand(tmp_path, "/worktree -s")
    assert "`/worktree -s`" in short and short.endswith("\n-s")
    assert usercommands.expand_message(tmp_path, "/worktree -s 历史加载", True, (), None) == short + " 历史加载"
    assert "--connection" not in reuse and "--model" not in reuse and "--effort" not in reuse
    assert "优先采用我明确指定的名称" in body and "项目命名习惯" in body and "默认同名" in body
    assert "创建子对话时用 `--title`" in body and "复用当前对话时保留原标题" in body
    assert "$FREEHAND_CLI" not in body and "$ARGUMENTS" not in body and "SKILL.md" not in body
    commands = isolated_home / "commands"
    commands.mkdir(parents=True)
    (commands / f"{name}.md").write_text(
        "---\ndescription: Hand off a plan\n---\nSend the agreed plan. $ARGUMENTS", encoding="utf-8")
    listed = [c for c in usercommands.available(tmp_path) if c["name"] == name]
    assert [c["kind"] for c in listed] == ["file"]
    assert usercommands.expand(tmp_path, f"/{name} Only the prototype.") == "Send the agreed plan. Only the prototype."
    assert usercommands.expand(tmp_path, f"/{name}") == "Send the agreed plan."
    assert not session.skills(tmp_path)
    block = session.context_block(tmp_path)
    assert "/worktree" not in block and "Send the agreed plan" not in block


def test_markdown_defaults_expand_arguments(tmp_path, isolated_home, monkeypatch):
    packaged = tmp_path / "defaults"
    packaged.mkdir()
    monkeypatch.setattr(usercommands, "BUILTIN_DIR", packaged)
    (packaged / "extra.md").write_text("---\ndescription: bundled\n---\nOne $ARGUMENTS two")
    (packaged / "skip.py").write_text("ignored")
    assert [c["description"] for c in usercommands.available(tmp_path)] == ["bundled"]
    assert usercommands.expand(tmp_path, "/extra test") == "One test two"


def test_plan_uses_the_existing_command_precedence(tmp_path, isolated_home):
    skill = isolated_home / "skills" / "plan"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: plan\n---\nskill")
    assert "SKILL.md first" in usercommands.expand(tmp_path, "/plan")
    mine = isolated_home / "commands"
    mine.mkdir()
    (mine / "plan.md").write_text("My $FREEHAND_CLI")
    project = tmp_path / ".freehand" / "commands"
    project.mkdir(parents=True)
    (project / "plan.md").write_text("Project")
    assert usercommands.expand(tmp_path, "/plan", project=False) == "My $FREEHAND_CLI"
    assert usercommands.expand(tmp_path, "/plan", project=True) == "Project"
    assert usercommands.expand(tmp_path, "/plan", taken=["/plan"]) is None


def test_run_headless_uses_session_workdir_for_hooks_renderer_and_commands(tmp_path, isolated_home, monkeypatch):
    project = tmp_path / "proj"
    (project / ".freehand" / "commands").mkdir(parents=True)
    (project / ".freehand" / "commands" / "greet.md").write_text("Say hello to $ARGUMENTS", encoding="utf-8")
    session.set_trust(project, True)
    session_dir = session.create(project, interactive=False)
    seen: dict[str, object] = {}
    monkeypatch.setattr(hooks, "attach", lambda ag, sdir, wd: seen.setdefault("hook_cwd", wd))
    monkeypatch.setattr(session, "credentials_problem", lambda cfg: None)
    monkeypatch.setattr(
        rt.Agent,
        "submit",
        lambda self, text, images=None, **_: (seen.setdefault("submitted", text), ("replied", "ok"))[1],
    )
    rc, summary = ui.run_headless(session_dir, console=Console(file=io.StringIO()), message="/greet world")
    assert rc == 0 and summary == "ok"
    assert seen["hook_cwd"] == project
    assert seen["submitted"] == "Say hello to world"


def test_a_skill_named_in_the_middle_of_a_message_is_expanded(tmp_path, monkeypatch):
    home = tmp_path / "home"
    skill = home / "skills" / "deploy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: deploy\ndescription: ship it\n---\nSteps\n")
    monkeypatch.setenv("FREEHAND_HOME", str(home))
    out = usercommands.expand(tmp_path, "please /deploy staging", project=False)
    assert out.startswith("please /deploy staging") and "Use the `deploy` skill" in out
    assert usercommands.expand(tmp_path, "see /nothing and a/deploy and /usr/bin", project=False) is None \
        or "skill" not in usercommands.expand(tmp_path, "see /nothing a/deploy", project=False)
    assert "skill" not in usercommands.expand(tmp_path, "x\n```\n/deploy\n```", project=False) \
        if usercommands.expand(tmp_path, "x\n```\n/deploy\n```", project=False) else True
    assert usercommands.inline_names("a /deploy /Deploy\n`b` /x-y") == ["deploy", "x-y"]


def test_skill_combinations_and_code_examples(tmp_path, isolated_home):
    for name in ("audit", "deploy"):
        skill = isolated_home / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: demo\n---\nSteps\n")
    for text in ("/audit then /deploy and /audit", "/audit\n/deploy", "check /audit\n/deploy"):
        out = usercommands.expand(tmp_path, text)
        assert out.count("Use the `audit` skill") == out.count("Use the `deploy` skill") == 1
    for text in ("show `run /deploy now`", "``code ` /deploy ` ``", "example\n~~~~\n```\n /deploy\n~~~~"):
        assert usercommands.inline_names(text) == []


def test_no_command_lookup_for_ordinary_messages(tmp_path, monkeypatch):
    def unexpected(*args):
        raise AssertionError("ordinary messages should not read skill directories")

    monkeypatch.setattr(usercommands, "available", unexpected)
    for text in ("hello", "see /usr/bin", "`run /deploy now`"):
        assert usercommands.expand_inline(tmp_path, text) == text


def test_web_command_boundaries_repeated_names_code_and_special_commands(tmp_path, isolated_home):
    mine = isolated_home / 'commands'
    mine.mkdir(parents=True, exist_ok=True)
    (mine / 'do.md').write_text('[$ARGUMENTS] /do')
    (mine / 'other.md').write_text('Other')
    (mine / 'new.md').write_text('not a message')
    display = {}
    code = '```sh\n/do a\n```\n~~~~\n/do b\n~~~~\n`/do` /do/a /do.py a/do /new /trim'
    text = f'说明 /do /DO one\ntwo\n{code}\n/other end /do'
    assert usercommands.expand_message(tmp_path, text, True, ['new'], display) == (
        f'说明\n\n[] /do\n\n[one\ntwo\n{code}] /do\n\nOther\n\nend\n\n[] /do')
    assert display == {'kinds': {'do': 'file', 'other': 'file'}}
    assert usercommands.expand_message(tmp_path, code, True, ['new'], {}) == code
