//! Register a Codex mailbox from local session metadata. Never open rollouts.
use super::{Messages, clean};
use crate::wake;
use crossterm::event::{KeyCode, KeyEvent, KeyEventKind, KeyModifiers};
use ratatui::{
    prelude::*,
    widgets::{Block, List, ListItem, ListState, Paragraph, Wrap},
};
use std::{
    collections::HashMap,
    fs::File,
    io::{BufRead, BufReader},
    path::Path,
    time::Duration,
};

fn save(path: &Path, id: &str, title: &str) -> anyhow::Result<String> {
    anyhow::ensure!(wake::valid_uuid(id), "Invalid Codex thread ID");
    let db =
        rusqlite::Connection::open_with_flags(path, rusqlite::OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.busy_timeout(Duration::from_millis(500))?;
    crate::mail::ensure_mailbox(&db, id, title)
}

struct Session {
    id: String,
    title: String,
    updated: String,
}

fn index(path: &Path) -> Vec<Session> {
    let Ok(file) = File::open(path) else {
        return Vec::new();
    };
    // Codex appends a new row when the user renames a thread.
    let mut rows = HashMap::new();
    for line in BufReader::new(file).lines().map_while(Result::ok) {
        let Ok(row) = serde_json::from_str::<serde_json::Value>(&line) else {
            continue;
        };
        let Some(id) = row["id"].as_str().filter(|s| wake::valid_uuid(s)) else {
            continue;
        };
        let text = |key: &str| clean(row[key].as_str().unwrap_or_default()).replace('\n', " ");
        rows.insert(
            id.to_owned(),
            Session {
                id: id.to_owned(),
                title: text("thread_name"),
                updated: text("updated_at"),
            },
        );
    }
    let mut sessions: Vec<_> = rows.into_values().collect();
    sessions.sort_by(|a, b| b.updated.cmp(&a.updated).then(a.id.cmp(&b.id)));
    sessions
}

pub(super) enum Outcome {
    Editing,
    Cancel,
    Selected(String),
}

enum Step {
    Choose,
    Name,
    Confirm,
}

pub(super) struct Registration {
    sessions: Vec<Session>,
    step: Step,
    focus: usize,
    input: String,
    thread: String,
    error: String,
}

impl Registration {
    pub(super) fn new() -> Self {
        Self::from_sessions(
            wake::home()
                .map(|p| index(&p.join("session_index.jsonl")))
                .unwrap_or_default(),
        )
    }

    fn from_sessions(sessions: Vec<Session>) -> Self {
        Self {
            sessions,
            step: Step::Choose,
            focus: 0,
            input: String::new(),
            thread: String::new(),
            error: String::new(),
        }
    }

    fn matches(&self) -> Vec<&Session> {
        let q = self.input.trim().to_lowercase();
        let exact = wake::valid_uuid(&q);
        self.sessions
            .iter()
            .filter(|s| s.id.contains(&q) || (!exact && s.title.to_lowercase().contains(&q)))
            .collect()
    }

    pub(super) fn paste(&mut self, text: &str) {
        if matches!(self.step, Step::Confirm) {
            return;
        }
        self.focus = 0;
        let room = 128usize.saturating_sub(self.input.chars().count());
        self.input
            .extend(clean(text).replace('\n', " ").chars().take(room));
    }

    pub(super) fn key(&mut self, key: KeyEvent, db: &Path, lang: &Messages) -> Outcome {
        use KeyCode::*;
        self.error.clear();
        if key.code == Esc {
            return Outcome::Cancel;
        }
        if key.code == Enter && key.kind == KeyEventKind::Repeat {
            return Outcome::Editing;
        }
        match (&self.step, key.code) {
            (Step::Choose, Up) => self.focus = self.focus.saturating_sub(1),
            (Step::Choose, Down) => {
                self.focus = (self.focus + 1).min(self.matches().len().saturating_sub(1))
            }
            (Step::Choose, Enter) => {
                let (id, name) = if let Some(s) = self.matches().get(self.focus) {
                    (s.id.clone(), s.title.chars().take(128).collect())
                } else {
                    let id = self.input.trim().to_ascii_lowercase();
                    if !wake::valid_uuid(&id) {
                        return Outcome::Editing;
                    }
                    (id, String::new())
                };
                self.thread = id;
                self.input = name;
                self.step = Step::Name;
            }
            (Step::Name, Enter) if !self.input.trim().is_empty() => {
                self.input = self.input.trim().to_string();
                self.step = Step::Confirm;
            }
            (Step::Confirm, Backspace) => self.step = Step::Name,
            (Step::Confirm, Enter) => match save(db, &self.thread, &self.input) {
                Ok(id) => return Outcome::Selected(id),
                Err(_) => self.error = lang.t("reg-error"),
            },
            (Step::Confirm, _) => (),
            (_, Backspace) => {
                self.input.pop();
                self.focus = 0;
            }
            (_, Char('u' | 'U')) if key.modifiers.contains(KeyModifiers::CONTROL) => {
                self.input.clear();
                self.focus = 0;
            }
            (_, Char(c))
                if !key
                    .modifiers
                    .intersects(KeyModifiers::CONTROL | KeyModifiers::ALT) =>
            {
                self.paste(&c.to_string())
            }
            _ => (),
        }
        Outcome::Editing
    }

    pub(super) fn render(&self, f: &mut Frame, lang: &Messages) {
        let block = Block::bordered().title(lang.t("reg-heading").cyan().bold());
        let area = block.inner(f.area());
        f.render_widget(block, f.area());
        let [head, body, hint] = Layout::vertical([
            Constraint::Length(1),
            Constraint::Fill(1),
            Constraint::Length(2),
        ])
        .areas(area);
        let mut help = "reg-choose";
        if matches!(self.step, Step::Choose) {
            f.render_widget(Line::from(lang.t("reg-search")).cyan(), head);
            let [query, items, info] = Layout::vertical([
                Constraint::Length(1),
                Constraint::Fill(1),
                Constraint::Length(1),
            ])
            .areas(body);
            let line = Line::from(format!("> {}▏", self.input)).yellow();
            let offset = line.width().saturating_sub(query.width as usize) as u16;
            f.render_widget(Paragraph::new(line).scroll((0, offset)), query);
            let rows = self.matches();
            let id = self.input.trim().to_ascii_lowercase();
            if let Some(current) = rows.get(self.focus) {
                let list = List::new(rows.iter().map(|s| {
                    ListItem::new(format!(
                        "{}  {}  {}",
                        s.updated.get(..10).unwrap_or(""),
                        &s.id[28..],
                        s.title
                    ))
                }))
                .highlight_style(Style::new().black().on_cyan());
                let mut state = ListState::default().with_selected(Some(self.focus));
                f.render_stateful_widget(list, items, &mut state);
                f.render_widget(Line::from(current.id.as_str()).cyan(), info);
            } else if wake::valid_uuid(&id) {
                f.render_widget(Line::from(id).cyan(), items);
            } else {
                f.render_widget(
                    Paragraph::new(lang.t("reg-empty")).wrap(Wrap { trim: false }),
                    items,
                );
            }
        } else {
            f.render_widget(Line::from(self.thread.as_str()).cyan(), head);
            let [name, note] =
                Layout::vertical([Constraint::Fill(1), Constraint::Length(3)]).areas(body);
            let cursor = if matches!(self.step, Step::Confirm) {
                help = "reg-confirm";
                ""
            } else {
                help = "reg-edit";
                "▏"
            };
            let text = format!("{}\n{}{cursor}", lang.t("reg-name"), self.input);
            f.render_widget(
                Paragraph::new(text).yellow().wrap(Wrap { trim: false }),
                name,
            );
            let note_text = if self.error.is_empty() {
                lang.t("reg-note").gray()
            } else {
                self.error.as_str().red()
            };
            f.render_widget(Paragraph::new(note_text).wrap(Wrap { trim: false }), note);
        }
        f.render_widget(
            Paragraph::new(lang.t(help))
                .cyan()
                .wrap(Wrap { trim: false }),
            hint,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mail;
    use ratatui::backend::TestBackend;
    use serde_json::json;

    const A: &str = "018dbba2-3456-7890-8888-000000000001";
    const B: &str = "018dbba2-3456-7890-8888-000000000002";

    fn press(form: &mut Registration, key: KeyCode, db: &Path) -> Outcome {
        form.key(
            KeyEvent::new(key, KeyModifiers::NONE),
            db,
            &Messages::load(Some("en")).unwrap(),
        )
    }

    #[test]
    fn same_titles_stay_distinct_and_selection_needs_confirmation() {
        let tmp = tempfile::tempdir().unwrap();
        let file = tmp.path().join("session_index.jsonl");
        let row = |id: &str, title: &str, date: &str| {
            json!({"id":id,"thread_name":title,"updated_at":date}).to_string()
        };
        std::fs::write(
            &file,
            [
                row(A, "old", "2026-02-01"),
                row(B, "邮箱", "2026-02-04"),
                row(A, "邮箱", "2026-02-03"),
                row("not-a-uuid", "invalid", "2026-02-05"),
                "{".into(),
            ]
            .join("\n"),
        )
        .unwrap();
        let db = tmp.path().join("test.sqlite3");
        let conn = mail::open(&db).unwrap();
        let mut form = Registration::from_sessions(index(&file));
        assert_eq!(form.sessions.len(), 2);
        form.paste("邮箱");
        assert_eq!(form.matches()[0].id, B);
        press(&mut form, KeyCode::Down, &db);
        let mut term = Terminal::new(TestBackend::new(54, 14)).unwrap();
        let lang = Messages::load(Some("zh-CN")).unwrap();
        term.draw(|f| form.render(f, &lang)).unwrap();
        assert!(term.backend().to_string().contains(A));
        press(&mut form, KeyCode::Enter, &db);
        assert_eq!(form.thread, A);
        press(&mut form, KeyCode::Enter, &db);
        assert_eq!(mail::sessions(&conn, "").unwrap()["sessions"], json!([]));
        assert!(matches!(
            press(&mut form, KeyCode::Enter, &db),
            Outcome::Selected(_)
        ));
        assert_eq!(
            mail::sessions(&conn, "").unwrap()["sessions"][0]["title"],
            "邮箱"
        );
        assert!(!db.with_extension("sqlite3.wake.json").exists());
    }

    #[test]
    fn manual_uuid_supports_cancel_and_edit_before_saving() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("test.sqlite3");
        let mut form = Registration::from_sessions(index(&tmp.path().join("missing")));
        form.paste("not a thread");
        press(&mut form, KeyCode::Enter, &db);
        assert!(matches!(form.step, Step::Choose));
        assert!(matches!(
            press(&mut form, KeyCode::Esc, &db),
            Outcome::Cancel
        ));
        assert!(!db.exists());
        let conn = mail::open(&db).unwrap();
        let mut form = Registration::from_sessions(vec![]);
        form.paste(&A.to_uppercase());
        press(&mut form, KeyCode::Enter, &db);
        press(&mut form, KeyCode::Enter, &db);
        assert!(matches!(form.step, Step::Name));
        form.paste("本机");
        press(&mut form, KeyCode::Enter, &db);
        press(&mut form, KeyCode::Backspace, &db);
        form.paste("邮箱");
        press(&mut form, KeyCode::Enter, &db);
        assert!(matches!(
            press(&mut form, KeyCode::Enter, &db),
            Outcome::Selected(_)
        ));
        assert_eq!(
            mail::sessions(&conn, "").unwrap()["sessions"][0]["title"],
            "本机邮箱"
        );
    }

    #[test]
    fn registration_preserves_existing_mailbox_and_metadata() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("test.sqlite3");
        let mut conn = mail::open(&db).unwrap();
        let old = mail::call(
            &mut conn,
            A,
            "register_session",
            &json!({
                "title":"existing","project":"project","tags":["tag"]
            }),
        )
        .unwrap();
        let before = mail::sessions(&conn, "").unwrap();
        assert_eq!(save(&db, A, "new title").unwrap(), old["mailbox_id"]);
        let timeline = mail::call(
            &mut conn,
            A,
            "host_timeline",
            &json!({"turn":"test","title":"host title"}),
        )
        .unwrap();
        assert_eq!(timeline["mailbox_id"], old["mailbox_id"]);
        assert_eq!(mail::sessions(&conn, "").unwrap(), before);
        assert!(save(&db, "invalid", "bad").is_err());
        assert!(save(&db, B, "  ").is_err());
    }

    #[test]
    fn completing_registration_selects_the_new_box_despite_a_filter() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("test.sqlite3");
        let _writer = mail::open(&db).unwrap();
        save(&db, A, "A").unwrap();
        let mut app = super::super::App::new(&db, Messages::load(Some("en")).unwrap()).unwrap();
        app.model.query = "no match".into();
        app.model.refresh().unwrap();
        app.registration = Some(Registration::from_sessions(vec![]));
        app.put(B);
        let enter = KeyEvent::new(KeyCode::Enter, KeyModifiers::NONE);
        app.key(enter).unwrap();
        app.put("邮箱 ");
        assert!(
            !app.key(KeyEvent::new(KeyCode::Char('q'), KeyModifiers::NONE))
                .unwrap()
        );
        app.key(enter).unwrap();
        app.key(enter).unwrap();
        assert!(app.registration.is_none());
        assert!(app.model.query.is_empty());
        assert_eq!(app.model.boxes[app.model.focus].title, "邮箱 q");
    }
}
