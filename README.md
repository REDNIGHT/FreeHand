**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[Run this fork](#run-this-fork) ·
[Source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand

**REDNIGHT edition**

Run coding tasks in separate Git worktrees or Mercurial Shares. Queue dependent steps in one flow, or use
`/dispatch` to coordinate independent reviews from a parent conversation. Keep project conventions in shared
memory and quote the exact frame or region you want to discuss.

This is a community fork of Microsoft Freehand, not a Microsoft release.

[Waterfall and dispatch](#07-waterfall-and-dispatch) ·
[Memory and skills](#08-memory-and-skills) ·
[Image quotes](#09-text-and-image-quotes) ·
[Full feature list (Chinese)](docs/local-features.md)

> **`local-dev` is the default branch.** Clone this repository to get the REDNIGHT edition.

![Conversation tree, turn markers and an inline SVG diagram of a cache miss](docs/assets/rednight/conversations-en.png)

## What's different

| Feature | What you can do |
| --- | --- |
| [01 Conversations](#01-conversations) | Nest related tasks, reorder projects and reference another conversation |
| [02 History and timeline](#02-history-and-timeline) | Browse the last 64 turns and preview optional cleanup |
| [03 Worktrees](#03-worktrees) | Choose a worktree, branch prefix and merge target before the first message |
| [04 Git and Mercurial](#04-git-and-mercurial) | Switch branches or Hg bookmarks and review changes and history |
| [05 Scheduled tasks](#05-scheduled-tasks) | Resume after a delay or at a set time, with optional AI follow-up |
| [06 SVG previews](#06-svg-previews) | Zoom into local diagrams, inspect source and download the original |
| [07 Waterfall and dispatch](#07-waterfall-and-dispatch) | Queue steps in order or run reviews in parallel |
| [08 Memory and skills](#08-memory-and-skills) | Share notes by scope and call network skills with `//` |
| [09 Text and image quotes](#09-text-and-image-quotes) | Quote a passage, an image region or a paused animation frame |

## 01 Conversations

**Group related tasks in the sidebar and drag a conversation into the composer to reference it.**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-en.png" alt="Two expanded conversation trees"></td>
<td valign="top">

Switch between List and Tree. Here, *Request path*, *Cache policy* and *WebP and AVIF* belong under *Image delivery*.
*Stale responses* is a child of *Cache policy*.

Drag projects to reorder them or move conversations between parents. The tree remembers which groups you collapsed.
Drag *Cache policy* into the *Request path* composer to reference that conversation in your next message, without
copying the entire transcript.

![A reference to Cache policy in the composer](docs/assets/rednight/reference-en.png)

</td>
</tr>
</table>

Set a shared width for messages and the composer in Settings → Appearance. The composer grows as you type. Pick
the model and reasoning effort below it.

**Plan before editing.** Try [`/plan`](docs/usage.md#plan-a-task) followed by “Add tests for cache expiry.” Send
`/plan` again to summarize the plan without starting work.

**Keep your place.** The list and pinned section stay in message order when a task finishes, you mark it read or you
edit a draft. The tree keeps its own hierarchy. Unload an inactive project from its menu to hide its conversations
without deleting them or their drafts. Open a search result to load the project again.

## 02 History and timeline

**The conversation pane, timeline and in-chat search cover the latest 64 turns.** The last 3 load first. The
newest 16 have individual dots. Earlier visible turns appear in groups of up to 16. Beyond 64, the clock shows the
total and visible range. Older records stay on disk.

Hover to preview a question. Click a dot or an entry in a group to jump. Scroll either way to load nearby
messages. New replies and images keep your reading position. Return to the latest message to follow live output
again.

![Preview turn 18 of 34, jump to its answer and return to the latest diagram](docs/assets/rednight/timeline-en.gif)

**Deleting older records is a separate step.** [`/trim`](docs/usage.md#trim-older-display-history) can review
turns outside the visible range. For example, `/trim 7d` protects at least the last seven days. Analysis may send
statistics and excerpts to the model in a separate billable request. Review the preview, then reply `取消裁剪` to
cancel or `确认裁剪` to permanently remove the proposed oldest turns and listed unreferenced copies. This cannot be
undone. Model context and original project files stay intact.

**Bookmarks and context are separate.** Bookmark a turn to return to it. The bar at the bottom shows model
context usage, not the number of visible turns. Open **Conversation** in the right panel to adjust automatic
summaries for this chat only. With a known window, new chats default to 80% unless configured otherwise.
You can also enter a fixed token threshold. Changing the model can change the percentage it represents.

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

## 03 Worktrees

**Change the working directory without starting over.** One conversation can adjust caching in `cache-policy`
while another tests image conversion in `image-formats`. Each checkout has its own files.

- Create a Git worktree or Mercurial Share. Creating a checkout and moving a conversation into it are separate actions.
- Switch the current conversation to another checkout of the same repository and keep its history.
- Use `git worktree list` to list Git checkouts or `hg root` to locate a Mercurial working copy.

<img src="docs/assets/rednight/worktrees-en.png" width="480" alt="Git worktrees and Switch actions">

**Before the first message**, pick a checkout or create one. Type `feature` and `cache` separately, or paste
`feature/cache`. Freehand verifies the checkout on send. A new worktree starts from a commit, without uncommitted edits.
Choosing a merge target does not switch branches or merge anything.

**Check the conversation branch.** A yellow triangle means the checkout no longer matches. **Switch back** checks
out the chosen branch. **Adopt** changes the conversation’s selection without changing files. Your draft stays put.

**Hand off a plan.** In a trusted checkout, [`/worktree`](docs/usage.md#hand-off-a-task) normally sends a brief to a
child conversation in its own Git worktree or Hg Share. It does not copy chat history, merge or push automatically.

## 04 Git and Mercurial

**Quick switch.** Click the branch name below the composer to search. Git lists branches. In Mercurial, the same
search covers named branches and bookmarks, each with its own icon. On the left, Git is on `main`. On the right,
Hg is on `default` with `image-formats` as the active bookmark.

![Git branch picker on the left, Hg branch and bookmark search on the right](docs/assets/rednight/picker-en.png)

### Right-hand workbench

**Both workbenches have five tabs: Changes, History, Branches, Remotes and Worktrees.** Install `git` or `hg`
for the repositories you work with.

| Git · branches and merges | Mercurial · bookmarks and named branches |
| --- | --- |
| ![Git branches](docs/assets/rednight/git-en.png) | ![Hg bookmarks and branches](docs/assets/rednight/hg-en.png) |

The controls reflect the repository type. Review diffs and history, switch branches, or manage Hg bookmarks and
named branches. Existing Hg Shares are detected too. Switching branches in place is different from moving a
conversation to a separate checkout.

The current checkout comes first, followed by others in order of recent activity. Select a conversation label to
open the chat using that checkout. Times next to branches and bookmarks refer to commits, not the last switch.

**Choose the merge direction.** Bring the selected mainline into the current branch, or integrate the verified
changes back into the mainline. For a one-way operation, say so explicitly, for example:
`/merge Bring main into this branch only. Do not update main or push.`

## 05 Scheduled tasks

**Resume the same conversation later.** Check a load test report in 30 minutes or summarize changes tomorrow at 9 am.

In a trusted project, open the schedule editor and enter a wake message. Each conversation can have one plan.

- **Delay or specific time:** reuse the same history, model and checkout. By default, a busy conversation skips
  the trigger.
- **Optional AI follow-up:** authorize the model to schedule another wake-up, pause or finish.

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="Wake message and scheduling options">

> **Tasks run directly in the current checkout with the conversation’s permissions.** Scheduling requires the
> local service. Click **Save and enable** to authorize automatic messages. Model calls may incur costs.
> There is no separate daily cap for scheduled calls. Switching worktrees pauses the plan.
> [Scheduling guide in Chinese](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 SVG previews

**Read diagrams directly in a reply without exporting a bitmap.** Both screenshots show the same Markdown reply
and the same local SVG file.

| Upstream `31462c9` · path only | This fork · inline diagram |
| --- | --- |
| ![File path only](docs/assets/rednight/before-en.png) | ![Rendered drawing](docs/assets/rednight/after-en.png) |

Click a thumbnail or local file link to zoom, pan or fit the drawing to the window. Choose an automatic, white,
dark or checkerboard background. Inspect and copy the source, copy a PNG or save the original SVG.

<details>
<summary>Open the SVG viewer screenshot</summary>

![Vector viewer with background selector and source toggle](docs/assets/rednight/viewer-en.png)

</details>

Previews support static SVGs up to 2 MB and do not change which image formats the model accepts.
[Upstream PR #758](https://github.com/microsoft/FreeHand/pull/758) proposes a smaller version of this feature.

## 07 Waterfall and dispatch

**Use a flow when order matters.** In **Waterfall**, bind a flow to a worktree, prepare conversations and queue
them in order. For example, establish a baseline before a load test. **Start** runs the queue. A checkout or
branch mismatch stops the flow without skipping the task. Refreshing the board does not start the next task.

**Use `/dispatch` when work can overlap.** Try `/dispatch Review cache expiry and browser fallback in parallel.`
The parent’s panel shows elapsed time and each member’s last reported state. Click a name to open that conversation.
Tracking ends with the parent turn; it does not stop work already started. **Idle** is not a sign-off.

![Three worktree queues and a parent following three reviews](docs/assets/rednight/workflow-en.png)

**Two other ways to coordinate:** use `/wait` with chats from the same project. Your message waits
until the current chat and all referenced chats are idle.
Open **Task panel** to review tasks stored in the checkout’s `.tasks/` directory. Running one requires confirmation.

## 08 Memory and skills

Write a rule once at the narrowest scope that needs it. Enable **Project memory** for conventions shared by the
project, **Flow memory** for one queue, or **Bot** for duties and notes specific to a conversation. Changes apply
on the next turn. **Organize with AI** lets you review a proposed rewrite of Bot memory before accepting it.

<img src="docs/assets/rednight/memory-en.png" width="534" alt="Project memory with review and design skill references">

Type `/` for commands and local skills. To use `//`, add a trusted public GitHub skill library in Settings and
activate it. Type `//` to pick a skill from an active library. Names such as `//web-design` depend on the library.

## 09 Text and image quotes

Select text or images in a conversation and press **Space**, or choose **Add quote** from the context menu.
For a detail, open the image and drag with the middle mouse button or **Alt** (**Option** on Mac) + left button.
Press **Space** to insert the image path and region in original pixels, not a cropped attachment.

![Paused at 1.250 s on frame 2, with the drop in cache hits selected](docs/assets/rednight/region-en.png)

In a supported browser, pause a GIF, animated WebP or APNG and seek to the frame you mean. The quote includes
the timestamp and frame number. For a reply image saved with the chat, the quote points to that version even
if the original path is later reused.

## Reliability and resource management

- **Tool call integrity.** When adopting edits or rewinding an OpenAI Responses conversation, Freehand checks
  that calls and results match in both directions. It rejects edits that break pairs and backs up damaged input
  rather than rerunning tools. This addresses repeated HTTP 400 responses caused by orphaned tool results.
- **History index.** Freehand reuses an incremental index on disk and releases it from memory after each request.
  Tool output loads in chunks on expansion without shortening the model’s context.
- **Undo and storage.** Rewind just the conversation or preview affected files first. Snapshots exclude files over
  10 MiB and partial downloads. `freehand gc --snapshots` only previews unused data; add `--yes` to reclaim it.
  This does not expire active checkpoints. [Undo and cleanup](docs/usage.md#undo)
- **Draft recovery.** Freehand keeps up to 40 recently edited text drafts. First-message attachments remain
  recoverable until the service confirms the send. A failed shell command returns to its original chat without
  overwriting a newer draft.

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

**[Native Windows](docs/windows.md) (Preview, 0.2.1):** Install Git for Windows and uv. For REDNIGHT, run
`.\install.ps1` in PowerShell from the root of this checkout, then `freehand doctor` to check Git Bash.
`uv tool install --python 3.12 freehand-ai` installs the Microsoft release, **not** this fork.

The web and desktop apps offer [16 interface languages](docs/workbench.md#interface-languages).
**Settings → General** controls progress updates, proactive questions and next-question suggestions across chats.
Changes apply on the next turn and leave per-chat compaction settings alone.

On Windows, closing the desktop window hides it in the system tray when available. **Ctrl+Q** saves drafts and
quits the app and service once no tasks or integrated terminals are running. [Windows guide](docs/windows.md)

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
