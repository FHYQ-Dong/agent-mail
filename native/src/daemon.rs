//! One synchronizer per local SQLite database. The lock follows the MCP process:
//! normal exit, a broken stdin pipe and process termination all release it.
use anyhow::{Context, Result, bail, ensure};
use rusqlite::Connection;
use std::{
    fs::{File, OpenOptions},
    io::{ErrorKind, Read, Write},
    net::{IpAddr, TcpStream, ToSocketAddrs},
    path::{Path, PathBuf},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};
use tungstenite::{
    Message, client::IntoClientRequest, client_tls_with_config, protocol::WebSocketConfig,
    stream::MaybeTlsStream,
};

mod network;
pub(crate) use network::status as network_status;

const TICK: Duration = Duration::from_millis(250);
const RETRY: Duration = Duration::from_secs(2);
const FALLBACK: Duration = Duration::from_secs(5);
const RECONCILE: Duration = Duration::from_secs(60);
const HANDSHAKE: Duration = Duration::from_secs(4);

fn side(path: &Path, extension: &str) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(extension);
    name.into()
}

// Never unlink a live lock file. Another process could acquire a different inode.
pub(crate) fn acquire(path: &Path) -> Result<File> {
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(side(path, ".sync.lock"))?;
    lock.try_lock()
        .context("Another Agent Mail sync process owns this database")?;
    Ok(lock)
}

pub struct Guard {
    stop: Arc<AtomicBool>,
    done: mpsc::Receiver<()>,
}

impl Drop for Guard {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        // Never block MCP shutdown indefinitely on a hung network request.
        let _ = self.done.recv_timeout(Duration::from_millis(1000));
    }
}

pub(crate) fn background(job: impl FnOnce(Arc<AtomicBool>) + Send + 'static) -> Guard {
    let stop = Arc::new(AtomicBool::new(false));
    let owner_stop = stop.clone();
    let (tx, done) = mpsc::channel();
    thread::spawn(move || {
        job(owner_stop);
        let _ = tx.send(());
    });
    Guard { stop, done }
}

pub fn start(path: &Path) -> Guard {
    let path = path.to_owned();
    background(move |owner_stop| {
        let config = side(&path, ".sync.device");
        while !owner_stop.load(Ordering::Acquire) {
            if config.is_file()
                && let Ok(_owner) = acquire(&path)
            {
                // A replaced or deleted config stops watch before acquiring a new one.
                if crate::device::sync::watch(&path, &owner_stop).is_err() {
                    let _failed = network::mark(&path, "config-error");
                    // Never print server content, web credentials or logs on MCP stdout.
                    wait_until(&owner_stop, RETRY);
                    continue;
                }
            }
            wait_until(&owner_stop, TICK);
        }
    })
}

pub(crate) fn wait_until(cancel: &AtomicBool, delay: Duration) {
    let end = Instant::now() + delay;
    while !cancel.load(Ordering::Acquire) {
        let left = end.saturating_duration_since(Instant::now());
        if left.is_zero() {
            break;
        }
        thread::sleep(left.min(TICK));
    }
}

#[derive(Default)]
struct Hints {
    online: AtomicBool,
    dirty: AtomicBool,
    stop: AtomicBool,
}

fn trace(message: &'static str) {
    if std::env::var("AGENT_MAIL_SYNC_TRACE").as_deref() == Ok("1") {
        eprintln!("agent-mail: ws {message}");
    }
}

fn needs_proxy(uri: &ureq::http::Uri, proxy: &ureq::Proxy) -> bool {
    let host = uri.host().unwrap_or("").trim_matches(['[', ']']);
    !host.eq_ignore_ascii_case("localhost")
        && !host.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
        && !proxy.is_no_proxy(uri)
}

// CONNECT carries just the destination. Only after the tunnel is established
// does tungstenite authenticate the relay with TLS and send the bearer header.
fn tunnel(socket: &mut TcpStream, host: &str, port: u16) -> Result<()> {
    write!(
        socket,
        "CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n"
    )?;
    let deadline = Instant::now() + HANDSHAKE;
    let mut header = [0u8; 8192];
    let mut len = 0;
    while !header[..len].ends_with(b"\r\n\r\n") {
        ensure!(
            len < header.len() && Instant::now() < deadline,
            "Invalid CONNECT response"
        );
        let count = socket.read(&mut header[len..])?;
        ensure!(count > 0, "Proxy closed connection");
        len += count;
    }
    let status = header[..len]
        .split(|&c| c == b'\r')
        .next()
        .unwrap_or_default();
    let mut parts = status.split(|&c| c == b' ');
    ensure!(
        matches!(parts.next(), Some(b"HTTP/1.0" | b"HTTP/1.1")) && parts.next() == Some(b"200"),
        "CONNECT rejected"
    );
    Ok(())
}

fn dial(
    uri: &ureq::http::Uri,
    port: u16,
    proxy: Option<ureq::Proxy>,
    signal: &Hints,
) -> Result<TcpStream> {
    let host = uri.host().context("Missing host")?;
    let proxy = proxy.filter(|p| needs_proxy(uri, p));
    let (peer, peer_port) = if let Some(p) = &proxy {
        ensure!(
            matches!(p.protocol(), ureq::ProxyProtocol::Http)
                && p.username().is_none()
                && p.password().is_none(),
            "Unsupported proxy"
        );
        (p.host(), p.port())
    } else {
        (host, port)
    };
    for address in (peer.trim_matches(['[', ']']), peer_port).to_socket_addrs()? {
        ensure!(!signal.stop.load(Ordering::Acquire), "Stopped");
        if let Ok(mut tcp) = TcpStream::connect_timeout(&address, HANDSHAKE) {
            tcp.set_read_timeout(Some(HANDSHAKE))?;
            tcp.set_write_timeout(Some(HANDSHAKE))?;
            if proxy.is_some() {
                tunnel(&mut tcp, host, port)?;
            }
            return Ok(tcp);
        }
    }
    bail!("Failed to connect")
}

// Keep the socket and all TLS operations on one thread. HTTPS pulls and local
// outbox changes must still progress while DNS, TLS or upgrade are pending.
fn subscription(origin: &str, auth: &str, signal: &Hints) -> Result<()> {
    let origin = origin.trim_end_matches('/');
    let uri: tungstenite::http::Uri = origin.parse()?;
    let host = uri.host().context("Missing host")?;
    let (scheme, port) = match uri.scheme_str() {
        Some("https") => ("wss", 443),
        Some("http") if matches!(host, "127.0.0.1" | "[::1]") => ("ws", 80),
        _ => bail!("Expected a secure relay origin"),
    };
    let authority = uri.authority().context("Missing authority")?;
    ensure!(
        !authority.as_str().contains('@') && uri.path() == "/" && uri.query().is_none(),
        "Expected a relay origin"
    );
    let mut request = format!("{scheme}://{authority}/v1/events").into_client_request()?;
    request
        .headers_mut()
        .insert("User-Agent", crate::USER_AGENT.parse()?);
    request.headers_mut().insert("Authorization", auth.parse()?);
    let tcp = dial(
        &uri,
        uri.port_u16().unwrap_or(port),
        ureq::Proxy::try_from_env(),
        signal,
    )?;
    let config = WebSocketConfig::default()
        .read_buffer_size(4096)
        .max_frame_size(Some(1024))
        .max_message_size(Some(1024));
    let (mut ws, _) = client_tls_with_config(request, tcp, Some(config), None)
        .map_err(|_| anyhow::anyhow!("Failed WebSocket handshake"))?;
    match ws.get_mut() {
        MaybeTlsStream::Plain(s) => s.set_read_timeout(Some(TICK))?,
        MaybeTlsStream::NativeTls(s) => s.get_ref().set_read_timeout(Some(TICK))?,
        _ => bail!("Unsupported transport"),
    }
    let started = Instant::now();
    while !signal.stop.load(Ordering::Acquire) {
        if !signal.online.load(Ordering::Acquire) && started.elapsed() > HANDSHAKE {
            bail!("Missing ready frame")
        }
        match ws.read() {
            Ok(Message::Text(s)) => {
                let event: serde_json::Value = serde_json::from_str(s.as_str())?;
                match event["type"].as_str() {
                    Some("ready") => {
                        signal.online.store(true, Ordering::Release);
                        trace("ready");
                    }
                    Some("mail") => trace("mail"),
                    _ => continue,
                }
                // Ready also reconciles the handshake gap after initial HTTP restore.
                signal.dirty.store(true, Ordering::Release);
            }
            Ok(Message::Close(_)) => break,
            Ok(_) => {}
            Err(tungstenite::Error::Io(e))
                if matches!(
                    e.kind(),
                    ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted
                ) => {}
            Err(_) => break,
        }
    }
    let _ = ws.close(None);
    Ok(())
}

fn push(origin: &str, auth: &str, signal: &Hints) {
    let mut backoff = RETRY;
    while !signal.stop.load(Ordering::Acquire) {
        let start = Instant::now();
        let _ = subscription(origin, auth, signal);
        trace("disconnected");
        if signal.online.swap(false, Ordering::AcqRel) {
            signal.dirty.store(true, Ordering::Release);
            if start.elapsed() >= RECONCILE {
                backoff = RETRY
            }
        }
        wait_until(&signal.stop, backoff);
        backoff = (backoff * 2).min(RECONCILE);
    }
}

pub(crate) fn reconcile(
    db: &mut Connection,
    origin: &str,
    auth: &str,
    stopped: &dyn Fn() -> bool,
    quiet: bool,
    mut presence_due: impl FnMut(&Connection) -> bool,
    mut exchange: impl FnMut(&mut Connection) -> Result<bool>,
) -> Result<()> {
    let signal = Hints::default();
    let mut reporter = network::Reporter::new(db);
    let mut state = "connecting";
    reporter.show(state);
    thread::scope(|scope| {
        let mut started = false;
        let mut revision = None;
        let mut last = Instant::now();
        let mut retry = last;
        let mut backoff = RETRY;
        while !stopped() {
            let interval = if signal.online.load(Ordering::Acquire) {
                RECONCILE
            } else {
                FALLBACK
            };
            if Instant::now() >= retry {
                // The connection is also used by exchange: data_version observes other
                // connections only. A concurrent local write is noticed on the next tick.
                let current = db
                    .query_row("PRAGMA data_version", [], |r| r.get::<_, i64>(0))
                    .ok();
                if signal.dirty.swap(false, Ordering::AcqRel)
                    || revision.is_none()
                    || current != revision
                    || last.elapsed() >= interval
                    || presence_due(db)
                {
                    match exchange(db) {
                        Ok(more) => {
                            state = "http";
                            last = Instant::now();
                            revision = current;
                            backoff = RETRY;
                            if more {
                                signal.dirty.store(true, Ordering::Release);
                            }
                            if !started && !stopped() {
                                started = true;
                                scope.spawn(|| push(origin, auth, &signal));
                            }
                        }
                        Err(error) => {
                            state = network::failure(&error);
                            if !quiet {
                                eprintln!("Sync unavailable, retrying in {}s", backoff.as_secs());
                            }
                            signal.dirty.store(true, Ordering::Release);
                            retry = Instant::now() + backoff;
                            backoff = (backoff * 2).min(RECONCILE);
                        }
                    }
                }
            }
            reporter.show(
                if state == "http" && signal.online.load(Ordering::Acquire) {
                    "websocket"
                } else {
                    state
                },
            );
            thread::sleep(TICK);
        }
        signal.stop.store(true, Ordering::Release);
        Ok(())
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn proxy_excludes_loopback_and_no_proxy() {
        let proxy = ureq::Proxy::builder(ureq::ProxyProtocol::Http)
            .host("127.0.0.1")
            .port(1080)
            .no_proxy(".internal.invalid")
            .no_proxy("skip.invalid")
            .build()
            .unwrap();
        for host in [
            "localhost",
            "127.0.0.2",
            "[::1]",
            "skip.invalid",
            "a.internal.invalid",
        ] {
            assert!(!needs_proxy(
                &format!("https://{host}").parse().unwrap(),
                &proxy
            ));
        }
        assert!(needs_proxy(
            &"https://external.invalid".parse().unwrap(),
            &proxy
        ));
    }

    #[test]
    fn connect_defers_dns_and_checks_proxy_status() {
        for (status, ok) in [
            ("200 Established", true),
            ("407 Authentication Required", false),
        ] {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let proxy =
                ureq::Proxy::new(&format!("http://{}", listener.local_addr().unwrap())).unwrap();
            let server = thread::spawn(move || {
                let (mut socket, _) = listener.accept().unwrap();
                socket.set_read_timeout(Some(HANDSHAKE)).unwrap();
                const EXPECTED: &[u8] =
                    b"CONNECT relay.invalid:8443 HTTP/1.1\r\nHost: relay.invalid:8443\r\n\r\n";
                let mut request = [0; EXPECTED.len()];
                socket.read_exact(&mut request).unwrap();
                assert_eq!(&request, EXPECTED);
                write!(socket, "HTTP/1.1 {status}\r\n").unwrap();
                socket
                    .write_all(b"Proxy-Agent: local-test\r\n\r\n")
                    .unwrap();
            });
            let uri = "https://relay.invalid:8443".parse().unwrap();
            assert_eq!(dial(&uri, 8443, Some(proxy), &Hints::default()).is_ok(), ok);
            server.join().unwrap();
        }
    }
}
