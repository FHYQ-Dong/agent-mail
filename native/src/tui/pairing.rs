//! Pairing requests are hints. The only local write is the explicit review → Y action.
use super::{Messages, model::clean};
use crate::device::peers::{self, Offer, Outcome, Peer, Scope};
use crossterm::event::{KeyCode, KeyEvent, KeyEventKind, KeyModifiers};
use ratatui::{
    prelude::*,
    widgets::{Block, List, ListItem, ListState, Paragraph, Wrap},
};
use std::{collections::BTreeSet, path::Path, sync::mpsc, thread};

enum Step {
    Browse,
    Verify,
    Choose,
    Review,
    Saving,
    Saved(Outcome),
}

enum Response {
    Found(Vec<Peer>),
    Prepared(Option<Offer>),
    Saved(Outcome),
}

struct Selection {
    offer: Offer,
    selected: BTreeSet<String>,
    tags: Vec<String>,
    by_tag: bool,
    all: bool,
    pos: usize,
    review: usize,
    empty: bool,
}

impl Selection {
    fn new(offer: Offer) -> Self {
        let selected = match &offer.scope {
            Scope::Selected(ids) => ids.iter().cloned().collect(),
            Scope::All => BTreeSet::new(),
        };
        let all = matches!(offer.scope, Scope::All);
        let tags: BTreeSet<_> = offer
            .mailboxes
            .iter()
            .flat_map(|m| m.tags.iter().cloned())
            .collect();
        Self {
            offer,
            selected,
            tags: tags.into_iter().collect(),
            by_tag: false,
            all,
            pos: 0,
            review: 0,
            empty: false,
        }
    }

    fn scope(&self) -> Scope {
        if self.all {
            Scope::All
        } else {
            Scope::Selected(self.selected.iter().cloned().collect())
        }
    }

    fn len(&self) -> usize {
        if self.by_tag {
            self.tags.len()
        } else {
            self.offer.mailboxes.len()
        }
    }

    fn toggle(&mut self) {
        if self.all || self.pos >= self.len() {
            return;
        }
        let ids: Vec<_> = self
            .offer
            .mailboxes
            .iter()
            .enumerate()
            .filter_map(|(i, m)| {
                let matched = if self.by_tag {
                    m.tags.contains(&self.tags[self.pos])
                } else {
                    i == self.pos
                };
                matched.then_some(&m.id)
            })
            .collect();
        let remove = ids.iter().all(|id| self.selected.contains(*id));
        for id in ids {
            if remove {
                self.selected.remove(id);
            } else {
                self.selected.insert(id.clone());
            }
        }
        self.empty = false;
    }
}

pub(super) struct Pairing {
    step: Step,
    peers: Vec<Peer>,
    pos: usize,
    selection: Option<Selection>,
    pending: Option<mpsc::Receiver<anyhow::Result<Response>>>,
    note: Option<&'static str>,
}

fn move_position(pos: &mut usize, key: KeyCode, len: usize) {
    let max = len.saturating_sub(1);
    match key {
        KeyCode::Up | KeyCode::Char('k') => *pos = pos.saturating_sub(1),
        KeyCode::Down | KeyCode::Char('j') => *pos = (*pos + 1).min(max),
        KeyCode::Home => *pos = 0,
        KeyCode::End => *pos = max,
        _ => (),
    }
}

impl Pairing {
    fn empty() -> Self {
        Self {
            step: Step::Browse,
            peers: vec![],
            pos: 0,
            selection: None,
            pending: None,
            note: None,
        }
    }

    pub(super) fn start(db: &Path) -> Self {
        let mut page = Self::empty();
        page.refresh(db);
        page
    }

    fn launch(
        &mut self,
        db: &Path,
        work: impl FnOnce(&Path) -> anyhow::Result<Response> + Send + 'static,
    ) {
        self.note = None;
        let db = db.to_owned();
        let (send, receive) = mpsc::sync_channel(1);
        self.pending = Some(receive);
        thread::spawn(move || {
            let _ = send.send(work(&db));
        });
    }

    fn refresh(&mut self, db: &Path) {
        self.launch(db, |db| peers::discover(db).map(Response::Found));
    }

    pub(super) fn poll(&mut self) {
        let Some(rx) = &self.pending else { return };
        let result = match rx.try_recv() {
            Err(mpsc::TryRecvError::Empty) => return,
            Err(mpsc::TryRecvError::Disconnected) => None,
            Ok(r) => r.ok(),
        };
        self.pending = None;
        self.step = Step::Browse;
        self.selection = None;
        match result {
            Some(Response::Found(list)) => {
                self.pos = self
                    .peers
                    .get(self.pos)
                    .and_then(|old| list.iter().position(|p| p.id == old.id))
                    .unwrap_or(0);
                self.peers = list;
            }
            Some(Response::Prepared(Some(offer))) => {
                self.selection = Some(Selection::new(offer));
                self.step = Step::Verify;
            }
            Some(Response::Prepared(None)) => self.note = Some("peer-wait"),
            Some(Response::Saved(result)) => self.step = Step::Saved(result),
            None => {
                self.peers.clear();
                self.pos = 0;
                self.note = Some("peer-failed");
            }
        }
    }

    pub(super) fn key(&mut self, event: KeyEvent, db: &Path, lang: &mut Messages) -> bool {
        use KeyCode::*;
        let key = match event.code {
            Char(c) => Char(c.to_ascii_lowercase()),
            code => code,
        };
        if event.kind != KeyEventKind::Press
            && !(event.kind == KeyEventKind::Repeat && matches!(key, Up | Down | Char('j' | 'k')))
        {
            return false;
        }
        if key == Esc || key == Char('c') && event.modifiers.contains(KeyModifiers::CONTROL) {
            // A final save may already have committed. Wait for its actual outcome.
            return !matches!(self.step, Step::Saving);
        }
        if key == Char('l') {
            lang.zh = !lang.zh;
            return false;
        }
        if self.pending.is_some() {
            return false;
        }
        if matches!(self.step, Step::Browse) {
            match key {
                F(5) => self.refresh(db),
                Enter => {
                    if let Some(peer) = self.peers.get(self.pos).cloned() {
                        self.launch(db, move |db| {
                            peers::prepare(db, &peer).map(Response::Prepared)
                        });
                    }
                }
                _ => move_position(&mut self.pos, key, self.peers.len()),
            }
            return false;
        }
        let Some(s) = self.selection.as_mut() else {
            return false;
        };
        match self.step {
            Step::Verify if key == Char('m') => self.step = Step::Choose,
            Step::Choose => match key {
                Char('a') => {
                    s.all = !s.all;
                    s.empty = false;
                }
                Char('t') if !s.all => {
                    s.by_tag = !s.by_tag;
                    s.pos = 0;
                    s.empty = false;
                }
                Char(' ') => s.toggle(),
                Enter if s.all || !s.selected.is_empty() => {
                    self.step = Step::Review;
                    s.review = 0;
                }
                Enter => s.empty = true,
                _ => {
                    let len = s.len();
                    move_position(&mut s.pos, key, len);
                }
            },
            Step::Review => match key {
                Backspace => self.step = Step::Choose,
                Char('y') => {
                    let offer = s.offer.clone();
                    let scope = s.scope();
                    self.step = Step::Saving;
                    self.launch(db, move |db| {
                        peers::confirm(db, &offer, scope).map(Response::Saved)
                    });
                }
                _ => move_position(&mut s.review, key, s.selected.len()),
            },
            _ => (),
        }
        false
    }
}

fn display(s: &str) -> String {
    clean(s).replace(
        [
            '\n', '\u{061c}', '\u{200e}', '\u{200f}', '\u{2028}', '\u{2029}',
        ],
        " ",
    )
}

fn show_text(f: &mut Frame, area: Rect, body: String) {
    f.render_widget(Paragraph::new(body).wrap(Wrap { trim: false }), area);
}
fn list(f: &mut Frame, area: Rect, rows: Vec<String>, pos: usize) {
    f.render_stateful_widget(
        List::new(rows.into_iter().map(ListItem::new))
            .highlight_symbol("› ")
            .highlight_style(Style::new().fg(Color::Black).bg(Color::Cyan)),
        area,
        &mut ListState::default().with_selected(Some(pos)),
    );
}

impl Pairing {
    pub(super) fn render(&self, f: &mut Frame, lang: &Messages) {
        let t = |key| lang.t(key);
        let title = match self.step {
            Step::Browse => "peer-heading",
            Step::Verify => "peer-verify",
            Step::Choose => "peer-share",
            Step::Review => "peer-review",
            Step::Saving => "peer-saving",
            Step::Saved(_) => "peer-saved",
        };
        let block = Block::bordered()
            .title(format!(" {} ", t(title)).cyan().bold())
            .border_style(Color::DarkGray);
        let area = block.inner(f.area());
        f.render_widget(block, f.area());
        if self.pending.is_some() {
            let busy = if matches!(self.step, Step::Saving) {
                "peer-saving"
            } else {
                "busy"
            };
            show_text(f, area, t(busy));
            return;
        }
        if let Step::Saved(outcome) = &self.step {
            let result = match outcome {
                Outcome::Synced => "synced",
                Outcome::Background => "peer-background",
                Outcome::Pending => "peer-pending",
            };
            show_text(
                f,
                area,
                format!("{}\n\n{}\n\n{}", t(result), t("peer-other"), t("close")),
            );
            return;
        }
        if matches!(self.step, Step::Browse) {
            let [head, body, id, help] = Layout::vertical([
                Constraint::Length(if self.note.is_some() { 5 } else { 2 }),
                Constraint::Min(1),
                Constraint::Length(1),
                Constraint::Length(1),
            ])
            .areas(area);
            let mut prompt = t("peer-request");
            if let Some(note) = self.note {
                prompt.push('\n');
                prompt.push_str(&t(note));
            }
            show_text(f, head, prompt);
            if let Some(peer) = self.peers.get(self.pos) {
                let rows = self
                    .peers
                    .iter()
                    .map(|p| {
                        let mut flags = vec![t(if p.trusted {
                            "peer-trusted"
                        } else {
                            "peer-new"
                        })];
                        if p.incoming {
                            flags.push(t("peer-incoming"))
                        } else if p.outgoing {
                            flags.push(t("peer-outgoing"))
                        }
                        if !p.published {
                            flags.push(t("peer-no-card"))
                        }
                        format!("{:.8}  {}  {}", p.id, flags.join(" · "), display(&p.name))
                    })
                    .collect();
                list(f, body, rows, self.pos);
                f.render_widget(Paragraph::new(peer.id.clone()).cyan(), id);
            } else if self.note.is_none() {
                show_text(f, body, t("peer-none"));
            }
            show_text(f, help, t("peer-list"));
            return;
        }
        let Some(s) = &self.selection else {
            return;
        };
        let offer = &s.offer;
        let verify = matches!(self.step, Step::Verify);
        let choose = matches!(self.step, Step::Choose);
        let [identity, body, footer] = Layout::vertical([
            Constraint::Length(if verify {
                4
            } else if choose {
                2
            } else {
                3
            }),
            Constraint::Min(1),
            Constraint::Length(if choose { 2 } else { 1 }),
        ])
        .areas(area);
        let mut lines = vec![
            Line::from(
                format!("{}   {}", display(&offer.peer.name), display(&offer.tenant)).cyan(),
            ),
            Line::from(format!("→ {}", offer.peer.id)),
        ];
        if verify {
            lines.push(Line::from(format!("← {}", offer.local)));
        }
        if !choose {
            lines.push(Line::from(offer.code.clone().yellow().bold()));
        }
        f.render_widget(Paragraph::new(lines), identity);
        if verify {
            show_text(f, body, t("peer-both"));
            show_text(f, footer, t("peer-match"));
            return;
        }
        let [label, entries] = Layout::vertical([
            Constraint::Length(if choose { 1 } else { 2 }),
            Constraint::Min(1),
        ])
        .areas(body);
        let heading = if !choose {
            t("peer-replace")
        } else if s.empty {
            t("peer-required")
        } else if s.by_tag && !s.all {
            t("peer-tags")
        } else {
            t("peer-names")
        };
        show_text(f, label, heading);
        if s.all {
            show_text(f, entries, t("peer-all"));
        } else if offer.mailboxes.is_empty() {
            show_text(f, entries, t("peer-empty"));
        } else if choose && s.by_tag {
            if s.tags.is_empty() {
                show_text(f, entries, t("peer-no-tags"));
            } else {
                let rows = s
                    .tags
                    .iter()
                    .map(|tag| {
                        let mut total = 0;
                        let mut count = 0;
                        for m in &offer.mailboxes {
                            if m.tags.contains(tag) {
                                total += 1;
                                if s.selected.contains(&m.id) {
                                    count += 1;
                                }
                            }
                        }
                        format!("[{count}/{total}] {}", display(tag))
                    })
                    .collect();
                list(f, entries, rows, s.pos);
            }
        } else {
            let rows = offer
                .mailboxes
                .iter()
                .filter_map(|m| {
                    let selected = s.selected.contains(&m.id);
                    (choose || selected).then(|| {
                        format!(
                            "[{}] {:.8}  {}",
                            if selected { "x" } else { " " },
                            m.id,
                            display(&m.title)
                        )
                    })
                })
                .collect();
            list(f, entries, rows, if choose { s.pos } else { s.review });
        }
        if choose {
            show_text(
                f,
                footer,
                format!(
                    "{}\n{}   {}",
                    t("peer-choose"),
                    t("peer-next"),
                    s.selected.len()
                ),
            );
        } else {
            show_text(f, footer, t("peer-save"));
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::device::peers::Mailbox;
    use KeyCode::*;
    use ratatui::backend::TestBackend;

    const CODE: &str = "C026 0BD9 BAAA CAAA A001 0123 0ADE F001";
    fn offer() -> Offer {
        Offer {
            peer: Peer {
                id: "b".repeat(32),
                name: "Studio".into(),
                published: true,
                incoming: true,
                outgoing: false,
                trusted: false,
            },
            local: "a".repeat(32),
            tenant: "labs".into(),
            code: CODE.into(),
            scope: Scope::Selected(vec![]),
            mailboxes: ["build", "review", "design"]
                .iter()
                .enumerate()
                .map(|(i, title)| Mailbox {
                    id: format!("{i:08}"),
                    title: title.to_string(),
                    tags: if i == 2 { vec![] } else { vec!["team".into()] },
                })
                .collect(),
        }
    }
    fn respond(page: &mut Pairing, result: Response) {
        let (tx, rx) = mpsc::sync_channel(1);
        page.pending = Some(rx);
        tx.send(Ok(result)).unwrap();
        page.poll();
    }

    fn press(page: &mut Pairing, lang: &mut Messages, k: KeyCode) -> bool {
        page.key(KeyEvent::new(k, KeyModifiers::NONE), Path::new(""), lang)
    }
    fn screen(page: &Pairing, lang: &Messages) -> String {
        let mut ui = Terminal::new(TestBackend::new(54, 14)).unwrap();
        ui.draw(|f| page.render(f, lang)).unwrap();
        ui.backend()
            .buffer()
            .content()
            .chunks(54)
            .map(|row| row.iter().map(|cell| cell.symbol()).collect::<String>())
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn both_languages_show_whole_code_and_ids_on_small_screens() {
        let mut page = Pairing::empty();
        let mut labels = Messages::load(Some("en")).unwrap();
        for _ in 0..2 {
            let o = offer();
            respond(&mut page, Response::Found(vec![o.peer.clone()]));
            let browse = screen(&page, &labels);
            assert!(
                browse.contains("Studio") && browse.contains(&o.peer.id) && browse.contains("F5"),
                "{browse}"
            );
            respond(&mut page, Response::Prepared(Some(o.clone())));
            let verify = screen(&page, &labels);
            assert!(
                verify.contains(CODE)
                    && verify.contains(&o.peer.id)
                    && verify.contains(&o.local)
                    && verify.contains("Esc"),
                "{verify}"
            );
            press(&mut page, &mut labels, Char('m'));
            press(&mut page, &mut labels, Char(' '));
            press(&mut page, &mut labels, Enter);
            let review = screen(&page, &labels);
            assert!(
                review.contains(&o.peer.id)
                    && review.contains(CODE)
                    && review.contains("build")
                    && review.contains("Backspace"),
                "{review}"
            );
            press(&mut page, &mut labels, Char('l'));
        }
    }

    #[test]
    fn duplicate_device_names_keep_selection_by_identity() {
        let mut page = Pairing::empty();
        let mut labels = Messages::load(Some("en")).unwrap();
        let a = offer().peer;
        let b = Peer {
            id: "d".repeat(32),
            ..a.clone()
        };
        respond(&mut page, Response::Found(vec![a.clone(), b.clone()]));
        press(&mut page, &mut labels, Down);
        respond(&mut page, Response::Found(vec![b.clone(), a]));
        assert_eq!(page.peers[page.pos], b);
        respond(&mut page, Response::Prepared(None));
        assert_eq!(page.note, Some("peer-wait"));
        assert!(screen(&page, &labels).contains("F5"));
    }

    #[test]
    fn verify_then_select_snapshot_and_review_before_save() {
        let mut page = Pairing::empty();
        let mut lang = Messages::load(Some("en")).unwrap();
        respond(&mut page, Response::Prepared(Some(offer())));
        for key in [Enter, Char('a'), Char('y')] {
            press(&mut page, &mut lang, key);
        }
        assert!(matches!(page.step, Step::Verify));
        press(&mut page, &mut lang, Char('M'));
        press(&mut page, &mut lang, Enter);
        assert!(matches!(page.step, Step::Choose));
        assert!(page.selection.as_ref().unwrap().empty);
        press(&mut page, &mut lang, Char('t'));
        press(&mut page, &mut lang, Char(' '));
        let expected = Scope::Selected(vec!["00000000".into(), "00000001".into()]);
        assert_eq!(page.selection.as_ref().unwrap().scope(), expected);
        press(&mut page, &mut lang, Char('a'));
        assert_eq!(page.selection.as_ref().unwrap().scope(), Scope::All);
        press(&mut page, &mut lang, Enter);
        assert!(screen(&page, &lang).contains("future"));
        press(&mut page, &mut lang, Backspace);
        press(&mut page, &mut lang, Char('a'));
        assert_eq!(page.selection.as_ref().unwrap().scope(), expected);
        press(&mut page, &mut lang, Enter);
        let repeat = KeyEvent::new_with_kind(Char('y'), KeyModifiers::NONE, KeyEventKind::Repeat);
        assert!(!page.key(repeat, Path::new(""), &mut lang));
        assert!(matches!(page.step, Step::Review) && page.pending.is_none());
        assert!(press(&mut page, &mut lang, Esc));
    }

    #[test]
    fn preserve_existing_scope_and_distinguish_sync_outcomes() {
        let mut page = Pairing::empty();
        let mut labels = Messages::load(Some("en")).unwrap();
        for scope in [Scope::All, Scope::Selected(vec!["00000001".into()])] {
            let mut o = offer();
            o.peer.trusted = true;
            o.scope = scope.clone();
            respond(&mut page, Response::Prepared(Some(o)));
            assert_eq!(page.selection.as_ref().unwrap().scope(), scope);
        }
        page.step = Step::Saving;
        assert!(!press(&mut page, &mut labels, Esc));
        for (outcome, hint) in [
            (Outcome::Synced, "Sync complete"),
            (Outcome::Background, "running"),
            (Outcome::Pending, "pending"),
        ] {
            respond(&mut page, Response::Saved(outcome));
            assert!(screen(&page, &labels).contains(hint));
        }
    }
}
