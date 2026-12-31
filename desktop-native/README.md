# Freehand Native — workspace

Three layers:

- **Backend**: the existing Python service (`freehand web --background` in the repository root). It owns sessions,
  the agent loop, files/Git/terminals/tasks and exposes loopback HTTP + SSE. It is not rewritten here.
- **Logic layer**: `crates/logic` (`freehand-logic`), pure Rust, no GPUI dependency. It is the port target:
  - P0 read path: `api` (HTTP + SSE client), `transcript` (event folding), `history` (64-turn window + paging),
    `state` (open/close session rules)
  - P1 write path: `drafts` (drafts, attachments, preference sync), `state::send_text` (steer/queue), unqueue,
    input mode, model selection
  - P2 navigation: `sidebar` (groups, ordering, unread, search), `tree` (fold/reveal/pending merge)
  - P3 models and settings: `models`
  - P4 workbench models: `workbench` (changes/diff, checkout, rewind, tasks, waterfall, terminals, scheduler, bot)
  - P5 text: `markdown` (block/inline structure)

Remaining logic-layer gaps are tracked as individual tasks in [`todo/README.md`](todo/README.md); pick the next task
from that index.
- **Display layer**: `crates/app` (`freehand-native`), GPUI 0.3 views. Built after the logic layer; only reads
  `freehand-logic` state and calls its actions.

## Build and checks

```sh
cd desktop-native
cargo test -p freehand-logic                     # unit + scripted HTTP/SSE tests (no CLI needed)
uv sync --extra dev                              # repository root, once
cargo test -p freehand-logic -- --ignored        # real-daemon integration test
cargo run -p freehand-native --locked            # GPUI prototype (macOS first)
```

The default workspace member is `crates/logic`, so plain `cargo test` in `desktop-native` runs only the logic layer.
