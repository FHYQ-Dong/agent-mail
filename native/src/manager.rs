//! Optional per-database sync owner. Never starts a harness or claims mail.
use anyhow::{Context, Result, bail, ensure};
use std::{
    fs::{File, OpenOptions},
    path::Path,
    thread,
    time::{Duration, Instant},
};

#[derive(clap::Subcommand)]
pub enum Action {
    /// Start the manager in the background (no login task)
    Start,
    /// Run until stopped, e.g. under a user service supervisor
    Run,
    /// Save a consistent local SQLite snapshot before an upgrade
    Snapshot { file: std::path::PathBuf },
    #[cfg(windows)]
    #[command(hide = true)]
    PrepareLogin {
        startup: std::path::PathBuf,
        backup: std::path::PathBuf,
        previous: std::path::PathBuf,
        target: std::path::PathBuf,
    },
    /// Report manager state and mailbox counts
    Status,
    /// Stop only this manager, leaving host-owned sync intact
    Stop,
}

fn file(db: &Path, name: &str) -> Result<File> {
    Ok(OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(db.with_extension(name))?)
}

// Readers probe with shared locks so simultaneous status checks don't see each other.
fn held(file: &File) -> Result<bool> {
    match file.try_lock_shared() {
        Ok(()) => {
            file.unlock()?;
            Ok(false)
        }
        Err(std::fs::TryLockError::WouldBlock) => Ok(true),
        Err(e) => Err(e.into()),
    }
}

pub fn running(db: &Path) -> Result<bool> {
    held(&file(db, "manager.lock")?)
}

pub fn snapshot(db: &Path, target: &Path) -> Result<()> {
    let conn =
        rusqlite::Connection::open_with_flags(db, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    conn.busy_timeout(Duration::from_secs(10))?;
    ensure!(
        target.is_absolute() && !target.try_exists()?,
        "Use a new absolute snapshot path"
    );
    conn.execute(
        "VACUUM INTO ?1",
        [target.to_str().context("Invalid snapshot path")?],
    )?;
    let copy =
        rusqlite::Connection::open_with_flags(target, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    ensure!(
        copy.query_row("PRAGMA quick_check", [], |r| r.get::<_, String>(0))? == "ok",
        "Invalid snapshot"
    );
    Ok(())
}

pub fn manage(db: &Path, conn: &rusqlite::Connection, cmd: Action) -> Result<()> {
    let owner = file(db, "manager.lock")?;
    let stop = file(db, "manager.stop")?;
    let end = Instant::now() + Duration::from_secs(8);
    match cmd {
        Action::Run => {
            ensure!(!held(&stop)?, "Manager stopping");
            owner
                .try_lock()
                .map_err(|e| anyhow::anyhow!("Cannot own manager: {e}"))?;
            let _sync = crate::daemon::start(db);
            while !held(&stop)? {
                thread::sleep(Duration::from_millis(200));
            }
            return Ok(());
        }
        Action::Start if !held(&owner)? => {
            ensure!(!held(&stop)?, "Manager stopping");
            let mut child = spawn_manager(db.parent().unwrap())?;
            while !held(&owner)? {
                if child.try_wait()?.is_some() && !held(&owner)? {
                    bail!("Manager exited. Run manager run for diagnostics");
                }
                if Instant::now() >= end {
                    let _ = child.kill();
                    #[cfg(unix)]
                    let _ = child.wait();
                    bail!("Manager startup timed out");
                }
                thread::sleep(Duration::from_millis(50));
            }
        }
        Action::Stop => {
            stop.lock()?;
            while held(&owner)? {
                ensure!(Instant::now() < end, "Manager stop timed out");
                thread::sleep(Duration::from_millis(50));
            }
        }
        _ => {}
    }
    let counts = crate::mail::local_summary(conn, "")?["counts"].take();
    println!(
        "{}",
        serde_json::json!({"running":held(&owner)?, "sync_configured":crate::device::configured(db),"network":crate::daemon::network_status(db), "counts":counts})
    );
    Ok(())
}

#[cfg(unix)]
fn spawn_manager(data: &Path) -> Result<std::process::Child> {
    use std::{
        os::unix::process::CommandExt,
        process::{Command, Stdio},
    };
    Ok(Command::new(std::env::current_exe()?)
        .process_group(0)
        .arg("--data-dir")
        .arg(data)
        .args(["manager", "run"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?)
}

#[cfg(windows)]
struct ManagerChild(std::os::windows::io::OwnedHandle);

#[cfg(windows)]
impl ManagerChild {
    fn try_wait(&mut self) -> Result<Option<()>> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::{
            Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT},
            System::Threading::WaitForSingleObject,
        };
        // SAFETY: the process handle is owned for the entire wait.
        match unsafe { WaitForSingleObject(self.0.as_raw_handle(), 0) } {
            WAIT_OBJECT_0 => Ok(Some(())),
            WAIT_TIMEOUT => Ok(None),
            _ => Err(std::io::Error::last_os_error().into()),
        }
    }
    fn kill(&mut self) -> i32 {
        use std::os::windows::io::AsRawHandle;
        // SAFETY: only the child we just created is targeted.
        unsafe {
            windows_sys::Win32::System::Threading::TerminateProcess(self.0.as_raw_handle(), 1)
        }
    }
}

#[cfg(windows)]
fn spawn_manager(data: &Path) -> Result<ManagerChild> {
    use std::os::windows::{
        ffi::OsStrExt,
        io::{FromRawHandle, OwnedHandle},
    };
    use std::ptr::null;
    use windows_sys::Win32::System::Threading::*;
    let exe: Vec<u16> = std::env::current_exe()?
        .as_os_str()
        .encode_wide()
        .chain([0])
        .collect();
    let mut cmd: Vec<u16> = "agent-mail --data-dir \"".encode_utf16().collect();
    let path: Vec<u16> = data.as_os_str().encode_wide().collect();
    ensure!(
        !path.contains(&0) && !path.contains(&34),
        "invalid data path"
    );
    cmd.extend(&path);
    // Double trailing backslashes before the closing quote.
    cmd.extend(path.iter().rev().take_while(|&&c| c == 92));
    cmd.extend("\" manager run".encode_utf16().chain([0]));
    let startup = STARTUPINFOW {
        cb: std::mem::size_of::<STARTUPINFOW>() as u32,
        ..Default::default()
    };
    let mut info = PROCESS_INFORMATION::default();
    // SAFETY: both strings are terminated and live through the call. Disable all
    // handle inheritance, including extra pipes passed down by PowerShell.
    if unsafe {
        CreateProcessW(
            exe.as_ptr(),
            cmd.as_mut_ptr(),
            null(),
            null(),
            0,
            CREATE_NO_WINDOW,
            null(),
            null(),
            &startup,
            &mut info,
        )
    } == 0
    {
        return Err(std::io::Error::last_os_error().into());
    }
    // SAFETY: a successful CreateProcessW transfers both handles to us.
    unsafe {
        drop(OwnedHandle::from_raw_handle(info.hThread));
        Ok(ManagerChild(OwnedHandle::from_raw_handle(info.hProcess)))
    }
}
