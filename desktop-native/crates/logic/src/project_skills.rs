//! Pure list/toggle/action behavior of `web/project-skills.js`: trusted project skill cards,
//! model-invocation checkbox updates, folder open/copy and confirmed deletion.

use serde_json::{Map, Value};

pub const PROJECT_SKILLS_ROUTE: &str = "/api/workbench/project-skills";
pub const INVOCATION_TITLE: &str = "Allow model invocation";
pub const DELETE_NOTE: &str = "Move the skill folder and all its files to the Trash.";

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ProjectSkill {
    pub name: String,
    pub path: String,
    pub description: String,
    pub version: String,
    pub model_invocation: bool,
}

impl ProjectSkill {
    pub fn from_value(value: &Value) -> Self {
        let text = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or("").to_string();
        ProjectSkill {
            name: text("name"),
            path: text("path"),
            description: text("description"),
            version: text("version"),
            model_invocation: value.get("model_invocation").and_then(Value::as_bool).unwrap_or(false),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ProjectSkillsCatalog {
    pub trusted: bool,
    pub items: Vec<ProjectSkill>,
}

impl ProjectSkillsCatalog {
    /// Parse the `project-skills` GET response `{ trusted, items }`.
    pub fn from_value(value: &Value) -> Self {
        let items = value
            .get("items")
            .and_then(Value::as_array)
            .map(|rows| rows.iter().map(ProjectSkill::from_value).collect())
            .unwrap_or_default();
        ProjectSkillsCatalog {
            trusted: value.get("trusted").and_then(Value::as_bool).unwrap_or(false),
            items,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectSkillRowView {
    pub name: String,
    pub path: String,
    pub description: String,
    pub version: String,
    pub model_invocation: bool,
    pub checkbox_title: &'static str,
    pub checkbox_aria_label: String,
    pub open_title: &'static str,
    pub copy_title: &'static str,
    pub remove_title: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectSkillsListing {
    pub title: String,
    pub notice: Option<&'static str>,
    pub rows: Vec<ProjectSkillRowView>,
}

/// Result of `load()`: title count, rows, and the trust/no-skills lede.
pub fn project_skills_listing(catalog: &ProjectSkillsCatalog) -> ProjectSkillsListing {
    let title = if catalog.trusted {
        format!("Project skills · {}", catalog.items.len())
    } else {
        "Project skills".to_string()
    };
    let rows = catalog
        .items
        .iter()
        .map(|skill| ProjectSkillRowView {
            name: skill.name.clone(),
            path: skill.path.clone(),
            description: skill.description.clone(),
            version: skill.version.clone(),
            model_invocation: skill.model_invocation,
            checkbox_title: INVOCATION_TITLE,
            checkbox_aria_label: format!("{INVOCATION_TITLE}: {}", skill.name),
            open_title: "Open folder",
            copy_title: "Copy folder",
            remove_title: "Delete",
        })
        .collect();
    let notice = if !catalog.trusted {
        Some("Trust this project to load its skills.")
    } else if catalog.items.is_empty() {
        Some("No project skills")
    } else {
        None
    };
    ProjectSkillsListing { title, notice, rows }
}

/// Expanded/collapsed state of the section. `has_content` mirrors `list.childElementCount > 0`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ProjectSkillsPanelState {
    pub expanded: bool,
    pub has_content: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProjectSkillsToggleRequest {
    pub expand: bool,
    /// `expand && !list.childElementCount`: the click must await `load()` first.
    pub load: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProjectSkillsToggleView {
    pub list_hidden: bool,
    pub refresh_hidden: bool,
    pub aria_expanded: &'static str,
    pub label: &'static str,
}

impl ProjectSkillsPanelState {
    /// `toggle.onclick`: decide whether this click expands and whether it needs a load first.
    pub fn request_toggle(&self) -> ProjectSkillsToggleRequest {
        let expand = !self.expanded;
        ProjectSkillsToggleRequest {
            expand,
            load: expand && !self.has_content,
        }
    }

    /// Finish the toggle after an awaited load. A failed required load aborts before any DOM
    /// change, leaving the panel state untouched.
    pub fn complete_toggle(
        &mut self,
        request: ProjectSkillsToggleRequest,
        load_succeeded: bool,
    ) -> Option<ProjectSkillsToggleView> {
        if request.load && !load_succeeded {
            return None;
        }
        if request.load {
            self.has_content = true;
        }
        self.expanded = request.expand;
        Some(ProjectSkillsToggleView {
            list_hidden: !self.expanded,
            refresh_hidden: !self.expanded,
            aria_expanded: if self.expanded { "true" } else { "false" },
            label: if self.expanded { "Collapse" } else { "Expand" },
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProjectSkillAction {
    Invocation,
    Open,
    Copy,
    Delete,
}

impl ProjectSkillAction {
    pub fn as_str(self) -> &'static str {
        match self {
            ProjectSkillAction::Invocation => "invocation",
            ProjectSkillAction::Open => "open",
            ProjectSkillAction::Copy => "copy",
            ProjectSkillAction::Delete => "delete",
        }
    }
}

/// Shared body for `POST /api/workbench/project-skills` (`act(action, extra)`).
pub fn project_skill_payload(
    project_path: &str,
    skill: &ProjectSkill,
    action: ProjectSkillAction,
    extra: Option<&Value>,
) -> Value {
    let mut body = Map::new();
    body.insert("folder".into(), Value::String(project_path.to_string()));
    body.insert("name".into(), Value::String(skill.name.clone()));
    body.insert("path".into(), Value::String(skill.path.clone()));
    body.insert("version".into(), Value::String(skill.version.clone()));
    body.insert("action".into(), Value::String(action.as_str().to_string()));
    if let Some(extra) = extra.and_then(Value::as_object) {
        for (key, value) in extra {
            body.insert(key.clone(), value.clone());
        }
    }
    Value::Object(body)
}

pub fn project_skill_invocation_payload(project_path: &str, skill: &ProjectSkill, enabled: bool) -> Value {
    let mut extra = Map::new();
    extra.insert("enabled".into(), Value::Bool(enabled));
    project_skill_payload(
        project_path,
        skill,
        ProjectSkillAction::Invocation,
        Some(&Value::Object(extra)),
    )
}

pub fn project_skill_delete_payload(project_path: &str, skill: &ProjectSkill) -> Value {
    let mut extra = Map::new();
    extra.insert("confirm".into(), Value::Bool(true));
    project_skill_payload(project_path, skill, ProjectSkillAction::Delete, Some(&Value::Object(extra)))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectSkillDeleteDialog {
    pub title: String,
    pub note: &'static str,
    pub confirm_label: &'static str,
    pub danger: bool,
}

pub fn project_skill_delete_dialog(name: &str) -> ProjectSkillDeleteDialog {
    ProjectSkillDeleteDialog {
        title: format!("Delete “{name}”?"),
        note: DELETE_NOTE,
        confirm_label: "Delete",
        danger: true,
    }
}

/// Server result for `invocation`: update version and checkbox state. On failure the caller
/// passes `None` and the checkbox reverts to the existing `model_invocation`.
pub fn apply_invocation_result(skill: &mut ProjectSkill, enabled: bool, result: Option<&Value>) {
    if let Some(result) = result {
        skill.version = result.get("version").and_then(Value::as_str).unwrap_or("").to_string();
        skill.model_invocation = enabled;
    }
}

pub fn project_skill_toast(action: ProjectSkillAction, name: &str) -> Option<String> {
    match action {
        ProjectSkillAction::Copy => Some(format!("Folder copied: {name}")),
        ProjectSkillAction::Delete => Some(format!("Deleted “{name}”")),
        ProjectSkillAction::Invocation | ProjectSkillAction::Open => None,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProjectSkillReload {
    pub load_commands: bool,
    pub reload_list: bool,
}

/// After a confirmed deletion the page refreshes commands and reloads the skill list.
pub fn project_skill_reload(action: ProjectSkillAction) -> ProjectSkillReload {
    let delete = action == ProjectSkillAction::Delete;
    ProjectSkillReload {
        load_commands: delete,
        reload_list: delete,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn catalog_listing_reports_trust_empty_count_and_row_controls() {
        let untrusted = ProjectSkillsCatalog::from_value(&json!({"trusted": false, "items": []}));
        let listing = project_skills_listing(&untrusted);
        assert_eq!(listing.title, "Project skills");
        assert_eq!(listing.notice, Some("Trust this project to load its skills."));
        assert!(listing.rows.is_empty());

        let empty = ProjectSkillsCatalog::from_value(&json!({"trusted": true, "items": []}));
        let listing = project_skills_listing(&empty);
        assert_eq!(listing.title, "Project skills · 0");
        assert_eq!(listing.notice, Some("No project skills"));

        let catalog = ProjectSkillsCatalog::from_value(&json!({
            "trusted": true,
            "items": [
                {
                    "name": "review",
                    "path": "/p/.agents/skills/review/SKILL.md",
                    "description": "Review code",
                    "version": "v1",
                    "model_invocation": true
                },
                {
                    "name": "docs",
                    "path": "/p/.freehand/skills/docs/SKILL.md",
                    "description": "Write docs",
                    "version": "v2",
                    "model_invocation": false
                }
            ]
        }));
        let listing = project_skills_listing(&catalog);
        assert_eq!(listing.title, "Project skills · 2");
        assert_eq!(listing.notice, None);
        assert_eq!(listing.rows.len(), 2);
        assert_eq!(listing.rows[0].name, "review");
        assert_eq!(listing.rows[0].checkbox_title, "Allow model invocation");
        assert_eq!(listing.rows[0].checkbox_aria_label, "Allow model invocation: review");
        assert!(listing.rows[0].model_invocation);
        assert_eq!(listing.rows[0].open_title, "Open folder");
        assert_eq!(listing.rows[0].copy_title, "Copy folder");
        assert_eq!(listing.rows[0].remove_title, "Delete");
        assert!(!listing.rows[1].model_invocation);
    }

    #[test]
    fn toggle_loads_only_when_expanding_empty_content_and_aborts_on_failed_load() {
        let mut state = ProjectSkillsPanelState::default();
        let request = state.request_toggle();
        assert!(request.expand);
        assert!(request.load);
        assert_eq!(state.complete_toggle(request, false), None);
        assert!(!state.expanded && !state.has_content);
        let view = state.complete_toggle(request, true).expect("loaded");
        assert_eq!(
            view,
            ProjectSkillsToggleView {
                list_hidden: false,
                refresh_hidden: false,
                aria_expanded: "true",
                label: "Collapse",
            }
        );
        assert!(state.expanded && state.has_content);
        let collapse = state.request_toggle();
        assert!(!collapse.expand);
        assert!(!collapse.load);
        let view = state.complete_toggle(collapse, false).expect("collapse needs no load");
        assert_eq!(view.list_hidden, true);
        assert_eq!(view.refresh_hidden, true);
        assert_eq!(view.aria_expanded, "false");
        assert_eq!(view.label, "Expand");
        let reopen = state.request_toggle();
        assert!(reopen.expand);
        assert!(!reopen.load, "content already exists after load");
        let view = state.complete_toggle(reopen, false).expect("reopen");
        assert!(!view.list_hidden);
        assert_eq!(view.aria_expanded, "true");
        assert_eq!(view.label, "Collapse");
    }

    #[test]
    fn action_payloads_carry_skill_identity_and_confirmed_invocation_or_delete() {
        let mut skill = ProjectSkill {
            name: "review".into(),
            path: "/p/.agents/skills/review/SKILL.md".into(),
            description: "Review code".into(),
            version: "v1".into(),
            model_invocation: false,
        };
        let invocation = project_skill_invocation_payload("/p", &skill, false);
        assert_eq!(invocation["folder"], "/p");
        assert_eq!(invocation["name"], "review");
        assert_eq!(invocation["path"], "/p/.agents/skills/review/SKILL.md");
        assert_eq!(invocation["version"], "v1");
        assert_eq!(invocation["action"], "invocation");
        assert_eq!(invocation["enabled"], false);
        let open = project_skill_payload("/p", &skill, ProjectSkillAction::Open, None);
        assert_eq!(open["action"], "open");
        assert!(open.get("enabled").is_none());
        assert!(open.get("confirm").is_none());
        let copy = project_skill_payload("/p", &skill, ProjectSkillAction::Copy, None);
        assert_eq!(copy["action"], "copy");
        let delete = project_skill_delete_payload("/p", &skill);
        assert_eq!(delete["action"], "delete");
        assert_eq!(delete["confirm"], true);
        assert_eq!(project_skill_toast(ProjectSkillAction::Copy, "review").as_deref(), Some("Folder copied: review"));
        assert_eq!(project_skill_toast(ProjectSkillAction::Delete, "review").as_deref(), Some("Deleted “review”"));
        assert_eq!(project_skill_toast(ProjectSkillAction::Open, "review"), None);
        assert_eq!(
            project_skill_reload(ProjectSkillAction::Delete),
            ProjectSkillReload { load_commands: true, reload_list: true }
        );
        assert_eq!(
            project_skill_reload(ProjectSkillAction::Copy),
            ProjectSkillReload { load_commands: false, reload_list: false }
        );
        let dialog = project_skill_delete_dialog("review");
        assert_eq!(dialog.title, "Delete “review”?");
        assert_eq!(dialog.note, "Move the skill folder and all its files to the Trash.");
        assert_eq!(dialog.confirm_label, "Delete");
        assert!(dialog.danger);

        apply_invocation_result(&mut skill, true, Some(&json!({"version": "v3"})));
        assert_eq!(skill.version, "v3");
        assert!(skill.model_invocation);
        apply_invocation_result(&mut skill, false, None);
        assert_eq!(skill.version, "v3");
        assert!(skill.model_invocation, "a failed update restores the old checkbox");
        apply_invocation_result(&mut skill, false, Some(&json!({"version": "v4"})));
        assert_eq!(skill.version, "v4");
        assert!(!skill.model_invocation);
    }
}
