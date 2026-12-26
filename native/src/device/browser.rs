use super::*;
use std::{
    io::IsTerminal,
    process::{Command, Stdio},
    sync::atomic::{AtomicBool, Ordering},
    thread,
    time::{Duration, Instant},
};

pub(crate) const DEFAULT_URL: &str = "https://agent-mail.fhyq.cloud";

pub(crate) struct PairUi<'a> {
    pub show: &'a dyn Fn(&str, &str, &str),
    pub cancel: &'a AtomicBool,
}

pub(super) fn origin(url: Option<String>) -> Result<String> {
    let mut input = String::new();
    let value = match url {
        Some(url) => url,
        None => {
            ensure!(
                std::io::stdin().is_terminal(),
                "Specify --url https://your-relay.example"
            );
            eprint!("Relay URL (Enter to confirm {DEFAULT_URL}): ");
            ensure!(std::io::stdin().read_line(&mut input)? > 0, "Cancelled");
            if input.trim().is_empty() {
                DEFAULT_URL.into()
            } else {
                input
            }
        }
    };
    let endpoint = value.trim().trim_end_matches('/');
    let uri: ureq::http::Uri = endpoint.parse()?;
    let host = uri.host().context("Missing relay host")?;
    let authority = uri.authority().context("Missing relay authority")?.as_str();
    let scheme = uri.scheme_str().context("Missing relay scheme")?;
    ensure!(
        (scheme == "https" || (scheme == "http" && host == "127.0.0.1"))
            && !host.is_empty()
            && authority
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || b".-:[]".contains(&c))
            && endpoint == format!("{scheme}://{authority}")
            && (authority == host || uri.port_u16().is_some()),
        "Use an HTTPS origin without paths or credentials"
    );
    Ok(endpoint.to_owned())
}

fn launch(url: &str) -> std::io::Result<()> {
    #[cfg(windows)]
    let mut cmd = {
        let mut cmd = Command::new("rundll32.exe");
        cmd.arg("url.dll,FileProtocolHandler");
        cmd
    };
    #[cfg(target_os = "macos")]
    let mut cmd = Command::new("open");
    #[cfg(not(any(windows, target_os = "macos")))]
    let mut cmd = Command::new("xdg-open");
    let mut child = cmd
        .arg(url)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    thread::spawn(move || {
        let _ = child.wait();
    });
    Ok(())
}

pub(super) fn request(
    agent: &ureq::Agent,
    url: &str,
    device: &str,
    no_browser: bool,
    ui: Option<&PairUi<'_>>,
) -> Result<(String, String)> {
    // The browser only sees a challenge. The verifier is sent exclusively in
    // the Authorization header to the selected origin, with redirects disabled.
    let verifier = URL_SAFE_NO_PAD.encode(random::<32>()?);
    let challenge = format!("{:x}", Sha256::digest(verifier.as_bytes()));
    let check = format!("{}-{}", &challenge[..4], &challenge[4..8]).to_ascii_uppercase();
    let link = format!("{url}/#pair={device}.{challenge}");
    if let Some(ui) = ui {
        (ui.show)(device, &check, &link);
    } else {
        println!(
            "Open {link}\nVerify {check} and the device ID before approving. Waiting up to 5 minutes…"
        );
        std::io::stdout().flush()?;
    }
    if !no_browser && launch(&link).is_err() && ui.is_none() {
        eprintln!("No browser launcher found. Open the URL manually.");
    }
    let deadline = Instant::now() + Duration::from_secs(300);
    let check_wait = || -> Result<()> {
        ensure!(
            !ui.is_some_and(|u| u.cancel.load(Ordering::Relaxed)),
            "Pairing cancelled"
        );
        ensure!(
            Instant::now() < deadline,
            "Browser confirmation timed out. Start pairing again."
        );
        Ok(())
    };
    loop {
        check_wait()?;
        let mut response = agent
            .post(format!("{url}/manage/poll"))
            .header("Authorization", format!("Bearer {verifier}"))
            .send_json(json!({"device":device}))
            .context(
                "Approval unavailable. Check the server or use --tenant with a one-time code.",
            )?;
        check_wait()?;
        match response.status().as_u16() {
            200 => {
                let grant: Value = response.body_mut().with_config().limit(2048).read_json()?;
                ensure!(grant["device"] == device, "Wrong approval target");
                return Ok((
                    grant["tenant"]
                        .as_str()
                        .context("Missing tenant")?
                        .to_owned(),
                    grant["code"].as_str().context("Missing code")?.to_owned(),
                ));
            }
            202 => {
                for _ in 0..20 {
                    thread::sleep(Duration::from_millis(100));
                    check_wait()?;
                }
            }
            _ => anyhow::bail!("Invalid approval response"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn origin_excludes_credentials_and_non_local_http() {
        for s in [
            "http://localhost",
            "https://user:pass@abc.de",
            "https://abc.de/a",
            "https://abc.de?q=1",
            "https://abc.de/#hello",
            "https://abc.de:9999999",
            "http://127.0.0.1.example.com",
        ] {
            assert!(origin(Some(s.to_owned())).is_err(), "{s}");
        }
        for s in [
            "http://127.0.0.1:1234/",
            "https://edge.example.org",
            "https://example.org:9090",
        ] {
            assert_eq!(origin(Some(s.to_owned())).unwrap(), s.trim_end_matches('/'));
        }
    }
}
