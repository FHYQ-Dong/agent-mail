//! Interactive views use a read-only connection. Writes use explicit, confirmed actions.
mod device;
mod i18n;
mod model;
mod pairing;
mod register;
mod status;
mod view;
use anyhow::{Context, Result, ensure};
use crossterm::{
    event::{
        self, DisableBracketedPaste, EnableBracketedPaste, Event, KeyCode, KeyEvent, KeyEventKind,
        KeyModifiers,
    },
    execute,
    terminal::{self, EnterAlternateScreen, LeaveAlternateScreen},
};
use i18n::Messages;
use model::{Model, clean};
use ratatui::{Terminal, backend::CrosstermBackend};
use std::{
    env,
    io::{self, IsTerminal, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};
const PAGES: [&str; 4] = ["sessions", "history", "devices", "setup"];
#[derive(Clone, Copy, PartialEq, Eq)]
enum Page {
    Sessions,
    History,
    Devices,
    Setup,
}
impl Page {
    fn from(i: usize) -> Self {
        [Self::Sessions, Self::History, Self::Devices, Self::Setup][i % 4]
    }
}
enum Prompt {
    Search,
    DeviceName(crate::device::profile::Enrollment),
    SaveName(crate::device::profile::Enrollment, String),
    Url,
    BrowserUrl,
    Tenant(String),
    Token(String, String),
    Wake(String, String),
    Confirm(&'static str, Operation),
}
enum Operation {
    Preview(bool),
    Apply(bool),
    Init,
    Browser(String),
    Pair(String, String, String),
    Sync,
    Wake(bool, String),
}
impl Operation {
    fn args(&self) -> Vec<&str> {
        match self {
            Self::Preview(false) => vec!["setup", "codex"],
            Self::Preview(true) => vec!["setup", "codex", "--wake"],
            Self::Apply(false) => vec!["setup", "codex", "--apply"],
            Self::Apply(true) => vec!["setup", "codex", "--wake", "--apply"],
            Self::Init => vec!["device", "init"],
            Self::Browser(url) => vec!["device", "pair", "--url", url],
            Self::Pair(url, tenant, _) => vec!["device", "pair", "--url", url, "--tenant", tenant],
            Self::Sync => vec!["sync"],
            Self::Wake(enabled, id) => vec!["wake", if *enabled { "allow" } else { "deny" }, id],
        }
    }
    fn execute(&self, db: &Path) -> Result<String> {
        let mut command = Command::new(env::current_exe()?);
        let folder = db.parent().context("Missing data folder")?;
        let default = crate::executable()?
            .parent()
            .context("Missing binary folder")?
            .join("data");
        if folder != default {
            command.arg("--data-dir").arg(folder);
        }
        command.args(self.args());
        let mut proc = command
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .stdin(if matches!(self, Self::Pair(..)) {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .spawn()?;
        if let Self::Pair(_, _, secret) = self {
            let _ = writeln!(
                proc.stdin.take().context("Missing input")?,
                "{}",
                secret.trim()
            );
        }
        let output = proc.wait_with_output()?;
        ensure!(
            output.status.success(),
            "{}",
            clean(&String::from_utf8_lossy(&output.stderr)).trim()
        );
        Ok(clean(&String::from_utf8_lossy(&output.stdout)))
    }
}
struct Approval {
    prompt: mpsc::Receiver<(String, String, String)>,
    cancel: Arc<AtomicBool>,
}
struct App {
    db: PathBuf,
    model: Model,
    lang: Messages,
    page: Page,
    setup: status::Status,
    devices: device::DevicePage,
    pairing: Option<pairing::Pairing>,
    registration: Option<register::Registration>,
    prompt: Option<Prompt>,
    input: String,
    preview: Option<bool>,
    report: String,
    report_scroll: u16,
    pending: Option<mpsc::Receiver<(Operation, Result<String>)>>,
    approval: Option<Approval>,
}
impl App {
    fn new(db: &Path, lang: Messages) -> Result<Self> {
        Ok(Self {
            db: db.into(),
            model: Model::new(db)?,
            lang,
            page: Page::Sessions,
            setup: status::Status::default(),
            devices: device::DevicePage::default(),
            pairing: None,
            registration: None,
            prompt: None,
            input: String::new(),
            preview: None,
            report: String::new(),
            report_scroll: 0,
            pending: None,
            approval: None,
        })
    }
    fn t(&self, id: &str) -> String {
        self.lang.t(id)
    }
    fn refresh(&mut self) -> Result<()> {
        if self.page == Page::Setup {
            self.setup = status::Status::inspect(&self.db);
        }
        self.model.refresh()
    }
    fn start(&mut self, op: Operation) {
        let (tx, rx) = mpsc::sync_channel(1);
        let path = self.db.clone();
        self.pending = Some(rx);
        self.preview = None;
        self.report_scroll = 0;
        self.report = self.t("busy");
        if let Operation::Browser(url) = &op {
            let url = url.clone();
            let (show, prompt) = mpsc::sync_channel(1);
            let cancel = Arc::new(AtomicBool::new(false));
            self.approval = Some(Approval {
                prompt,
                cancel: cancel.clone(),
            });
            thread::spawn(move || {
                let ui = crate::device::PairUi {
                    cancel: &cancel,
                    show: &|id, check, link| {
                        let _ = show.send((id.to_string(), check.to_string(), link.to_string()));
                    },
                };
                let action = crate::device::Action::Pair {
                    url: Some(url),
                    tenant: None,
                    no_browser: false,
                };
                let result =
                    crate::device::run_with_ui(&path, action, Some(ui)).map(|()| String::new());
                let _ = tx.send((op, result));
            });
            return;
        }
        thread::spawn(move || {
            let result = op.execute(&path);
            let _ = tx.send((op, result));
        });
    }
    fn finish(&mut self) -> Result<()> {
        if let Some(pairing) = &mut self.pairing {
            pairing.poll();
        }
        if self.devices.poll() {
            self.report = self.t("device-saved");
        }
        if let Some(approval) = &self.approval
            && let Ok((device, check, link)) = approval.prompt.try_recv()
        {
            self.report = format!(
                "{}  {check}\n{}  {device}\n{}\n{link}",
                self.t("pair-check"),
                self.t("device-id"),
                self.t("pair-wait")
            );
        }
        if let Some(rx) = self.pending.as_ref() {
            let (op, res) = match rx.try_recv() {
                Ok(done) => done,
                Err(mpsc::TryRecvError::Empty) => return Ok(()),
                Err(e) => {
                    self.pending = None;
                    self.approval = None;
                    return Err(e.into());
                }
            };
            self.pending = None;
            self.approval = None;
            self.report = match res {
                Err(e)
                    if matches!(op, Operation::Sync)
                        && e.to_string()
                            .contains("Another Agent Mail sync process owns this database") =>
                {
                    self.t("sync-running")
                }
                Err(e) => format!("{}\n{e}", self.t("error")),
                Ok(out) => match op {
                    Operation::Preview(wake) => {
                        self.preview = Some(wake);
                        format!("{}\n{out}", self.t("preview"))
                    }
                    Operation::Apply(_) => self.t("applied"),
                    Operation::Init => format!(
                        "{}  {}",
                        self.t("device-id"),
                        out.trim().trim_start_matches("Device ")
                    ),
                    Operation::Pair(..) | Operation::Browser(_) => self.t("enrolled"),
                    Operation::Sync => format!("{}\n{out}", self.t("synced")),
                    Operation::Wake(..) => self.t("updated"),
                },
            };
            self.refresh()?;
            if self.page == Page::Devices {
                self.devices.refresh(&self.db);
            }
        }
        Ok(())
    }
    fn enter(&mut self, prompt: Prompt) {
        self.prompt = Some(prompt);
        self.input.clear();
    }
    fn put(&mut self, txt: &str) {
        if let Some(reg) = &mut self.registration {
            reg.paste(txt);
            return;
        }
        if matches!(
            self.prompt,
            Some(
                Prompt::Search
                    | Prompt::DeviceName(_)
                    | Prompt::Url
                    | Prompt::BrowserUrl
                    | Prompt::Tenant(_)
                    | Prompt::Token(..)
            )
        ) {
            for c in clean(txt).chars().filter(|c| *c != '\n') {
                if self.input.len() >= 2048 {
                    break;
                }
                self.input.push(c)
            }
        }
    }
    fn edit(&mut self, key: KeyCode) -> Result<()> {
        if key == KeyCode::Esc {
            self.prompt = None;
            self.input.clear();
            return Ok(());
        }
        if matches!(self.prompt, Some(Prompt::SaveName(..))) {
            if matches!(key, KeyCode::Char('y' | 'Y'))
                && let Some(Prompt::SaveName(owner, name)) = self.prompt.take()
            {
                self.devices.start(&self.db, owner, Some(name));
            }
            return Ok(());
        }
        if matches!(self.prompt, Some(Prompt::Wake(..))) {
            if let KeyCode::Char(c @ ('a' | 'd' | 'A' | 'D')) = key {
                let c = c.to_ascii_lowercase();
                if let Some(Prompt::Wake(id, _)) = self.prompt.take() {
                    self.enter(Prompt::Confirm(
                        if c == 'a' { "allow" } else { "deny" },
                        Operation::Wake(c == 'a', id),
                    ))
                }
            }
            return Ok(());
        }
        if matches!(self.prompt, Some(Prompt::Confirm(..))) {
            if matches!(key, KeyCode::Char('y' | 'Y')) {
                if let Some(Prompt::Confirm(_, op)) = self.prompt.take() {
                    self.start(op)
                }
            }
            return Ok(());
        }
        match key {
            KeyCode::Char(c) => self.put(&c.to_string()),
            KeyCode::Backspace => {
                self.input.pop();
            }
            KeyCode::Enter
                if !self.input.trim().is_empty()
                    || matches!(
                        self.prompt,
                        Some(Prompt::Search | Prompt::BrowserUrl | Prompt::DeviceName(_))
                    ) =>
            {
                if matches!(self.prompt, Some(Prompt::DeviceName(_)))
                    && !crate::device::profile::valid_name(&self.input)
                {
                    return Ok(());
                }
                let value = std::mem::take(&mut self.input).trim().to_owned();
                match self.prompt.take() {
                    Some(Prompt::DeviceName(owner)) => self.enter(Prompt::SaveName(owner, value)),
                    Some(Prompt::Search) => {
                        self.model.query = value;
                        self.model.refresh()?
                    }
                    Some(Prompt::Url) => self.enter(Prompt::Tenant(value)),
                    Some(Prompt::BrowserUrl) => {
                        self.start(Operation::Browser(if value.is_empty() {
                            crate::device::DEFAULT_URL.to_string()
                        } else {
                            value
                        }))
                    }
                    Some(Prompt::Tenant(url)) => self.enter(Prompt::Token(url, value)),
                    Some(Prompt::Token(url, tenant)) => self.enter(Prompt::Confirm(
                        "enter-device",
                        Operation::Pair(url, tenant, value),
                    )),
                    _ => (),
                }
            }
            _ => (),
        }
        Ok(())
    }
    fn switch(&mut self, page: Page) {
        self.page = page;
        if page == Page::Devices {
            self.devices.refresh(&self.db);
        }
        if page == Page::Setup {
            self.setup = status::Status::inspect(&self.db);
        }
        self.preview = None;
        self.report.clear();
        self.report_scroll = 0;
    }
    fn key(&mut self, key: KeyEvent) -> Result<bool> {
        use KeyCode::*;
        if key.kind != KeyEventKind::Press && key.kind != KeyEventKind::Repeat {
            return Ok(false);
        }
        let interrupt = key.code == Char('c') && key.modifiers.contains(KeyModifiers::CONTROL);
        if let Some(pairing) = &mut self.pairing {
            if pairing.key(key, &self.db, &mut self.lang) {
                self.pairing = None;
                self.switch(Page::Devices);
                self.refresh()?;
            }
            return Ok(false);
        }
        if let Some(approval) = &self.approval {
            if key.code == Esc || interrupt {
                approval.cancel.store(true, Ordering::Relaxed);
            }
            return Ok(false);
        }
        if self.devices.saving {
            return Ok(false);
        }
        if interrupt {
            return Ok(self.pending.is_none());
        }
        if self.pending.is_some() {
            return Ok(false);
        }
        if let Some(reg) = &mut self.registration {
            match reg.key(key, &self.db, &self.lang) {
                register::Outcome::Editing => (),
                register::Outcome::Cancel => self.registration = None,
                register::Outcome::Selected(id) => {
                    self.registration = None;
                    self.model.query.clear();
                    self.model.refresh()?;
                    if let Some(i) = self.model.boxes.iter().position(|m| m.id == id) {
                        self.model.select(i)?;
                    }
                    self.report = self.t("registered");
                    self.report_scroll = 0;
                }
            }
            return Ok(false);
        }
        if self.prompt.is_some() {
            if matches!(self.prompt, Some(Prompt::DeviceName(_)))
                && key.code == Char('u')
                && key.modifiers.contains(KeyModifiers::CONTROL)
            {
                self.input.clear();
                return Ok(false);
            }
            self.edit(key.code)?;
            return Ok(false);
        }
        let code = match key.code {
            Char(c) => Char(c.to_ascii_lowercase()),
            other => other,
        };
        let current = self.page;
        match code {
            Char('q') => return Ok(true),
            Char('l') => self.lang.zh = !self.lang.zh,
            Char('r') if current == Page::Sessions => {
                self.registration = Some(register::Registration::new());
            }
            Char('r') | F(5) => {
                if current == Page::Devices {
                    self.switch(current);
                } else if current == Page::Setup {
                    self.preview = None;
                    self.report.clear();
                    self.report_scroll = 0;
                }
                self.refresh()?;
            }
            Char(c @ '1'..='4') => self.switch(Page::from(c as usize - '1' as usize)),
            BackTab | Left => self.switch(Page::from(current as usize + 3)),
            Tab | Right => self.switch(Page::from(current as usize + 1)),
            Esc if !self.report.is_empty() => self.switch(current),
            PageDown | PageUp if current == Page::Setup && self.report.is_empty() => {}
            PageDown | PageUp => {
                let pos =
                    if !self.report.is_empty() || matches!(current, Page::Devices | Page::Setup) {
                        &mut self.report_scroll
                    } else {
                        &mut self.model.scroll
                    };
                *pos = if code == PageDown {
                    pos.saturating_add(4)
                } else {
                    pos.saturating_sub(4)
                }
            }
            _ => match (current, code) {
                (Page::Sessions, Char('/')) => {
                    self.enter(Prompt::Search);
                    self.input = self.model.query.clone()
                }
                (Page::Sessions, Esc) => {
                    self.model.query.clear();
                    self.model.refresh()?
                }
                (Page::Sessions, Enter) => self.switch(Page::History),
                (Page::History, Esc) => self.switch(Page::Sessions),
                (Page::Sessions, Up | Down | Char('j' | 'k'))
                | (Page::History, Up | Down | Char('j' | 'k')) => {
                    let history = current == Page::History;
                    let (i, len) = if history {
                        (self.model.letter, self.model.letters.len())
                    } else {
                        (self.model.focus, self.model.boxes.len())
                    };
                    let next = if matches!(code, Up | Char('k')) {
                        i.saturating_sub(1)
                    } else {
                        (i + 1).min(len.saturating_sub(1))
                    };
                    if history {
                        self.model.letter = next;
                        self.model.scroll = 0
                    } else {
                        self.model.select(next)?;
                        self.report.clear()
                    }
                }
                (Page::Sessions, Char('w')) => {
                    if let Some(m) = self.model.boxes.get(self.model.focus).filter(|m| m.codex) {
                        self.enter(Prompt::Wake(m.id.clone(), m.title.clone()))
                    } else {
                        self.report = self.t("wake-error")
                    }
                }
                (Page::Devices, Char('d')) if key.kind == KeyEventKind::Press => {
                    self.report_scroll = 0;
                    if let Some(reason) = self.devices.blocked() {
                        self.report = self.t(reason);
                    } else {
                        self.report.clear();
                        self.pairing = Some(pairing::Pairing::start(&self.db));
                    }
                }
                (Page::Devices, Char('i')) => self.start(Operation::Init),
                (Page::Devices, Char('n')) => {
                    self.report_scroll = 0;
                    if let Some((owner, name)) = self.devices.edit() {
                        self.report.clear();
                        self.enter(Prompt::DeviceName(owner));
                        self.input = name;
                    } else {
                        self.report = self.t("device-edit-unavailable");
                    }
                }
                (Page::Devices, Char('b')) => self.enter(Prompt::BrowserUrl),
                (Page::Devices, Char('p')) => self.enter(Prompt::Url),
                (Page::Devices, Char('s')) => self.start(Operation::Sync),
                (Page::Setup, Char(c @ ('m' | 'w'))) => self.start(Operation::Preview(c == 'w')),
                (Page::Setup, Char('a')) => {
                    if let Some(w) = self.preview {
                        self.enter(Prompt::Confirm("apply", Operation::Apply(w)))
                    }
                }
                _ => (),
            },
        }
        Ok(false)
    }
}
struct Restore;
impl Drop for Restore {
    fn drop(&mut self) {
        let _ = execute!(
            io::stdout(),
            DisableBracketedPaste,
            LeaveAlternateScreen,
            crossterm::cursor::Show
        );
        let _ = terminal::disable_raw_mode();
    }
}
pub fn run(db: &Path, lang: Option<&str>) -> Result<()> {
    let labels = Messages::load(lang)?;
    ensure!(
        io::stdout().is_terminal() && io::stdin().is_terminal(),
        "{}",
        labels.t("tty")
    );
    let mut app = App::new(db, labels)?;
    terminal::enable_raw_mode()?;
    let _restore = Restore;
    execute!(io::stdout(), EnterAlternateScreen, EnableBracketedPaste)?;
    let mut term = Terminal::new(CrosstermBackend::new(io::stdout()))?;
    let mut refreshed = Instant::now();
    loop {
        if let Err(e) = app.finish() {
            app.report = format!("{}\n{e}", app.t("error"))
        }
        if app.pending.is_none()
            && app.prompt.is_none()
            && app.registration.is_none()
            && app.pairing.is_none()
            && refreshed.elapsed() >= Duration::from_secs(3)
        {
            if let Err(e) = app.refresh() {
                app.report = format!("{}\n{e}", app.t("error"))
            }
            refreshed = Instant::now();
        }
        term.draw(|f| view::render(f, &app))?;
        if event::poll(Duration::from_millis(200))? {
            match event::read()? {
                Event::Key(k) => match app.key(k) {
                    Ok(true) => break,
                    Err(e) => app.report = format!("{}\n{e}", app.t("error")),
                    _ => (),
                },
                Event::Paste(input) => app.put(input.trim_end()),
                _ => (),
            }
        }
    }
    Ok(())
}
