//! Per-user login registration. Independent of the current manager process.
use anyhow::{Context, Result, ensure};
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
};

#[cfg(windows)]
fn folder() -> Result<PathBuf> {
    use std::{ffi::OsString, os::windows::ffi::OsStringExt, ptr::null_mut};
    use windows_sys::Win32::UI::Shell::{CSIDL_STARTUP, SHGetFolderPathW};
    let mut buf = [0u16; 260];
    // SAFETY: the user token and window are optional, and buf holds MAX_PATH units.
    let hr = unsafe {
        SHGetFolderPathW(
            null_mut(),
            CSIDL_STARTUP as i32,
            null_mut(),
            0,
            buf.as_mut_ptr(),
        )
    };
    ensure!(hr == 0, "Cannot locate user Startup folder ({hr:#x})");
    let n = buf
        .iter()
        .position(|v| *v == 0)
        .context("Invalid Startup path")?;
    Ok(OsString::from_wide(&buf[..n]).into())
}

#[cfg(not(windows))]
fn folder() -> Result<PathBuf> {
    use std::env::var_os;
    #[cfg(target_os = "macos")]
    return Ok(PathBuf::from(var_os("HOME").context("Missing HOME")?).join("Library/LaunchAgents"));
    #[cfg(not(target_os = "macos"))]
    Ok(var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .or_else(|| var_os("HOME").map(|p| PathBuf::from(p).join(".config")))
        .context("Missing HOME")?
        .join("autostart"))
}

pub fn configured(db: &Path) -> Result<bool> {
    Entry::current(db)?.present()
}

pub struct Entry {
    pub file: PathBuf,
    exe: PathBuf,
    data: PathBuf,
}

impl Entry {
    pub fn current(db: &Path) -> Result<Self> {
        Self::new(
            folder()?,
            crate::executable()?,
            db.parent().context("Missing data directory")?.to_owned(),
        )
    }
    fn new(root: PathBuf, exe: PathBuf, data: PathBuf) -> Result<Self> {
        ensure!(
            root.is_absolute() && exe.is_absolute() && data.is_absolute(),
            "Expected absolute login paths"
        );
        for path in [&exe, &data] {
            ensure!(
                !path
                    .to_str()
                    .context("Expected Unicode path")?
                    .chars()
                    .any(char::is_control),
                "Unsupported login path"
            );
        }
        let canonical = data.canonicalize()?;
        let hash = format!(
            "{:x}",
            Sha256::digest(canonical.as_os_str().as_encoded_bytes())
        );
        let id = &hash[..16];
        #[cfg(windows)]
        let name = format!("Agent Mail Manager {id}.lnk");
        #[cfg(target_os = "macos")]
        let name = format!("local.agent-mail.manager.{id}.plist");
        #[cfg(not(any(windows, target_os = "macos")))]
        let name = format!("agent-mail-manager-{id}.desktop");
        Ok(Self {
            file: root.join(name),
            exe,
            data,
        })
    }

    pub fn present(&self) -> Result<bool> {
        match self.file.symlink_metadata() {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
            Err(e) => Err(e.into()),
            Ok(m) => {
                ensure!(
                    m.is_file() && m.len() <= 65536,
                    "Unexpected login entry: {}",
                    self.file.display()
                );
                Ok(true)
            }
        }
    }

    pub fn apply(&self, enable: bool) -> Result<()> {
        let root = self.file.parent().unwrap();
        if self.present()? {
            #[cfg(windows)]
            self.shortcut(&self.file, false)?;
            #[cfg(not(windows))]
            ensure!(
                fs::read(&self.file)? == self.content().as_bytes(),
                "Login entry changed: {}",
                self.file.display()
            );
            if !enable {
                fs::remove_file(&self.file)?;
            }
        } else if enable {
            fs::create_dir_all(root)?;
            let temp = tempfile::Builder::new()
                .prefix(".agent-mail-")
                .tempdir_in(root)?;
            let stage = temp.path().join(self.file.file_name().unwrap());
            #[cfg(windows)]
            self.shortcut(&stage, true)?;
            #[cfg(not(windows))]
            fs::write(&stage, self.content())?;
            // Atomic publication without clobbering another writer's entry.
            tempfile::TempPath::try_from_path(stage)?.persist_noclobber(&self.file)?;
        }
        ensure!(
            self.present()? == enable,
            "Login entry changed concurrently"
        );
        Ok(())
    }

    #[cfg(windows)]
    fn shortcut(&self, file: &Path, create: bool) -> Result<()> {
        use std::{os::windows::process::CommandExt, process::Command};
        let ps = PathBuf::from(std::env::var_os("SystemRoot").context("Missing SystemRoot")?)
            .join("System32/WindowsPowerShell/v1.0/powershell.exe");
        let data = self.data.to_str().unwrap();
        ensure!(!data.contains('"'), "Unsupported data path");
        // A final backslash must be doubled before the closing quote (drive root).
        let suffix = if data.ends_with('\\') { "\\" } else { "" };
        let args = format!("--data-dir \"{data}{suffix}\" manager start");
        let result=Command::new(ps).creation_flags(0x08000000)
            .env("AM_LINK",file).env("AM_PROGRAM",&self.exe).env("AM_ARGS",args)
            .env("AM_CREATE",if create {"1"} else {"0"})
            .args(["-NoLogo","-NoProfile","-NonInteractive","-Command",r#"
$ErrorActionPreference='Stop'
$shell=New-Object -ComObject WScript.Shell
$mark='Agent Mail Manager (login v1)'
if ($env:AM_CREATE -eq '1') {
    $link=$shell.CreateShortcut($env:AM_LINK)
    $link.TargetPath=$env:AM_PROGRAM
    $link.Arguments=$env:AM_ARGS
    $link.Description=$mark
    $link.WindowStyle=7
    $link.Save()
}
$check=$shell.CreateShortcut($env:AM_LINK)
if ($check.Description -cne $mark -or $check.TargetPath -ne $env:AM_PROGRAM -or $check.Arguments -cne $env:AM_ARGS) {exit 2}
"#]).output()?;
        ensure!(
            result.status.success(),
            "Cannot create or verify Agent Mail shortcut: {}",
            file.display()
        );
        Ok(())
    }

    #[cfg(all(not(windows), not(target_os = "macos")))]
    fn content(&self) -> String {
        fn quote(p: &Path) -> String {
            let mut out = String::from("\"");
            for c in p.to_str().unwrap().chars() {
                match c {
                    '%' => out.push_str("%%"),
                    '\\' => out.push_str("\\\\\\\\"),
                    '"' | '$' | '\x60' => {
                        out.push_str("\\\\");
                        out.push(c);
                    }
                    _ => out.push(c),
                }
            }
            out.push('"');
            out
        }
        format!(
            "[Desktop Entry]\nType=Application\nName=Agent Mail Manager\nTerminal=false\nExec={} --data-dir {} manager start\n",
            quote(&self.exe),
            quote(&self.data)
        )
    }

    #[cfg(target_os = "macos")]
    fn content(&self) -> String {
        let escape = |p: &Path| {
            p.to_str()
                .unwrap()
                .replace('&', "&amp;")
                .replace('<', "&lt;")
                .replace('>', "&gt;")
        };
        let label = self.file.file_stem().unwrap().to_str().unwrap();
        format!(
            r#"<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>Label</key><string>{label}</string>
<key>ProgramArguments</key><array><string>{}</string><string>--data-dir</string><string>{}</string><string>manager</string><string>run</string></array>
<key>RunAtLoad</key><true/>
</dict></plist>
"#,
            escape(&self.exe),
            escape(&self.data)
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn roundtrip_is_scoped_and_preserves_unrelated_files() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = tmp.path().join("login");
        let data = tmp.path().join("中文 & local 100% $data");
        fs::create_dir(&data)?;
        let exe = std::env::current_exe()?;
        let entry = Entry::new(root.clone(), exe.clone(), data)?;
        let other = Entry::new(root, exe, tmp.path().to_owned())?;
        assert!(!entry.present()?);
        entry.apply(true)?;
        let bytes = fs::read(&entry.file)?;
        entry.apply(true)?;
        assert_eq!(fs::read(&entry.file)?, bytes);
        assert!(!other.present()?);
        entry.apply(false)?;
        entry.apply(false)?;
        assert!(!entry.present()?);
        fs::write(&entry.file, b"foreign")?;
        assert!(entry.apply(true).is_err());
        assert!(entry.apply(false).is_err());
        assert_eq!(fs::read(&entry.file)?, b"foreign");
        Ok(())
    }
}
