mod browser;
pub(crate) mod profile;
pub(crate) mod sync;
use anyhow::{Context, Result, ensure};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
pub(crate) use browser::{DEFAULT_URL, PairUi};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
#[cfg(windows)]
use std::ptr::{null, null_mut};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};
pub(crate) use sync::peers;
#[cfg(windows)]
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};

const DOMAIN: &[u8] = b"AgentMail/v1/HPKE-X25519-SHA256-AES256GCM-Ed25519\0";

#[derive(clap::Subcommand)]
pub enum Action {
    /// Generate or display this user's locally protected device identity
    Init,
    /// Publish only this device's public card for its enrolled tenant
    Publish,
    /// List other enrolled devices on this tenant without publishing or granting access
    Discover,
    /// Fetch and pin a device card using a separately verified fingerprint
    Link {
        device: String,
        #[arg(long)]
        fingerprint: String,
        #[arg(long, required_unless_present = "all", conflicts_with = "all")]
        mailbox: Vec<String>,
        #[arg(long)]
        all: bool,
    },
    /// Export a public device card for encrypted directory discovery
    ExportDevice { file: PathBuf },
    /// Pin a device and share selected mailboxes or all current and future mailboxes
    PairDevice {
        file: PathBuf,
        #[arg(long)]
        fingerprint: String,
        #[arg(long, required_unless_present = "all", conflicts_with = "all")]
        mailbox: Vec<String>,
        #[arg(long)]
        all: bool,
    },
    /// Disable a device and its automatic routes
    RevokeDevice { device: String },
    /// Check this device's enrollment without syncing mail
    Status,
    /// Set this device's display name on the relay (empty string clears it)
    Rename { name: String },
    /// Assign a private local label to a trusted peer device
    Name { device: String, label: String },
    /// Show paired devices and their sharing policies
    List,
    /// Export a public mailbox card and display its fingerprint
    Export { mailbox: String, file: PathBuf },
    /// Authorize a remote card with a separately verified fingerprint
    Trust {
        mailbox: String,
        file: PathBuf,
        #[arg(long)]
        fingerprint: String,
        #[arg(long)]
        alias: String,
    },
    /// Revoke a local mailbox's grant to a remote mailbox UUID
    Revoke { mailbox: String, remote: String },
    #[command(hide = true)]
    Sync {
        #[arg(long)]
        watch: bool,
        #[arg(long, conflicts_with = "watch")]
        retry_rejected: bool,
    },
    /// Confirm in a browser, or pass --tenant to redeem a one-time code.
    Pair {
        /// HTTPS relay origin. Without this option, choose a site interactively.
        #[arg(long)]
        url: Option<String>,
        /// Enter the exact tenant ID, including its original capitalization.
        #[arg(long, requires = "url")]
        tenant: Option<String>,
        /// Display the confirmation URL without launching a browser.
        #[arg(long, conflicts_with = "tenant")]
        no_browser: bool,
    },
}

#[cfg(windows)]
fn protect(data: &[u8], salt: &[u8], encrypt: bool) -> Result<Vec<u8>> {
    fn blob(b: &[u8]) -> CRYPT_INTEGER_BLOB {
        CRYPT_INTEGER_BLOB {
            cbData: b.len() as u32,
            pbData: b.as_ptr().cast_mut(),
        }
    }
    let mut out = CRYPT_INTEGER_BLOB::default();
    // Inputs stay alive for the call. Windows owns the returned buffer until LocalFree.
    unsafe {
        let ok = if encrypt {
            CryptProtectData(
                &blob(data),
                null(),
                &blob(salt),
                null(),
                null(),
                1,
                &mut out,
            )
        } else {
            CryptUnprotectData(
                &blob(data),
                null_mut(),
                &blob(salt),
                null(),
                null(),
                1,
                &mut out,
            )
        };
        if ok == 0 {
            return Err(std::io::Error::last_os_error().into());
        }
        let result = std::slice::from_raw_parts(out.pbData, out.cbData as usize).to_vec();
        LocalFree(out.pbData.cast());
        Ok(result)
    }
}

#[cfg(unix)]
fn protect(data: &[u8], salt: &[u8], encrypt: bool) -> Result<Vec<u8>> {
    use aes_gcm::{
        Aes256Gcm, KeyInit, Nonce,
        aead::{Aead, Payload},
    };
    use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
    let root = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|p| PathBuf::from(p).join(".config")))
        .context("Set HOME or XDG_CONFIG_HOME")?
        .join("agent-mail");
    ensure!(root.is_absolute(), "Use an absolute config path");
    if encrypt {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&root)?;
    }
    let path = root.join("storage.key");
    let private = |p: &Path| -> Result<fs::Metadata> {
        let meta = p.symlink_metadata()?;
        // SAFETY: geteuid has no arguments and no preconditions.
        ensure!(
            !meta.is_symlink()
                && meta.uid() == unsafe { libc::geteuid() }
                && meta.permissions().mode() & 0o077 == 0,
            "Expected private owner-only path: {}",
            p.display()
        );
        Ok(meta)
    };
    ensure!(private(&root)?.is_dir(), "Expected private directory");
    if encrypt && !path.try_exists()? {
        save(&path, &random::<32>()?)?;
    }
    ensure!(private(&path)?.is_file(), "Missing local storage key");
    let cipher = Aes256Gcm::new_from_slice(&fs::read(path)?)
        .map_err(|_| anyhow::anyhow!("Invalid local storage key"))?;
    if encrypt {
        let nonce = random::<12>()?;
        let sealed = cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: data,
                    aad: salt,
                },
            )
            .map_err(|_| anyhow::anyhow!("Storage encryption failed"))?;
        Ok([nonce.as_slice(), &sealed].concat())
    } else {
        ensure!(data.len() >= 28, "Invalid protected file");
        cipher
            .decrypt(
                Nonce::from_slice(&data[..12]),
                Payload {
                    msg: &data[12..],
                    aad: salt,
                },
            )
            .map_err(|_| anyhow::anyhow!("Incorrect local storage key or path"))
    }
}

fn save(path: &Path, data: &[u8]) -> Result<()> {
    let mut tmp = tempfile::NamedTempFile::new_in(path.parent().unwrap())?;
    tmp.write_all(data)?;
    tmp.as_file().sync_all()?;
    tmp.persist_noclobber(path)?;
    Ok(())
}
fn side(db: &Path, ext: &str) -> PathBuf {
    let mut name = db.as_os_str().to_owned();
    name.push(ext);
    name.into()
}
fn normal(path: &Path) -> Result<String> {
    let full = path.canonicalize()?;
    let s = full.to_str().context("Invalid path")?;
    ensure!(!s.starts_with(r"\\?\UNC\"), "Use local storage");
    Ok(s.trim_start_matches(r"\\?\").to_owned())
}
fn random<const N: usize>() -> Result<[u8; N]> {
    let mut key = [0; N];
    getrandom::fill(&mut key).map_err(|_| anyhow::anyhow!("OS randomness unavailable"))?;
    Ok(key)
}

pub fn configured(db: &Path) -> bool {
    side(db, ".sync.device").is_file()
}
pub fn pause(db: &Path, pause: bool) -> Result<()> {
    let live = side(db, ".sync.device");
    let paused = side(db, ".paused.device");
    let (src, dst) = if pause {
        (live, paused)
    } else {
        (paused, live)
    };
    ensure!(
        src.is_file() && !dst.try_exists()?,
        "Check enabled and paused sync configuration"
    );
    fs::hard_link(&src, &dst)?;
    fs::remove_file(src)?;
    Ok(())
}
pub fn run(db: &Path, action: Action) -> Result<()> {
    run_with_ui(db, action, None)
}

fn config_payload(path: &Path, blob: &[u8]) -> Result<Value> {
    let salt = format!("Agent Mail sync v1\0{}", normal(path)?.to_lowercase());
    Ok(serde_json::from_slice(&protect(
        blob,
        salt.as_bytes(),
        false,
    )?)?)
}

fn valid_tenant_id(s: &str) -> bool {
    // Restrict the alphabet locally; the Worker owns Unicode normalization and
    // authoritative Script=Han validation for each version of Unicode.
    (3..=32).contains(&s.chars().count())
        && s.chars().enumerate().all(|(i, c)| {
            c.is_ascii_alphanumeric()
                || (i > 0 && matches!(c, '.' | '_' | '-'))
                || matches!(c as u32, 0x2e80..=0x2fdf | 0x3005 | 0x3007 | 0x3021..=0x3029
                | 0x3038..=0x303b | 0x3400..=0x4dbf | 0x4e00..=0x9fff | 0xf900..=0xfaff
                | 0x20000..=0x2fa1f | 0x30000..=0x3347f)
        })
}

#[test]
fn tenant_id_counts_characters_and_requires_an_alphanumeric_start() {
    for id in [
        "A.b",
        "研发组",
        "9号_客户-X",
        "𠀀号用户",
        "FHYQ-Dong",
        &"汉".repeat(32),
    ] {
        assert!(valid_tenant_id(id));
    }
    for id in [
        "",
        "中文",
        "_name",
        ".name",
        "-name",
        "a/b",
        "tab\tid",
        " ID ",
        "abc😀",
        &"汉".repeat(33),
        "web-1234567890abcdef1234567890abcdef",
    ] {
        assert!(!valid_tenant_id(id));
    }
}

fn identity(raw: &[u8]) -> Result<String> {
    ensure!(raw.len() == 64, "Invalid key");
    let x = x25519_dalek::x25519(raw[..32].try_into()?, x25519_dalek::X25519_BASEPOINT_BYTES);
    let ed = ed25519_dalek::SigningKey::from_bytes(raw[32..].try_into()?).verifying_key();
    let device = format!(
        "{:x}",
        Sha256::new()
            .chain_update(DOMAIN)
            .chain_update(x)
            .chain_update(ed.as_bytes())
            .finalize()
    )[..32]
        .to_owned();
    Ok(device)
}

pub(crate) fn run_with_ui(db: &Path, action: Action, ui: Option<PairUi<'_>>) -> Result<()> {
    match action {
        Action::Status => return profile::print(db, None),
        Action::Discover => {
            let devices: Vec<_> = peers::discover(db)?
                .into_iter()
                .map(|p| {
                    json!({
                        "device":p.id,"name":p.name,"published":p.published,"trusted":p.trusted,
                        "incoming":p.incoming,"outgoing":p.outgoing
                    })
                })
                .collect();
            println!("{}", json!({"devices":devices}));
            return Ok(());
        }
        Action::Rename { name } => return profile::print(db, Some(&name)),
        _ => (),
    }
    let key = side(db, ".device");
    let config = side(db, ".sync.device");
    if !key.try_exists()? {
        ensure!(
            !config.try_exists()?
                && !side(db, ".paused.device").try_exists()?
                && !rusqlite::Connection::open(db)?.table_exists(None, "sync_owner")?,
            "Restore the original device key"
        );
        save(&key, &protect(&random::<64>()?, DOMAIN, true)?)?;
    }
    let raw = protect(&fs::read(&key)?, DOMAIN, false)?;
    let device = identity(&raw)?;
    if ui.is_none() {
        println!("Device {device}");
    }
    if let Action::Pair {
        url,
        tenant,
        no_browser,
    } = action
    {
        ensure!(
            !config.try_exists()? && !side(db, ".paused.device").try_exists()?,
            "Already configured"
        );
        let url = browser::origin(url)?;
        let agent = agent();
        let (tenant, browser_code) = if let Some(tenant) = tenant {
            (tenant, None)
        } else {
            let (tenant, code) = browser::request(&agent, &url, &device, no_browser, ui.as_ref())?;
            (tenant, Some(code))
        };
        ensure!(valid_tenant_id(&tenant), "Invalid tenant ID");
        let conn = rusqlite::Connection::open(db)?;
        if conn.table_exists(None, "sync_owner")? {
            let matched: bool = conn.query_row(
                "SELECT EXISTS(SELECT 1 FROM sync_owner WHERE tenant=? AND device=?)",
                rusqlite::params![tenant, device],
                |r| r.get(0),
            )?;
            ensure!(matched, "Database belongs to another device or tenant");
        }
        let token = format!("amw_{}", URL_SAFE_NO_PAD.encode(random::<32>()?));
        let digest = format!("{:x}", Sha256::digest(token.as_bytes()));
        let payload = json!({"key":normal(&key)?,"tenant":tenant,"url":url,"token":token});
        let salt = format!("Agent Mail sync v1\0{}", normal(db)?.to_lowercase());
        let encoded = protect(&serde_json::to_vec(&payload)?, salt.as_bytes(), true)?;
        let code = if let Some(code) = browser_code {
            code
        } else if std::io::IsTerminal::is_terminal(&std::io::stdin()) {
            rpassword::prompt_password("One-time code: ")?
        } else {
            let mut s = String::new();
            std::io::stdin().read_line(&mut s)?;
            s.trim().to_owned()
        };
        ensure!(
            code.len() == 43
                && code
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_'),
            "Invalid code"
        );
        let result = agent
            .post(format!("{url}/manage/redeem"))
            .header("Authorization", format!("Bearer {code}"))
            .send_json(json!({"device":device,"tenant":tenant,"digest":digest}))?;
        ensure!(result.status() == 201, "Enrollment rejected");
        let me: Value = agent
            .get(format!("{url}/v1/me"))
            .header("Authorization", format!("Bearer {token}"))
            .call()?
            .body_mut()
            .read_json()?;
        ensure!(
            me["tenant"] == tenant && me["device"] == device,
            "Identity mismatch"
        );
        save(&config, &encoded)?;
        if ui.is_none() {
            println!(
                "Enrolled in {tenant}. Verify peer device fingerprints before sharing mailboxes."
            );
        }
    } else if !matches!(action, Action::Init) {
        return sync::run(db, &raw, &device, action);
    }
    Ok(())
}

fn agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .user_agent(crate::USER_AGENT)
        .max_redirects(0)
        .timeout_global(Some(std::time::Duration::from_secs(15)))
        .tls_config(
            ureq::tls::TlsConfig::builder()
                .provider(ureq::tls::TlsProvider::NativeTls)
                .root_certs(ureq::tls::RootCerts::PlatformVerifier)
                .build(),
        )
        .build()
        .into()
}
