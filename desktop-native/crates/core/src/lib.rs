//! Pure Rust core layer for the Freehand desktop client.
//!
//! Layering: the display layer (GPUI views in `crates/app`) talks only to this crate; this crate talks
//! to the existing Python service (`freehand web`) over loopback HTTP + SSE. Nothing here depends on
//! GPUI, so every module can be tested headlessly.

pub mod agent_transcript;
pub mod api;
pub mod attachments;
pub mod auto_commit;
pub mod checkout;
pub mod checkout_activity;
pub mod checkout_bar;
pub mod checkout_draft;
pub mod checkout_picker;
pub mod checkout_reopen;
pub mod command;
pub mod connection_profiles;
pub mod context_limits;
pub mod conversation_branch;
pub mod conversation_tree;
pub mod drafts;
pub mod flow_doc;
pub mod flow_task_panel;
pub mod git_executable;
pub mod gitops;
pub mod history;
pub mod image_files;
pub mod live;
pub mod markdown;
pub mod merge;
pub mod project_rules;
pub mod project_skills;
pub mod remote_rows;
pub mod model;
pub mod models;
pub mod pacing;
pub mod quotes;
pub mod sidebar;
pub mod timeline;
pub mod state;
pub mod task_actions;
pub mod task_casefold;
pub mod task_board;
pub mod task_execution;
pub mod task_folders;
pub mod task_ops;
pub mod task_panel_io;
pub mod task_records;
pub mod task_settings;
pub mod task_store;
pub mod task_turn;
pub mod task_values;
pub mod tasks;
pub mod workflow;
pub mod workflow_checkout;
pub mod terminal;
pub mod scheduler;
pub mod server_compat;
pub mod service_presets;
pub mod session_info;
pub mod session_files;
pub mod session_settings;
pub mod sidebar_projects;
pub mod project;
pub mod markdown_ext;
pub mod util;
pub mod suggestions;
pub mod net_skills;
pub mod commit_stats;
pub mod dispatch;
pub mod transcript;
pub mod tree;
pub mod usage;
pub mod workbench;
pub mod worktree_snapshot;

pub use api::{ApiError, EventMessage, EventStream, Service};
pub use state::{AppState, InputMode, LogicError, LogicResult, MessageMode};
