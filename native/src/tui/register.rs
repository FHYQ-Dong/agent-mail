//! Register local mailboxes using the same keys as the host adapters.
//! Only Codex has a local search index. Never open conversation rollouts.
use super::{Messages, clean};
use crate::{mail, wake};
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
    if let Some((harness, session)) = id.split_once(':') {
        anyhow::ensure!(
            mail::fixed_thread(harness, session)? == id,
            "Invalid binding"
        );
    } else {
        anyhow::ensure!(wake::valid_uuid(id), "Invalid Codex thread ID");
    }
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
    Host,
    Choose,
    Harness,
    Session,
    Name,
    Confirm,
}

const HOSTS: [&str; 4] = ["Codex", "Claude Code", "DeepSeek Harness", "MCP"];

// Wrap at cell boundaries so the scroll limit matches what we render,
// including IDs with spaces and double-width titles in narrow terminals.
fn preview_lines(value: &str, width: u16, color: Color) -> Vec<Line<'static>> {
    let mut lines = Vec::new();
    let mut line = String::new();
    let mut used = 0;
    for g in Line::from(value).styled_graphemes(Style::default()) {
        let len = Span::raw(g.symbol).width();
        if used + len > usize::from(width) {
            lines.push(Line::from(std::mem::take(&mut line)).fg(color));
            used = 0;
        }
        line.push_str(g.symbol);
        used += len;
    }
    lines.push(Line::from(line).fg(color));
    lines
}

pub(super) struct Registration {
    sessions: Vec<Session>,
    step: Step,
    focus: usize,
    input: String,
    harness: String,
    thread: String,
    error: Option<&'static str>,
    scroll: u16,
}

impl Registration {
    pub(super) fn new() -> Self {
        Self {
            step: Step::Host,
            ..Self::from_sessions(Vec::new())
        }
    }

    fn from_sessions(sessions: Vec<Session>) -> Self {
        Self {
            sessions,
            step: Step::Choose,
            focus: 0,
            input: String::new(),
            harness: "codex".into(),
            thread: String::new(),
            error: None,
            scroll: 0,
        }
    }

    fn choose_host(&mut self, choice: usize) {
        if choice == 0 {
            *self = Self::from_sessions(
                wake::home()
                    .map(|p| index(&p.join("session_index.jsonl")))
                    .unwrap_or_default(),
            );
            return;
        }
        self.focus = 0;
        self.harness = match choice {
            1 => "claude-code",
            2 => "deepseek",
            _ => "",
        }
        .into();
        self.step = if self.harness.is_empty() {
            Step::Harness
        } else {
            Step::Session
        };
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
        if matches!(self.step, Step::Host | Step::Confirm) {
            return;
        }
        self.focus = 0;
        self.error = None;
        if matches!(self.step, Step::Harness | Step::Session) {
            // Never silently strip or truncate a binding into a different session.
            if text.chars().any(char::is_control)
                || clean(text) != text
                || self.input.len() + text.len() > 512
            {
                self.input.clear();
                self.error = Some("reg-invalid-id");
            } else {
                self.input.push_str(text);
            }
            return;
        }
        let room = 128usize.saturating_sub(self.input.chars().count());
        self.input
            .extend(clean(text).replace('\n', " ").chars().take(room));
    }

    pub(super) fn key(&mut self, key: KeyEvent, db: &Path, _lang: &Messages) -> Outcome {
        use KeyCode::*;
        self.error = None;
        if key.code == Esc {
            return Outcome::Cancel;
        }
        if key.code == Enter && key.kind == KeyEventKind::Repeat {
            return Outcome::Editing;
        }
        match (&self.step, key.code) {
            (Step::Host, Up) => self.focus = self.focus.saturating_sub(1),
            (Step::Host, Down) => self.focus = (self.focus + 1).min(HOSTS.len() - 1),
            (Step::Host, Enter) => self.choose_host(self.focus),
            (Step::Host, Char(c @ '1'..='4')) => self.choose_host(c as usize - '1' as usize),
            (Step::Host, _) => (),
            (Step::Harness, Enter) => {
                if !mail::valid_harness(&self.input)
                    || matches!(self.input.as_str(), "codex" | "claude-code" | "deepseek")
                {
                    self.error = Some("reg-invalid-host");
                } else {
                    self.harness = std::mem::take(&mut self.input);
                    self.step = Step::Session;
                }
            }
            (Step::Session, Enter) => {
                if let Ok(key) = mail::fixed_thread(&self.harness, &self.input) {
                    self.thread = key;
                    self.input.clear();
                    self.step = Step::Name;
                } else {
                    self.error = Some("reg-invalid-id");
                }
            }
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
                self.scroll = 0;
                self.step = Step::Confirm;
            }
            (Step::Name, Enter) => self.error = Some("reg-missing-name"),
            (Step::Confirm, PageUp) => self.scroll = self.scroll.saturating_sub(2),
            (Step::Confirm, PageDown) => self.scroll = self.scroll.saturating_add(2),
            (Step::Confirm, Backspace) => {
                self.scroll = 0;
                self.step = Step::Name;
            }
            (Step::Confirm, Enter) => match save(db, &self.thread, &self.input) {
                Ok(id) => return Outcome::Selected(id),
                Err(_) => self.error = Some("reg-error"),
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
        if matches!(self.step, Step::Host) {
            f.render_widget(Line::from(lang.t("reg-host")).cyan(), head);
            let [options, details] =
                Layout::vertical([Constraint::Length(5), Constraint::Fill(1)]).areas(body);
            let list = List::new(
                HOSTS
                    .iter()
                    .enumerate()
                    .map(|(n, host)| ListItem::new(format!(" {}   {host}", n + 1))),
            )
            .highlight_style(Style::new().black().on_cyan());
            let mut state = ListState::default().with_selected(Some(self.focus));
            f.render_stateful_widget(list, options, &mut state);
            let key = ["reg-search", "reg-claude", "reg-deepseek", "reg-mcp"][self.focus];
            f.render_widget(
                Paragraph::new(lang.t(key)).wrap(Wrap { trim: false }),
                details,
            );
        } else if matches!(self.step, Step::Harness | Step::Session) {
            let (field, hint) = match self.harness.as_str() {
                "" => ("reg-harness", "reg-mcp"),
                "claude-code" => ("reg-id", "reg-claude"),
                "deepseek" => ("reg-id", "reg-deepseek"),
                _ => ("reg-id", "reg-fixed"),
            };
            f.render_widget(
                Line::from(format!("{}  {}", lang.t(field), self.harness)).cyan(),
                head,
            );
            let [query, info, warning] = Layout::vertical([
                Constraint::Length(1),
                Constraint::Fill(1),
                Constraint::Length(3),
            ])
            .areas(body);
            let line = Line::from(format!("> {}▏", self.input)).yellow();
            let offset = line.width().saturating_sub(query.width as usize) as u16;
            f.render_widget(Paragraph::new(line).scroll((0, offset)), query);
            f.render_widget(
                Paragraph::new(lang.t(hint)).wrap(Wrap { trim: false }),
                info,
            );
            if let Some(error) = self.error {
                f.render_widget(
                    Paragraph::new(lang.t(error))
                        .red()
                        .wrap(Wrap { trim: false }),
                    warning,
                );
            }
            help = "reg-next";
        } else if matches!(self.step, Step::Choose) {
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
            let [details, note] =
                Layout::vertical([Constraint::Fill(1), Constraint::Length(3)]).areas(body);
            if matches!(self.step, Step::Confirm) {
                help = "reg-confirm";
                f.render_widget(Line::from(lang.t("reg-review")).cyan(), head);
                let mut lines = preview_lines(&self.thread, details.width, Color::Cyan);
                lines.push(Line::from(lang.t("reg-name")));
                lines.extend(preview_lines(&self.input, details.width, Color::Yellow));
                let max = (lines.len() as u16).saturating_sub(details.height);
                f.render_widget(
                    Paragraph::new(lines).scroll((self.scroll.min(max), 0)),
                    details,
                );
            } else {
                help = "reg-edit";
                f.render_widget(Line::from(self.thread.as_str()).cyan(), head);
                f.render_widget(
                    Paragraph::new(format!("{}\n{}▏", lang.t("reg-name"), self.input))
                        .yellow()
                        .wrap(Wrap { trim: false }),
                    details,
                );
            }
            let note_text = if let Some(error) = self.error {
                lang.t(error).red()
            } else {
                lang.t(if self.harness == "codex" {
                    "reg-note"
                } else {
                    "reg-connect"
                })
                .gray()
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
    fn host_selection_and_namespaced_ids_match_the_adapters() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("agent-mail.sqlite3");
        let conn = mail::open(&db).unwrap();
        save(&db, A, "Codex").unwrap();
        for (choice, harness) in [('2', "claude-code"), ('3', "deepseek"), ('4', "my-host_2")] {
            let mut form = Registration::new();
            press(&mut form, KeyCode::Char(choice), &db);
            if choice == '4' {
                form.paste(harness);
                press(&mut form, KeyCode::Enter, &db);
            }
            form.paste(A);
            press(&mut form, KeyCode::Enter, &db);
            let key = format!("{harness}:{A}");
            assert_eq!(form.thread, key);
            assert!(!wake::valid_uuid(&key));
            form.paste("same title");
            press(&mut form, KeyCode::Enter, &db);
            assert_eq!(
                conn.query_row(
                    "SELECT count(*) FROM sessions WHERE thread=?",
                    [&key],
                    |r| r.get::<_, i64>(0)
                )
                .unwrap(),
                0
            );
            let Outcome::Selected(id) = press(&mut form, KeyCode::Enter, &db) else {
                panic!("missing selection");
            };
            assert_eq!(save(&db, &key, "other title").unwrap(), id);
            assert_eq!(
                conn.query_row(
                    "SELECT title FROM sessions WHERE id=? AND thread=?",
                    [&id, &key],
                    |r| r.get::<_, String>(0)
                )
                .unwrap(),
                "same title"
            );
        }
        assert_eq!(
            mail::sessions(&conn, "").unwrap()["sessions"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
        assert!(!db.with_extension("sqlite3.wake.json").exists());
    }

    #[test]
    fn invalid_bindings_cannot_alias_or_partially_register() {
        let tmp = tempfile::tempdir().unwrap();
        let db = tmp.path().join("test.sqlite3");
        let mut form = Registration::new();
        press(&mut form, KeyCode::Char('4'), &db);
        for bad in [
            "codex",
            "claude-code",
            "deepseek",
            "4name",
            "MyHost",
            "bad/name",
            "host:sub",
        ] {
            form.paste(bad);
            press(&mut form, KeyCode::Enter, &db);
            assert!(matches!(form.step, Step::Harness));
            assert!(form.error.is_some());
            form.input.clear();
        }
        form.paste("other");
        press(&mut form, KeyCode::Enter, &db);
        for bad in ["", "   ", "a\nb", "one\u{202e}two", &"a".repeat(513)] {
            form.paste(bad);
            press(&mut form, KeyCode::Enter, &db);
            assert!(matches!(form.step, Step::Session));
            form.input.clear();
        }
        form.paste("中文:Session-1");
        press(&mut form, KeyCode::Enter, &db);
        assert_eq!(form.thread, "other:中文:Session-1");
        assert!(matches!(
            press(&mut form, KeyCode::Esc, &db),
            Outcome::Cancel
        ));
        assert!(!db.exists());
    }

    #[test]
    fn host_menu_and_connection_help_fit_small_terminals() {
        let mut term = Terminal::new(TestBackend::new(54, 14)).unwrap();
        for lang in ["zh-CN", "en"] {
            let lang = Messages::load(Some(lang)).unwrap();
            let mut form = Registration::new();
            term.draw(|f| form.render(f, &lang)).unwrap();
            let screen = term.backend().to_string();
            for host in HOSTS {
                assert!(screen.contains(host));
            }
            form.choose_host(1);
            term.draw(|f| form.render(f, &lang)).unwrap();
            assert!(
                term.backend()
                    .to_string()
                    .contains("CLAUDE_CODE_SESSION_ID")
            );
        }
    }

    #[test]
    fn preview_keeps_unicode_clusters_intact() {
        let title = "中e\u{301}👩🏽‍💻🇨🇳".repeat(14);
        for width in [52, 53, 77] {
            let lines = preview_lines(&title, width, Color::Yellow);
            assert!(lines.iter().all(|l| l.width() <= usize::from(width)));
            let clusters = |line: &Line| {
                line.styled_graphemes(Style::default())
                    .map(|g| g.symbol.to_owned())
                    .collect::<Vec<_>>()
            };
            assert_eq!(
                lines.iter().flat_map(clusters).collect::<Vec<_>>(),
                clusters(&Line::from(title.as_str()))
            );
        }
    }

    #[test]
    fn preview_scrolls_to_the_end_of_long_session_ids_and_titles() {
        let lang = Messages::load(Some("zh-CN")).unwrap();
        let mut form = Registration::new();
        form.choose_host(1);
        let db = Path::new("unused");
        form.paste(&format!("{}END", ("a".repeat(49) + " ").repeat(10)));
        press(&mut form, KeyCode::Enter, db);
        form.paste(&format!("{}末尾", "中".repeat(126)));
        press(&mut form, KeyCode::Enter, db);
        let mut term = Terminal::new(TestBackend::new(54, 14)).unwrap();
        let mut seen_end = false;
        for _ in 0..10 {
            term.draw(|f| form.render(f, &lang)).unwrap();
            seen_end |= term.backend().to_string().contains("END");
            press(&mut form, KeyCode::PageDown, db);
        }
        assert!(seen_end);
        assert!(term.backend().to_string().contains("末尾"));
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
