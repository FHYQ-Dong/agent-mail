use super::{App, Operation, PAGES, Page, Prompt};
use ratatui::{
    prelude::*,
    widgets::{Block, Clear, List, ListItem, ListState, Paragraph, Tabs, Wrap},
};
const ACTIVE: Color = Color::Cyan;
fn panel(title: String) -> Block<'static> {
    Block::bordered()
        .title(format!(" {title} "))
        .border_type(ratatui::widgets::BorderType::Rounded)
        .border_style(Style::new().fg(Color::DarkGray))
        .title_style(Style::new().fg(ACTIVE).bold())
}
fn show(f: &mut Frame, area: Rect, title: String, body: String, scroll: u16) {
    f.render_widget(
        Paragraph::new(body)
            .block(panel(title))
            .wrap(Wrap { trim: false })
            .scroll((scroll, 0)),
        area,
    );
}
pub(super) fn render(f: &mut Frame, a: &App) {
    let t = |k| a.t(k);
    let area = f.area();
    if area.width < 54 || area.height < 14 {
        f.render_widget(Paragraph::new(t("small")).wrap(Wrap { trim: false }), area);
        return;
    }
    let [head, tabs, body, hint, keys] = Layout::vertical([
        Constraint::Length(1),
        Constraint::Length(1),
        Constraint::Fill(1),
        Constraint::Length(1),
        Constraint::Length(1),
    ])
    .areas(area);
    f.render_widget(
        Line::from(vec![
            " Agent Mail ".black().on_cyan().bold(),
            format!(" v{}   ", env!("CARGO_PKG_VERSION")).dark_gray(),
            a.model.query.clone().yellow(),
        ]),
        head,
    );
    f.render_widget(
        Tabs::new(
            PAGES
                .iter()
                .enumerate()
                .map(|(i, name)| format!("{} {}", i + 1, t(name))),
        )
        .divider(" ")
        .select(a.page as usize)
        .highlight_style(Style::new().fg(ACTIVE).bold().underlined()),
        tabs,
    );
    let help = match a.page {
        Page::Sessions | Page::History => {
            let is_history = a.page == Page::History;
            let b = a.model.boxes.get(a.model.focus);
            let [left, right] =
                Layout::horizontal([Constraint::Percentage(36), Constraint::Fill(1)]).areas(body);
            let mut state = ListState::default().with_selected(Some(if is_history {
                a.model.letter
            } else {
                a.model.focus
            }));
            let (items, heading): (Vec<ListItem>, String) = if is_history {
                (
                    a.model
                        .letters
                        .iter()
                        .map(|msg| {
                            ListItem::new(vec![
                                Line::from(vec![
                                    if msg.incoming {
                                        "↓ ".cyan()
                                    } else {
                                        "↑ ".green()
                                    },
                                    msg.peer.clone().into(),
                                ]),
                                Line::from(msg.time.clone()).dark_gray(),
                            ])
                        })
                        .collect(),
                    b.map(|m| m.title.clone()).unwrap_or_else(|| t("history")),
                )
            } else {
                (
                    a.model
                        .boxes
                        .iter()
                        .map(|m| {
                            ListItem::new(vec![
                                Line::from(vec![
                                    if m.unread > 0 {
                                        format!("{} ", m.unread).yellow().bold()
                                    } else {
                                        "".into()
                                    },
                                    m.title.clone().into(),
                                ]),
                                Line::from(format!(
                                    "{} · {}",
                                    if m.remote { t("remote") } else { t("local") },
                                    m.id.chars().take(8).collect::<String>()
                                ))
                                .dark_gray(),
                            ])
                        })
                        .collect(),
                    format!("{} · {}", t("sessions"), a.model.boxes.len()),
                )
            };
            f.render_stateful_widget(
                List::new(items)
                    .block(panel(heading))
                    .highlight_style(Style::new().fg(Color::Black).bg(ACTIVE).bold())
                    .highlight_symbol("▌ "),
                left,
                &mut state,
            );
            let (title, detail) = if !a.report.is_empty() {
                (t("status"), a.report.clone())
            } else if is_history {
                if let Some(m) = a.model.letters.get(a.model.letter) {
                    (
                        format!(
                            "{} · {}",
                            if m.incoming { t("incoming") } else { t("out") },
                            t(if m.state == "new" && !m.incoming {
                                "unconfirmed"
                            } else {
                                m.state
                            })
                        ),
                        format!(
                            "{}   {}\n{}   {}\n\n{}",
                            t("peer"),
                            m.peer,
                            t("when"),
                            m.time,
                            m.body
                        ),
                    )
                } else {
                    (
                        t("history"),
                        if b.is_none() {
                            t("choose")
                        } else {
                            t("no-mail")
                        },
                    )
                }
            } else if let Some(m) = b {
                (
                    m.title.clone(),
                    format!(
                        "{}\n{}\n\n{}    {}\n{}    {}\n{}    {}\n{}    {}",
                        t("id"),
                        m.id,
                        t("new"),
                        m.unread,
                        t("project"),
                        m.project,
                        t("tags"),
                        m.tags,
                        t("wake-policy"),
                        t(if m.codex { m.wake } else { "none" })
                    ),
                )
            } else {
                (t("sessions"), t("empty"))
            };
            show(
                f,
                right,
                title,
                detail,
                if a.report.is_empty() {
                    a.model.scroll
                } else {
                    a.report_scroll
                },
            );
            if is_history {
                "history-help"
            } else {
                "sessions-help"
            }
        }
        Page::Devices => {
            let state = |suffix: &str| {
                if a.db.with_extension(suffix).is_file() {
                    t("present")
                } else {
                    t("absent")
                }
            };
            let mut info = format!(
                "{}\n{}\n{}   {}     {}   {}\n{}   {}\n{}\n\n{}\n{}",
                t("database"),
                a.db.display(),
                t("key"),
                state("sqlite3.device"),
                t("sync"),
                state("sqlite3.sync.device"),
                t("peers"),
                a.model.peer_count,
                t("no-service"),
                t("init-hint"),
                t("enroll-hint")
            );
            if !a.report.is_empty() {
                info = format!("{}\n\n{}", a.report, info)
            }
            show(f, body, t("devices"), info, a.report_scroll);
            "device-help"
        }
        Page::Setup => {
            let info = if a.report.is_empty() {
                format!("{}\n\n{}", t("setup-intro"), t("setup-note"))
            } else {
                a.report.clone()
            };
            show(f, body, t("setup"), info, a.report_scroll);
            "setup-help"
        }
    };
    f.render_widget(Line::from(t(help)).cyan(), hint);
    f.render_widget(Line::from(t("controls")).gray(), keys);
    if let Some(mode) = &a.prompt {
        let rect = body.inner(Margin::new(2, body.height.saturating_sub(9) / 2));
        let (title, body, action) = match mode {
            Prompt::Search => (t("filter"), a.input.clone(), "input"),
            Prompt::Url => (t("pair-url"), a.input.clone(), "input"),
            Prompt::BrowserUrl => (
                t("pair-url"),
                format!(
                    "{} {}\n{}",
                    t("pair-default"),
                    crate::device::DEFAULT_URL,
                    a.input
                ),
                "input",
            ),
            Prompt::Tenant(_) => (t("pair-tenant"), a.input.clone(), "input"),
            Prompt::Token(..) => (
                t("pair-token"),
                "*".repeat(a.input.chars().count().min(64)),
                "input",
            ),
            Prompt::Wake(id, title) => (t("wake-policy"), format!("{title}\n{id}"), "wake-prompt"),
            Prompt::Confirm(label, op) => (
                t(label),
                match op {
                    Operation::Pair(url, tenant, _) => format!("{url}\n{tenant}"),
                    Operation::Wake(_, id) => id.clone(),
                    _ => format!("agent-mail {}", op.args().join(" ")),
                },
                "confirm",
            ),
        };
        f.render_widget(Clear, rect);
        show(f, rect, title, format!("{}\n\n{}", t(action), body), 0);
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::tui::Messages;
    use crossterm::event::{KeyCode, KeyModifiers};
    use ratatui::backend::TestBackend;
    fn screen(a: &App) -> String {
        let mut term = Terminal::new(TestBackend::new(90, 24)).unwrap();
        term.draw(|f| render(f, a)).unwrap();
        // Ratatui skips the padding cells following double-width CJK glyphs.
        term.backend().to_string()
    }
    #[test]
    fn navigates_and_masks() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("agent-mail.sqlite3");
        let _writer = crate::mail::open(&path).unwrap();
        let mut app = App::new(&path, Messages::load(Some("en")).unwrap()).unwrap();
        let press = |a: &mut App, c: char| {
            a.key(crossterm::event::KeyEvent::new(
                KeyCode::Char(c),
                KeyModifiers::NONE,
            ))
            .unwrap()
        };
        assert!(screen(&app).contains("No mailbox"));
        press(&mut app, '3');
        press(&mut app, 'b');
        assert!(screen(&app).contains(crate::device::DEFAULT_URL));
        app.edit(KeyCode::Esc).unwrap();
        assert!(app.pending.is_none());
        press(&mut app, '1');
        press(&mut app, 'l');
        press(&mut app, '3');
        assert!(screen(&app).contains("设备密钥"));
        app.enter(Prompt::Token("https://example.org".into(), "tenant".into()));
        app.put("abc_test_secret");
        let view = screen(&app);
        assert!(view.contains("********"));
        assert!(!view.contains("abc_test_secret"));
        app.edit(KeyCode::Enter).unwrap();
        assert!(!screen(&app).contains("abc_test_secret"));
        app.edit(KeyCode::Esc).unwrap();
        assert!(app.pending.is_none());
    }
}
