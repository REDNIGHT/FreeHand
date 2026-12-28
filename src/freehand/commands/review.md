---
description: 只读审核代码，检查需求、项目规范和回归问题，按严重程度列出证据
---

Review my uncommitted changes by default, including staged, unstaged and new files. If I specify a commit,
branch, file or other scope, review that instead. State the scope and comparison base. If there is nothing to
review, say so rather than silently expanding the scope. This review is read-only. Do not change any file.

Read the relevant code, callers and tests. Use the project's documented conventions and relevant available skills.
Check the requested behavior separately from code quality: look for missed requirements, edge cases, regressions
and weak tests, then assess simplicity, architecture, security and performance where relevant. Distinguish actual
problems from preferences. Don't invent requirements or assume tests passed.

Lead with actionable findings, most severe first. For each, cite the file and line, explain the triggering case
and impact, and suggest a focused fix. If none were found, say so. Note any assumptions and unverified areas.

$ARGUMENTS
