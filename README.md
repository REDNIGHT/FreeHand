**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[Run this fork](#run-this-fork) ·
[Source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand) ·
[FreeHand Discord](https://discord.gg/FPwy4egNnw)

# Freehand

**REDNIGHT edition**

Use bookmarks to pick up a discussion, test changes in a separate worktree, and point to the exact region of an
image or frame of an animation that needs attention.

This is a community fork of Microsoft Freehand, not a Microsoft release.

[Image previews and annotations](#03-image-previews-and-annotations) ·
[Network skills](#05-network-skills) ·
[Task panel](#07-task-panel) ·
[Bot](#09-bot) ·
[Workflow](#10-workflow) ·
[Full feature list (Chinese)](docs/local-features.md)

> **`local-dev` is the default branch.** Clone this repository to get the REDNIGHT edition.
> Some screenshots show the [development branch](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability).
> Buttons and layouts may differ on the default branch.

![Conversation tree, turn markers and an inline SVG diagram of a cache miss](docs/assets/rednight/conversations-en.png)

## Feature guide

| Feature | What you can do |
| --- | --- |
| [01 Timeline and bookmarks](#01-timeline-and-bookmarks) | Jump back to a question or a line in a long reply |
| [02 Worktrees and version control](#02-worktrees-and-version-control) | Check the direction before merging |
| [03 Image previews and annotations](#03-image-previews-and-annotations) | Quote an image region or animation frame |
| [04 Projects](#04-projects) | Load chats on demand, review commits and share project rules |
| [05 Network skills](#05-network-skills) | Choose a skill from a trusted GitHub library |
| [06 Conversation tree](#06-conversation-tree) | Organize related chats and reference another discussion |
| [07 Task panel](#07-task-panel) | Turn source documents into tasks you can review |
| [08 Scheduled tasks](#08-scheduled-tasks) | Resume the original conversation at a chosen time |
| [09 Bot](#09-bot) | Give one conversation a standing role and its own memory |
| [10 Workflow](#10-workflow) | Run a worktree’s queue in order |

[Other features](#other-features) ·
Conversation modes · Proactive questions · Branch prefixes ·
Branch and bookmark search · Context usage · Compaction threshold

## 01 Timeline and bookmarks

**Jump back to a question or a line in a long reply.**

- **Improved**: Hover to preview a question in the last 64 turns. Select it to jump there. Freehand remembers
  where you were when you switch chats.
- **New**: Bookmark one spot per turn. The current turn can save the line you’re reading; other turns link to
  their questions. Right-click a bookmark to remove it.

> **Example**: Save the JPEG fallback discussion in turn 2 and the release checklist in turn 5. Both marks
> survive a reload.

![Two saved questions in a group of six turns](docs/assets/rednight/bookmarks-en.png)

<details>
<summary>More views: Preview a question and jump back to the reply</summary>

![Preview a question and jump back to the reply](docs/assets/rednight/timeline-en.gif)

</details>

<details>
<summary>Quote a sentence and ask a follow-up</summary>

Jump back to a reply from a bookmark and select a sentence. Press Space or right-click and choose **Add quote**
to insert it at the cursor in your draft. The message includes the full text, not just the short label.

> **Example**: Quote “Fall back to JPEG if the browser can’t display WebP.”
> Ask “How should we build the cache key?”

![The JPEG fallback sentence selected and quoted in the draft](docs/assets/rednight/excerpt-en.png)

</details>

<details>
<summary>Local benchmark: opening a 3,520-event conversation went from 39.47 seconds to 174 ms</summary>

On an Intel Mac running Chrome, the test alternated between a short chat and a synthetic conversation containing
1,600 tool calls. Timing ran from a sidebar click to the second frame after rendering. Repeat timings are medians
of three switches.

| Metric | Before | First optimization pass |
| --- | ---: | ---: |
| First open | 39.47 s | 174 ms |
| Median repeat switch | 40.18 s | 62.5 ms |
| Initial response | 11.83 MB | 13.16 KB |

A separate test of the incremental index alternated between two synthetic conversations of 50,000 events each.
The median over 500 switches was **46.7 ms**. These measurements cover different development stages on one machine,
not a guarantee for the current build or other hardware.

</details>

## 02 Worktrees and version control

**Keep changes separate and check which way a merge will go.**

- **Improved**: Switch working directories without losing the conversation. The workbench shows changes, history,
  branches, remotes and worktrees for the current repository.
- **New**: Create a Git worktree or Mercurial Share per task. Choose a mainline to bring changes into the current
  branch or merge reviewed work back. Selecting a mainline alone does neither.

> **Example**: Test caching and image formats in separate directories. Bring `main` into your branch first, then
> decide whether to merge back.

![Switch the conversation to another worktree](docs/assets/rednight/worktrees-en.png)

<details>
<summary>More views: Worktrees and version control</summary>

![Merge into the mainline or update the current branch](docs/assets/rednight/merge-en.png)

Use `git worktree list` to list Git checkouts or `hg root` to locate a Mercurial working copy.

![Git branch controls](docs/assets/rednight/git-en.png)

![Mercurial branches and bookmarks](docs/assets/rednight/hg-en.png)

</details>

## 03 Image previews and annotations

**Point to a specific region or animation frame.**

- **Improved**: Open an inline SVG to zoom, pan, switch backgrounds or inspect the source. Supported local static
  SVGs up to 2 MB can appear in replies.
- **New**: Drag with the middle button or hold **Alt** (**Option** on Mac) and drag with the left button. Press
  **Space** or choose **Add quote**. A paused GIF, animated WebP or APNG also includes the time and frame number
  in supported browsers.

> **Example**: Select the edge cache in the diagram and ask how it handles different image sizes. The quote uses
> the path and original pixel coordinates, not a new crop.

![Select a region and add a quote](docs/assets/rednight/annotate-en.png)

![The region appears in the composer](docs/assets/rednight/quote-en.png)

<details>
<summary>More views: Animation frames, SVG viewer and inline previews</summary>

![Paused on frame 2 at 1.250 seconds](docs/assets/rednight/region-en.png)

![SVG viewer and source](docs/assets/rednight/viewer-en.png)

![Upstream 31462c9 shows a path](docs/assets/rednight/before-en.png)

![The same SVG appears inline](docs/assets/rednight/after-en.png)

</details>

## 04 Projects

**Click a project name in the conversation tree to open its panel without opening a chat.**

[On-demand loading](#on-demand-loading) ·
[Commit stats](#commit-stats) ·
[Project memory and rules](#project-memory-and-rules)

### On-demand loading

- **Improved**: Choose **Unload project** in the sidebar menu. The project row stays visible. Select its name
  to view the project page. No chats are deleted or archived, and scheduled tasks keep running.
- **New**: Select **Unloaded** to load the conversations again. Opening a global search result from the project
  also loads it.

> **Example**: Unload `edge-atlas` while writing in `release-notes`. Reopen *Cache policy* later to pick up
> your unsent draft.

| Before unloading | After unloading |
| --- | --- |
| ![Open tree](docs/assets/rednight/loaded-en.png) | ![Project row](docs/assets/rednight/unloaded-en.png) |

### Commit stats

> Available on the [development branch](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability),
> not yet on the default `local-dev` branch.

Select **Commit stats** to see local Git or Mercurial commit counts for today, this week and this month.
You can check the repository even when the project’s conversations are unloaded.

- **Day or week**: Each page covers 30 days or 12 weeks and shows the total, average and peak. Hover over
  a point for the date and count. Use the arrows to browse earlier periods.
- **Exclude merge commits**: The summary and chart update together. In this example the 30-day total drops
  from 187 to 130.

![Daily commits over 30 days and totals for today, this week and this month](docs/assets/rednight/commits-day-en.png)

<details>
<summary>Daily and weekly trends without merge commits</summary>

![130 commits over 30 days excluding merges](docs/assets/rednight/commits-filtered-en.png)

![12 weeks of commits excluding merges](docs/assets/rednight/commits-week-en.png)

</details>

### Project memory and rules

- **Improved**: Open **AI project rules** to preview and edit `AGENTS.md` in the project panel. Selecting another
  file to read does not change which rules a chat loads.
- **New**: Enable project memory to share notes with all conversations in that project from their next turn.
  Notes are separate from rule files.

> **Example**: Save the thumbnail aspect ratio policy in memory and keep the pre-release test instructions in
> `AGENTS.md`.

![Project notes shared by all chats](docs/assets/rednight/memory-en.png)

<details>
<summary>More views: Preview the project rule file</summary>

![Preview the project rule file](docs/assets/rednight/rules-en.png)

</details>

## 05 Network skills

**Choose a skill from a trusted GitHub library.**

- **Improved**: Settings shows the source and skill count for each library. Update or disable a whole library
  without removing it.
- **New**: Add and enable a trusted public GitHub skill library. Type `//` in the composer to filter skills by
  name and see their sources and descriptions.

> **Example**: Pick `//image-audit` from the sample Edge Atlas library to review image sizes and fallback
> formats. The choices depend on your enabled libraries.

![Enable and update a skill library](docs/assets/rednight/library-en.png)

![Choose a skill from the suggestions](docs/assets/rednight/skills-en.png)

## 06 Conversation tree

**Organize related chats and reference another discussion.**

- **Improved**: Drag chats to rearrange parents and children. A collapsed group still shows task status.
- **New**: Group chats under an empty node. Drag a conversation into the composer to reference it without copying
  its history.

> **Example**: Keep request paths, caching and image formats under Image delivery. Reference Cache policy while
> discussing Request path.

![Parent and child conversations](docs/assets/rednight/tree-en.png)

<details>
<summary>More views: A reference in the composer</summary>

![A reference in the composer](docs/assets/rednight/reference-en.png)

</details>

## 07 Task panel

**Turn source documents into tasks you can review.**

- **Improved**: Sort by priority, recent activity or value and effort. Each card shows progress and the next
  action; the panel tracks overall completion.
- **New**: Choose source folders and let AI identify new tasks. Tasks live in the worktree’s `.tasks/` directory.
- **Resuming a task**: The default branch (`local-dev`) asks for confirmation. On the development branch,
  **Run** appends task details to the current draft without sending it or creating a child conversation.

> **Example**: Two of five tasks are complete. One awaits acceptance, thumbnails are 65% done and a browser
> decision is blocking the last task.

![Overall completion and individual task states](docs/assets/rednight/tasks-en.png)

<details>
<summary>Default branch: Continue in this conversation or start a child conversation?</summary>

In a regular chat, click **Continue** next to **Responsive thumbnails**. Check the worktree and progress.
To keep the discussion separate, select **Run in a new child conversation** before clicking **Confirm run**.
Leave it unchecked to continue in the current chat.

![Thumbnails at 65% with the child conversation option selected](docs/assets/rednight/task-confirm-en.png)

</details>

## 08 Scheduled tasks

**Resume the original conversation at a chosen time.**

- **Improved**: Set a delay or a specific time. Tasks reuse the chat’s history, model and working directory. A
  busy chat skips that occurrence by default.
- **New**: Each conversation can have one schedule. With separate permission, AI can set the next wake-up, pause
  or end the schedule after a turn.

> **Example**: Ask the chat to check a load test report in 30 minutes. If the data isn’t ready, you can let it
> schedule another check.

![Wake-up message, timing and permissions](docs/assets/rednight/schedule-en.png)

> **Tasks run directly in the current checkout with the conversation’s permissions.** Scheduling requires the
> local service. Click **Save and enable** to authorize automatic messages. Model calls may incur costs.
> There is no separate daily cap for scheduled calls. Switching worktrees pauses the plan.
> [Scheduling guide in Chinese](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 09 Bot

**Give one conversation a standing role and its own memory.**

- **Improved**: Enable Bot in an existing chat. See its duties, memory and routine task together. Turning Bot off
  keeps the settings.
- **New**: Keep review criteria specific to that chat. When AI reorganizes the notes, preview and edit the
  proposal before accepting it.

> **Example**: Assign release review to a Bot. Have it check cache expiry and JPEG fallback tests before
> recommending a rollout.

![Duties, memory and next wake-up](docs/assets/rednight/bot-en.png)

## 10 Workflow

In the sidebar, look for **Waterfall** on the default branch or **Workflow** on the development branch.

**Run a worktree’s queue in order.**

- **Improved**: Each column is one flow. Track work through Prep, Queue, Run and Done. Pause or resume one flow
  without affecting the others.
- **New**: Bind a flow to a worktree. If the directory or branch no longer matches, the flow stops without
  skipping the task. Flow memory stays within that flow.

> **Example**: In `checks`, the baseline is done, the rollback drill is running and the load and smoke tests are
> queued.

![Workflow: independent queues for three worktrees](docs/assets/rednight/board-en.png)

<details>
<summary>More views: Notes shared within one flow</summary>

![Notes shared within one flow](docs/assets/rednight/flow-notes-en.png)

</details>

## Other features

Expand an item to see it in the app.

<details>
<summary>Conversation modes</summary>

For each chat, choose Normal mode, Read-only mode or Sending disabled. Read-only helps prevent accidental edits;
it is not a sandbox.

![Conversation modes](docs/assets/rednight/modes-en.png)

</details>

<details>
<summary>Proactive questions</summary>

Pick an answer or write your own. When there are several questions, answer them one at a time.

![Proactive questions](docs/assets/rednight/ask-en.png)

</details>

<details>
<summary>Branch prefixes</summary>

Pick a recent or common prefix. Combine `feature` and `image-cache` to get `feature/image-cache`.

![Branch prefixes](docs/assets/rednight/prefix-en.png)

</details>

<details>
<summary>Branch and bookmark search</summary>

Search Git branches, or search Mercurial named branches and bookmarks together.

On the development branch, you can enable **AI auto-commit** here for the current checkout.
This does not authorize automatic merges.

![Git branch search on the left, Mercurial branch and bookmark search on the right](docs/assets/rednight/picker-en.png)

</details>

<details>
<summary>Context usage</summary>

Compare tokens used, window size and the trigger threshold. Here the chat used 48,000 of 128,000 tokens (37.5%)
and the threshold is 80%.

![Context usage](docs/assets/rednight/budget-en.png)

</details>

<details>
<summary>Compaction threshold</summary>

Adjust just this chat. The slider shows 75%, saved as 96,000 tokens. The percentage changes if the window size
changes.

![Compaction threshold](docs/assets/rednight/slider-en.png)

</details>

## Run this fork

Install Git and [uv](https://docs.astral.sh/uv/), then run these commands on macOS, Linux or WSL2:

```bash
git clone https://github.com/REDNIGHT/FreeHand.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

For the terminal interface, use `uv run --frozen freehand` instead. Configure your model on first use. Set the
same `FREEHAND_HOME` in new terminals. It separates settings and conversations, **not project files**, and does
not sandbox commands in ordinary conversations. Only open projects you trust.

The [desktop app](desktop/README.md) runs on macOS, Linux x64 and Windows x64 (Preview).
Running it from source requires Node 22.12 or later and `freehand` on your PATH.

**[Native Windows](docs/windows.md) (Preview, 0.2.1):** Requires Freehand 0.2.0 or later.
Install Git for Windows and uv. For REDNIGHT, run
`.\install.ps1` in PowerShell from the root of this checkout, then `freehand doctor` to check Git Bash.
`uv tool install --python 3.12 freehand-ai` installs the Microsoft release, **not** this fork.

The web and desktop apps offer [16 interface languages](docs/workbench.md#interface-languages).
**Settings → General** controls progress updates, proactive questions and next-question suggestions across chats.
Changes apply on the next turn and leave per-chat compaction settings alone.

On Windows, closing the desktop window hides it in the system tray when available. **Ctrl+Q** saves drafts and
quits the app and service once no tasks or integrated terminals are running. [Windows guide](docs/windows.md)

<details>
<summary>Reliability and resource management</summary>

- **Tool calls and recovery.** On `local-dev`, Freehand checks that each OpenAI Responses tool call has a matching
  result and vice versa when you edit or rewind a chat. It rejects edits that break pairs and backs up damaged input
  to reduce repeated HTTP 400 errors. The development branch uses Microsoft’s runtime, which lets the model API
  validate edits instead of rejecting them locally.
- **History index.** Freehand reuses an incremental index on disk and releases it from memory after each request.
  Tool output loads in chunks on expansion without shortening the model’s context.
- **Undo and storage.** Rewind just the conversation or preview affected files first. Snapshots exclude files over
  10 MiB and partial downloads. `freehand gc --snapshots` only previews unused data; add `--yes` to reclaim it.
  This does not expire active checkpoints. [Undo and cleanup](docs/usage.md#undo)
- **Draft recovery.** Freehand keeps up to 40 recently edited text drafts. First-message attachments remain
  recoverable until the service confirms the send. A failed shell command returns to its original chat without
  overwriting a newer draft.

</details>

| Branch | Purpose |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Default branch · integrated edition |
| `main` | Upstream snapshot without REDNIGHT features |
| `pr/729-svg-preview` | [SVG preview PR #758](https://github.com/microsoft/FreeHand/pull/758) |

## About upstream

Thanks to Microsoft Freehand and its contributors. Screenshots above use a fictional `edge-atlas` project and
synthetic conversations.

[Upstream README](https://github.com/microsoft/FreeHand/blob/main/README.md) ·
[Official documentation](https://microsoft.github.io/FreeHand/) ·
[Branches](https://github.com/REDNIGHT/FreeHand/branches/all) ·
[MIT license](LICENSE)

<details>
<summary>Microsoft Freehand: original branding and benchmark</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme-header-dark.svg?v=bold-2">
  <img src="docs/assets/readme-header-light.svg?v=bold-2" alt="Freehand. Give the model a freehand!" width="420">
</picture>

The following chart is from Microsoft Freehand. It measures model performance, not this fork's interface speed.

![Upstream benchmark](docs/assets/readme-header-benchmarks.png)

## The idea

Read [the original design rationale](https://github.com/microsoft/FreeHand#the-idea) and benchmark notes upstream.

</details>

<details>
<summary>Running benchmarks</summary>

**Use Freehand's headless runtime for benchmark evaluations.** It runs the same agent loop and base system prompt as
the interactive product, without requiring the model to produce human-facing command descriptions. Interactive
progress updates and follow-up suggestions are off by default.

- **Harbor-based benchmarks:** Use the built-in [Harbor adapter](docs/benchmarks.md#using-harbor).
- **Other evaluation frameworks:** Run the [Freehand runtime](src/freehand/runtime/) directly inside your task
  environment. It requires only Python 3.9+ and the standard library for the default Responses API path.
- **Simple automation:** Use `freehand -p` for non-interactive execution with your local configuration.

See [Benchmark runs](docs/benchmarks.md) for setup and configuration.

</details>
