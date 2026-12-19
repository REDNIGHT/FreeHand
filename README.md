**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · [Español](README.es.md)

[Run this fork](#run-this-fork) ·
[Source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand

**REDNIGHT edition**

Organize related AI conversations in a tree, jump back hundreds of turns, and work on separate checkouts in parallel.
This is a community fork of Microsoft Freehand, not a Microsoft release.

> **`local-dev` is the default branch.** Clone this repository to get the REDNIGHT edition.

![Conversation tree, turn markers and an inline SVG diagram of a cache miss](docs/assets/rednight/conversations-en.png)

## What's different

| Feature | What you can do |
| --- | --- |
| [01 Conversations](#01-conversations) | Nest related tasks, reorder projects and reference another conversation |
| [02 History and timeline](#02-history-and-timeline) | Preview, jump, scroll both ways and return to live output |
| [03 Worktrees](#03-worktrees) | Change checkouts without starting a new conversation |
| [04 Git and Mercurial](#04-git-and-mercurial) | Inspect changes, commits, branches and Hg bookmarks |
| [05 Scheduled tasks](#05-scheduled-tasks) | Resume later, watch for a file event or authorize the next wake-up |
| [06 SVG previews](#06-svg-previews) | Zoom into local diagrams, inspect source and download the original |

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

## 02 History and timeline

**The timeline covers the entire conversation. The message pane loads only the parts you need.**

Hover over a dot to preview a question, then click to jump. For longer threads, pick a turn from a group.
Scroll either way to load nearby messages. You can browse earlier turns while a reply is streaming and return to
live output in one click.

![Preview turn 18 of 34, jump to its answer and return to the latest diagram](docs/assets/rednight/timeline-en.gif)

The most recent turns load first. An incremental index records where questions begin in the journal, and command
output loads in chunks when expanded. This does not delete history or shorten the model's context to speed up display.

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

## 04 Git and Mercurial

**Both workbenches have five tabs: Changes, History, Branches, Remotes and Worktrees.** Install `git` or `hg`
for the repositories you work with.

| Git · branches and merges | Mercurial · bookmarks and named branches |
| --- | --- |
| ![Git branches](docs/assets/rednight/git-en.png) | ![Hg bookmarks and branches](docs/assets/rednight/hg-en.png) |

The controls reflect the repository type. Review diffs and history, switch branches, or manage Hg bookmarks and
named branches. Existing Hg Shares are detected too. Switching branches in place is different from moving a
conversation to a separate checkout.

## 05 Scheduled tasks

**Resume the same conversation later.** Check a load test report in 30 minutes or summarize changes tomorrow at 9 am.

In a trusted project, open the schedule editor and enter a wake message. Each conversation can have one plan.

- **Delay or specific time:** reuse the same history, model and checkout. A busy conversation or overlapping
  working directory skips the trigger by default.
- **File events on macOS:** a restricted Python check can query existence, size or modification time without
  reading file contents.
- **Optional AI follow-up:** authorize the model to schedule another wake-up, pause or finish. It cannot raise its
  own permissions or budget.

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="Wake message, trigger and file access options">

> **Review permissions before saving.** New plans start with **Allow project file edits** checked. Uncheck it
> for read-only access. Unattended execution requires **Save and enable**. Scheduled model calls may incur costs,
> with a limit of 30 per conversation per UTC day. Switching worktrees pauses the plan.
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

## Reliability and resource management

- **Tool call integrity.** When adopting edits or rewinding an OpenAI Responses conversation, Freehand checks
  that calls and results match in both directions. It rejects edits that break pairs and backs up damaged input
  rather than rerunning tools. This addresses repeated HTTP 400 responses caused by orphaned tool results.
- **Resource limits.** The two most recently used conversations can reuse in-memory indexes. Oversized indexes
  are not retained. Collapsed tools do not preload entire output files.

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

The [desktop app](desktop/README.md) targets macOS and Linux x64. Running it from source also requires Node 22.12
or later and `freehand` on your PATH. Native Windows support is listed as “coming soon” in the desktop guide.

| Branch | Purpose |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Default branch · integrated edition |
| `main` | Upstream base code with fork documentation |
| `feature/*`, `fix/*`, `refactor/*` | Development, fixes and refactoring |
| `pr/*` | Isolated patches for upstream review |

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
