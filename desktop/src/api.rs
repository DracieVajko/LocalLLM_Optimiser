//! Minimal loopback HTTP client for the local LLMOptimiser API.

use crate::i18n::tr;
use std::time::Duration;

use serde_json::Value;

pub use crate::engine::HOST;

pub fn agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(30)))
        .build()
        .new_agent()
}

pub fn long_agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(900)))
        .build()
        .new_agent()
}

/// Client for the component routes: keeps the server's explanation of a refused
/// request (HTTP 4xx) instead of reducing it to a status code.
pub fn component_agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(120)))
        .http_status_as_error(false)
        .build()
        .new_agent()
}

fn parse(text: &str, path: &str) -> Result<Value, String> {
    if text.trim().is_empty() {
        return Ok(Value::Null);
    }
    serde_json::from_str(text).map_err(|e| format!("invalid JSON from {path}: {e}"))
}

pub fn get_json(agent: &ureq::Agent, port: u16, path: &str) -> Result<Value, String> {
    let url = format!("http://{HOST}:{port}{path}");
    let mut response = agent.get(&url).call().map_err(reason)?;
    let text = response
        .body_mut()
        .read_to_string()
        .map_err(|e| e.to_string())?;
    parse(&text, path)
}

pub fn send_json(
    agent: &ureq::Agent,
    port: u16,
    method: &str,
    path: &str,
    body: Option<&Value>,
) -> Result<Value, String> {
    let url = format!("http://{HOST}:{port}{path}");
    let payload = match body {
        Some(value) => Some(serde_json::to_string(value).map_err(|e| e.to_string())?),
        None => None,
    };
    let mut response = match method.to_ascii_uppercase().as_str() {
        "POST" => {
            let request = agent.post(&url).header("Content-Type", "application/json");
            match payload {
                Some(text) => request.send(text.as_str()),
                None => request.send(""),
            }
        }
        "PUT" => {
            let request = agent.put(&url).header("Content-Type", "application/json");
            match payload {
                Some(text) => request.send(text.as_str()),
                None => request.send(""),
            }
        }
        "DELETE" => agent.delete(&url).header("Content-Type", "application/json").call(),
        _ => agent.get(&url).header("Content-Type", "application/json").call(),
    }
    .map_err(reason)?;
    let text = response
        .body_mut()
        .read_to_string()
        .map_err(|e| e.to_string())?;
    parse(&text, path)
}

/// Why the engine gave no answer, in words a person can act on.
fn reason(error: ureq::Error) -> String {
    match error {
        ureq::Error::Io(_) | ureq::Error::ConnectionFailed => {
            tr("The engine is not answering. Close the window and open LLMOptimiser again.").to_string()
        }
        other => other.to_string(),
    }
}

/// The bytes of a picture; a refusal becomes the explanation of the engine.
pub fn get_bytes(port: u16, path: &str) -> Result<Vec<u8>, String> {
    let mut response = component_agent().get(format!("http://{HOST}:{port}{path}")).call().map_err(reason)?;
    let good = response.status().is_success();
    let body = response.body_mut().with_config().limit(40_000_000).read_to_vec().map_err(|e| e.to_string())?;
    if good {
        return Ok(body);
    }
    let answer: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    Err(answer.get("detail").and_then(Value::as_str).unwrap_or("HTTP error").to_string())
}

/// Encode one path segment (mirrors JavaScript encodeURIComponent).
pub fn encode_segment(value: &str) -> String {
    let mut out = String::new();
    for byte in value.as_bytes() {
        let ch = *byte as char;
        if ch.is_ascii_alphanumeric() || matches!(ch, '-' | '_' | '.' | '~' | '!') {
            out.push(ch);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}
