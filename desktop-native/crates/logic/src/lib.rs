//! Pure Rust logic layer for the Freehand desktop client.
//!
//! Layering: the display layer (GPUI views in `crates/app`) talks only to this crate; this crate talks
//! to the existing Python service (`freehand web`) over loopback HTTP + SSE. Nothing here depends on
//! GPUI, so every module can be tested headlessly.

pub mod api;
pub mod drafts;
pub mod history;
pub mod markdown;
pub mod model;
pub mod models;
pub mod sidebar;
pub mod state;
pub mod transcript;
pub mod tree;
pub mod workbench;

pub use api::{ApiError, EventMessage, EventStream, Service};
pub use state::{AppState, InputMode, LogicError, LogicResult, MessageMode};
