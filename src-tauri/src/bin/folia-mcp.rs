//! Connects agent apps that speak MCP over stdin/stdout to the running Folia.
//!
//! It holds no logic of its own: every message goes to Folia's local address with the token that
//! Folia leaves in `bridge.json`, so no agent configuration contains a secret. While Folia is
//! closed it answers from `mcp-cache.json` what the tools are, and opens Folia on the first call
//! that needs it.

use std::io::{self, BufRead, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

/// The packaged app unpacks itself on start, which can take a while on a slow disk.
const START_TIMEOUT: Duration = Duration::from_secs(90);
/// Reading a long paper with a model takes minutes.
const CALL_TIMEOUT: Duration = Duration::from_secs(15 * 60);

#[derive(Debug)]
enum Failure {
    /// Folia is not running.
    Closed,
    /// Folia answered with a refusal, or the connection broke mid-call.
    Refused(String),
}

struct Access {
    url: String,
    token: String,
    app: String,
}

struct Bridge {
    data_dir: PathBuf,
    http: ureq::Agent,
    /// Name of the agent app and protocol version, as agreed in `initialize`.
    session: Mutex<(String, String)>,
    starting: Mutex<()>,
}

fn default_data_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("FOLIA_DATA_DIR") {
        return PathBuf::from(dir);
    }
    let var = |name: &str| std::env::var(name).ok().map(PathBuf::from);
    if cfg!(target_os = "windows") {
        var("LOCALAPPDATA")
            .or_else(|| var("USERPROFILE").map(|h| h.join("AppData").join("Local")))
            .unwrap_or_default()
            .join("Folia")
    } else if cfg!(target_os = "macos") {
        var("HOME")
            .unwrap_or_default()
            .join("Library/Application Support/Folia")
    } else {
        var("XDG_DATA_HOME")
            .or_else(|| var("HOME").map(|h| h.join(".local/share")))
            .unwrap_or_default()
            .join("folia")
    }
}

/// `http://127.0.0.1:8765/mcp` -> `127.0.0.1:8765`
fn authority(url: &str) -> &str {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    rest.split('/').next().unwrap_or(rest)
}

fn is_listening(url: &str) -> bool {
    authority(url)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.next())
        .is_some_and(|a| TcpStream::connect_timeout(&a, Duration::from_millis(400)).is_ok())
}

fn launch(app: &str) -> bool {
    // Some agent apps come from the Microsoft Store and give their children a private copy of
    // AppData. Opened through Explorer, Folia runs outside it and keeps using the real library.
    let mut cmd = if cfg!(target_os = "windows") {
        let mut c = Command::new("explorer.exe");
        c.arg(app);
        c
    } else {
        Command::new(app)
    };
    cmd.stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .is_ok()
}

/// What Folia wrote in an error body, as one readable sentence.
fn explain(status: u16, body: &str) -> String {
    let parsed: Value = serde_json::from_str(body).unwrap_or(Value::Null);
    let err = parsed.get("error").unwrap_or(&parsed);
    let text = |key: &str| err.get(key).and_then(Value::as_str).unwrap_or("");
    let said = format!("{} {}", text("message"), text("suggested_fix"));
    if said.trim().is_empty() {
        format!("Folia answered with HTTP {status}.")
    } else {
        said.trim().to_string()
    }
}

/// How a failure is told to the agent: tools report theirs as a result that the model can read.
fn failure_reply(id: &Value, method: &str, text: &str) -> Value {
    if method == "tools/call" {
        json!({"jsonrpc": "2.0", "id": id, "result": {
            "content": [{"type": "text", "text": text}], "isError": true}})
    } else {
        json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32000, "message": text}})
    }
}

/// Protocol versions are dates, so the older of two is the smaller string.
fn older<'a>(a: &'a str, b: &'a str) -> &'a str {
    if a.is_empty() || (!b.is_empty() && b < a) {
        b
    } else {
        a
    }
}

impl Bridge {
    fn new(data_dir: PathBuf) -> Self {
        let http = ureq::Agent::new_with_config(
            ureq::Agent::config_builder()
                .timeout_connect(Some(Duration::from_secs(3)))
                .timeout_global(Some(CALL_TIMEOUT))
                .http_status_as_error(false)
                .proxy(None)
                .max_redirects(0)
                // Folia closes a quiet connection after a few seconds. Reusing one at that moment
                // breaks the call, and repeating it blindly could import or write twice.
                .max_idle_connections(0)
                .build(),
        );
        Bridge {
            data_dir,
            http,
            session: Mutex::new((String::new(), String::new())),
            starting: Mutex::new(()),
        }
    }

    fn read_json(&self, name: &str) -> Value {
        std::fs::read_to_string(self.data_dir.join(name))
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or(Value::Null)
    }

    /// Read again for every message: Folia rewrites the file each time that it starts.
    fn access(&self) -> Option<Access> {
        let v = self.read_json("bridge.json");
        let text = |key: &str| v.get(key).and_then(Value::as_str).unwrap_or("").to_string();
        let found = Access {
            url: text("url"),
            token: text("token"),
            app: text("app"),
        };
        let local = matches!(
            authority(&found.url).rsplit_once(':').map(|(host, _)| host),
            Some("127.0.0.1" | "localhost" | "[::1]")
        );
        (local && !found.token.is_empty()).then_some(found)
    }

    fn send(&self, line: &str) -> Result<Option<Value>, Failure> {
        let access = self.access().ok_or(Failure::Closed)?;
        if !is_listening(&access.url) {
            return Err(Failure::Closed);
        }
        let (client, version) = self.session.lock().unwrap().clone();
        let mut request = self
            .http
            .post(&access.url)
            .header("Content-Type", "application/json")
            .header("Accept", "application/json, text/event-stream")
            .header("Authorization", format!("Bearer {}", access.token));
        if !client.is_empty() {
            request = request.header("X-Folia-Client", client);
        }
        if !version.is_empty() {
            request = request.header("MCP-Protocol-Version", version);
        }
        let mut response = request
            .send(line)
            .map_err(|e| Failure::Refused(format!("The connection with Folia broke: {e}.")))?;
        let status = response.status().as_u16();
        let body = response
            .body_mut()
            .with_config()
            .limit(64 * 1024 * 1024)
            .read_to_string()
            .map_err(|e| Failure::Refused(format!("The answer from Folia was cut off: {e}.")))?;
        if body.trim().is_empty() && (200..300).contains(&status) {
            return Ok(None);
        }
        match serde_json::from_str::<Value>(&body) {
            Ok(v) if v.get("jsonrpc").is_some() => Ok(Some(v)),
            _ => Err(Failure::Refused(explain(status, &body))),
        }
    }

    fn cached(&self, id: &Value, method: &str, message: &Value) -> Option<Value> {
        if method == "ping" {
            return Some(json!({"jsonrpc": "2.0", "id": id, "result": {}}));
        }
        let mut result = self.read_json("mcp-cache.json").get(method)?.clone();
        if method == "initialize" {
            let asked = message["params"]["protocolVersion"].as_str().unwrap_or("");
            let known = result["protocolVersion"].as_str().unwrap_or("").to_string();
            result["protocolVersion"] = json!(older(asked, &known));
        }
        Some(json!({"jsonrpc": "2.0", "id": id, "result": result}))
    }

    /// Opens Folia and waits until it answers. Calls that arrive meanwhile wait for the same start.
    fn open_folia(&self) -> Result<(), String> {
        let _one_at_a_time = self.starting.lock().unwrap();
        let access = self.access().ok_or(
            "Folia has not been opened on this computer yet. Ask the user to open it once and try again.",
        )?;
        if is_listening(&access.url) {
            return Ok(());
        }
        if access.app.is_empty() || !launch(&access.app) {
            return Err("Folia is closed. Ask the user to open it and try again.".into());
        }
        let began = Instant::now();
        while began.elapsed() < START_TIMEOUT {
            thread::sleep(Duration::from_millis(300));
            if is_listening(&access.url) {
                return Ok(());
            }
        }
        Err("Folia is taking too long to open. Try again in a moment.".into())
    }

    fn remember_client(&self, message: &Value) {
        if let Some(name) = message["params"]["clientInfo"]["name"].as_str() {
            // It travels as a header, which only takes plain characters.
            let plain: String = name
                .chars()
                .filter(|c| c.is_ascii_alphanumeric() || " -_.".contains(*c))
                .take(60)
                .collect();
            self.session.lock().unwrap().0 = plain.trim().to_string();
        }
    }

    fn handle(&self, line: &str) -> Option<Value> {
        let Ok(message) = serde_json::from_str::<Value>(line) else {
            return Some(json!({"jsonrpc": "2.0", "id": null,
                "error": {"code": -32700, "message": "This is not valid JSON."}}));
        };
        let method = message.get("method").and_then(Value::as_str).unwrap_or("");
        let id = message.get("id").filter(|v| !v.is_null()).cloned();
        if method == "initialize" {
            self.remember_client(&message);
        }

        let mut outcome = self.send(line);
        let Some(id) = id else {
            return None; // a notification: nobody waits for an answer
        };
        if matches!(outcome, Err(Failure::Closed)) {
            if let Some(reply) = self.cached(&id, method, &message) {
                self.remember_version(method, &reply);
                return Some(reply);
            }
            outcome = match self.open_folia() {
                Ok(()) => self.send(line),
                Err(why) => Err(Failure::Refused(why)),
            };
        }
        match outcome {
            Ok(Some(reply)) => {
                self.remember_version(method, &reply);
                Some(reply)
            }
            Ok(None) => Some(failure_reply(&id, method, "Folia sent an empty answer.")),
            Err(Failure::Closed) => Some(failure_reply(&id, method, "Folia closed. Try again.")),
            Err(Failure::Refused(why)) => Some(failure_reply(&id, method, &why)),
        }
    }

    fn remember_version(&self, method: &str, reply: &Value) {
        if method == "initialize" {
            if let Some(v) = reply["result"]["protocolVersion"].as_str() {
                self.session.lock().unwrap().1 = v.to_string();
            }
        }
    }
}

fn print(reply: &Value) {
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{reply}");
    let _ = out.flush();
}

fn main() {
    let mut data_dir = default_data_dir();
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--data-dir" => {
                if let Some(dir) = args.next() {
                    data_dir = PathBuf::from(dir);
                }
            }
            "--version" => {
                println!("folia-mcp {}", env!("CARGO_PKG_VERSION"));
                return;
            }
            _ => {
                eprintln!("Usage: folia-mcp [--data-dir FOLDER]\nAgent apps start this program; it is not meant to be run by hand.");
                std::process::exit(2);
            }
        }
    }

    let bridge = Arc::new(Bridge::new(data_dir));
    let mut calls: Vec<thread::JoinHandle<()>> = Vec::new();
    for line in io::stdin().lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        // The greeting settles the version that later messages declare, so it goes alone.
        if line.contains("\"initialize\"") {
            if let Some(reply) = bridge.handle(&line) {
                print(&reply);
            }
            continue;
        }
        calls.retain(|c| !c.is_finished());
        let bridge = Arc::clone(&bridge);
        calls.push(thread::spawn(move || {
            if let Some(reply) = bridge.handle(&line) {
                print(&reply);
            }
        }));
    }
    for call in calls {
        let _ = call.join();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions_and_addresses() {
        assert_eq!(older("2025-11-25", "2025-06-18"), "2025-06-18");
        assert_eq!(older("2025-03-26", "2025-06-18"), "2025-03-26");
        assert_eq!(older("", "2025-06-18"), "2025-06-18");
        assert_eq!(authority("http://127.0.0.1:8765/mcp"), "127.0.0.1:8765");
    }

    #[test]
    fn failures_reach_the_model() {
        let tool = failure_reply(&json!(1), "tools/call", "no");
        assert_eq!(tool["result"]["isError"], true);
        let other = failure_reply(&json!(1), "resources/read", "no");
        assert_eq!(other["error"]["message"], "no");
        let body = r#"{"error":{"message":"Bad token.","suggested_fix":"Connect again."}}"#;
        assert_eq!(explain(401, body), "Bad token. Connect again.");
        assert_eq!(explain(502, "<html>"), "Folia answered with HTTP 502.");
    }

    /// Folia hangs up on quiet connections. This one does it on any second use of a connection.
    #[test]
    fn every_call_opens_its_own_connection() {
        use std::io::Read;
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        thread::spawn(move || {
            for stream in listener.incoming() {
                let mut stream = stream.unwrap();
                thread::spawn(move || {
                    let mut buf = [0u8; 4096];
                    let mut seen = String::new();
                    while !seen.ends_with("ping\"}") {
                        match stream.read(&mut buf) {
                            Ok(n) if n > 0 => seen.push_str(&String::from_utf8_lossy(&buf[..n])),
                            _ => return,
                        }
                    }
                    let body = r#"{"jsonrpc":"2.0","id":1,"result":{}}"#;
                    let head = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length";
                    let _ = write!(stream, "{head}: {}\r\n\r\n{body}", body.len());
                    let _ = stream.read(&mut buf);
                });
            }
        });
        let dir = std::env::temp_dir().join(format!("folia-mcp-conn-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let access = json!({"url": format!("http://127.0.0.1:{port}/mcp"), "token": "t", "app": ""});
        std::fs::write(dir.join("bridge.json"), access.to_string()).unwrap();
        let bridge = Bridge::new(dir.clone());
        for _ in 0..3 {
            let reply = bridge.send(r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#);
            assert!(matches!(reply, Ok(Some(_))), "{reply:?}");
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn never_sends_the_token_to_another_computer() {
        let dir = std::env::temp_dir().join(format!("folia-mcp-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let write = |url: &str| {
            let text = json!({"url": url, "token": "t", "app": ""}).to_string();
            std::fs::write(dir.join("bridge.json"), text).unwrap();
        };
        let bridge = Bridge::new(dir.clone());
        write("http://evil.example:8765/mcp");
        assert!(bridge.access().is_none());
        write("http://127.0.0.1:8765/mcp");
        assert!(bridge.access().is_some());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
