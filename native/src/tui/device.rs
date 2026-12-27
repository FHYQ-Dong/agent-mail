use super::*;
use crate::device::profile::{self, Check, Enrollment, Local};
use ratatui::prelude::*;

pub(super) struct DevicePage {
    local: Local,
    check: Option<Check>,
    pending: Option<mpsc::Receiver<Check>>,
    pub saving: bool,
}

impl Default for DevicePage {
    fn default() -> Self {
        Self {
            local: Local::New,
            check: None,
            pending: None,
            saving: false,
        }
    }
}

impl DevicePage {
    pub fn blocked(&self) -> Option<&'static str> {
        match &self.local {
            Local::Paired(owner) if owner.paused => Some("pair-resume"),
            Local::Paired(_) => None,
            Local::Invalid => Some("device-invalid"),
            Local::Key(_) | Local::New => Some("enroll-hint"),
        }
    }

    pub fn refresh(&mut self, path: &Path) {
        let local = profile::inspect(path);
        if self.saving || (self.local == local && self.pending.is_some()) {
            return;
        }
        self.local = local;
        self.pending = None;
        self.check = None;
        if let Local::Paired(owner) = &self.local
            && !owner.paused
        {
            self.start(path, owner.clone(), None);
        }
    }

    pub fn edit(&self) -> Option<(Enrollment, String)> {
        match (&self.local, &self.check) {
            (Local::Paired(owner), Some(Check::Verified(Some(name)))) if !owner.paused => {
                Some((owner.clone(), name.clone()))
            }
            _ => None,
        }
    }

    pub fn start(&mut self, path: &Path, owner: Enrollment, name: Option<String>) {
        let (tx, rx) = mpsc::sync_channel(1);
        self.pending = Some(rx);
        self.saving = name.is_some();
        let path = path.to_owned();
        thread::spawn(move || {
            let _ = tx.send(profile::request(&path, &owner, name.as_deref()));
        });
    }

    pub fn poll(&mut self) -> bool {
        let Some(rx) = &self.pending else {
            return false;
        };
        let result = match rx.try_recv() {
            Ok(result) => result,
            Err(mpsc::TryRecvError::Empty) => return false,
            Err(_) => Check::Unreachable,
        };
        let saved = self.saving && matches!(result, Check::Verified(Some(_)));
        self.saving = false;
        self.pending = None;
        self.check = Some(result);
        saved
    }

    pub fn lines(&self, lang: &Messages, links: i64) -> Text<'static> {
        let t = |id| lang.t(id);
        let mut lines = Text::default();
        let row = |key, value: &str| {
            Line::from(vec![
                format!("{}  ", t(key)).gray(),
                value.to_owned().into(),
            ])
        };
        match &self.local {
            Local::New | Local::Key(_) => {
                lines.push_line(t("device-unpaired").yellow());
                if let Local::Key(id) = &self.local {
                    lines.push_line(row("device-id", id))
                } else {
                    lines.push_line(t("init-hint"));
                }
                lines.push_line(t("enroll-hint"));
            }
            Local::Invalid => lines.push_line(t("device-invalid").red()),
            Local::Paired(owner) => {
                let status = if owner.paused {
                    t("device-paused").yellow()
                } else if self.saving {
                    t("device-saving").cyan()
                } else {
                    match self.check {
                        None => t("device-checking").cyan(),
                        Some(Check::Verified(_)) => t("device-verified").green().bold(),
                        Some(Check::Rejected) => t("device-rejected").red(),
                        Some(Check::Unreachable) => t("device-offline").yellow(),
                        Some(Check::Mismatch) => t("device-mismatch").red(),
                        Some(Check::Unsupported) => t("device-legacy").yellow(),
                        Some(Check::InvalidName) => t("device-bad-name").red(),
                    }
                };
                lines.push_line(status);
                lines.push_line(row("device-tenant", &owner.tenant));
                if let Some(Check::Verified(name)) = &self.check {
                    match name {
                        None => lines.push_line(t("device-legacy").yellow()),
                        Some(name) => {
                            let value = if name.is_empty() {
                                t("device-unnamed")
                            } else {
                                name.clone()
                            };
                            lines.push_line(row("device-name", &value));
                        }
                    }
                }
                lines.push_line(row("device-id", &owner.id));
                lines.push_line(row("device-relay", &owner.url));
                lines.push_line(row("peers", &links.to_string()));
                if links == 0 {
                    lines.push_line(t("device-zero").gray());
                }
            }
        }
        lines
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crossterm::event::{KeyCode::*, KeyEvent, KeyModifiers};
    use ratatui::backend::TestBackend;

    #[test]
    fn paired_zero_links_can_preview_rename_and_cancel() {
        let temp = tempfile::tempdir().unwrap();
        let path = temp.path().join("agent-mail.sqlite3");
        let _db = crate::mail::open(&path).unwrap();
        let mut app = App::new(&path, Messages::load(Some("zh-CN")).unwrap()).unwrap();
        app.page = Page::Devices;
        app.devices.local = Local::Paired(Enrollment {
            id: "a".repeat(32),
            tenant: "测试者".into(),
            url: "https://example.org".into(),
            paused: false,
        });
        app.devices.check = Some(Check::Verified(Some("旧名称".into())));
        let screen = |app: &App| {
            let mut term = Terminal::new(TestBackend::new(54, 14)).unwrap();
            term.draw(|f| view::render(f, app)).unwrap();
            term.backend().to_string()
        };
        let view = screen(&app);
        for label in ["验证通过", "旧名称", "测试者", "已授权邮箱连接数", "N 改名"]
        {
            assert!(view.contains(label), "missing {label} in {view}");
        }
        let key = |code| KeyEvent::new(code, KeyModifiers::NONE);
        app.key(key(Char('n'))).unwrap();
        assert_eq!(app.input, "旧名称");
        app.key(KeyEvent::new(Char('u'), KeyModifiers::CONTROL))
            .unwrap();
        assert!(app.input.is_empty());
        app.put("家庭电脑");
        app.key(key(Enter)).unwrap();
        assert!(screen(&app).contains("家庭电脑"));
        app.key(key(Esc)).unwrap();
        assert!(app.devices.pending.is_none());
        assert!(screen(&app).contains("旧名称"));
        app.lang.zh = false;
        app.devices.check = Some(Check::Rejected);
        assert!(screen(&app).contains("Credentials rejected"));
        assert!(app.devices.edit().is_none());
        if let Local::Paired(owner) = &mut app.devices.local {
            owner.paused = true;
        }
        assert!(screen(&app).contains("Sync paused"));
    }
}
