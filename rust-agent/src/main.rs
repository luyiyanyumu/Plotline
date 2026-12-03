mod engine;

use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, BufWriter, Read, Write};

const FRAME_LIMIT: usize = 32 * 1024 * 1024;

fn provenance() -> Value {
    json!({
        "package": env!("CARGO_PKG_NAME"),
        "version": env!("CARGO_PKG_VERSION"),
        "mode": "rust-native",
        "protocol": 1
    })
}

/// One child serves one conversation segment. The parent owns all credentials,
/// permissions and side effects. Stdout carries only newline-delimited frames.
struct Wire {
    input: BufReader<io::Stdin>,
    output: BufWriter<io::Stdout>,
    sequence: u64,
}

impl Wire {
    fn read_frame(&mut self) -> Result<Value, String> {
        let mut bytes = Vec::new();
        let count = self
            .input
            .by_ref()
            .take(FRAME_LIMIT as u64 + 1)
            .read_until(b'\n', &mut bytes)
            .map_err(|e| e.to_string())?;
        if count == 0 {
            return Err("Harness input closed".into());
        }
        if count > FRAME_LIMIT || bytes.last() != Some(&b'\n') {
            return Err("Incomplete or oversized JSONL frame".into());
        }
        serde_json::from_slice(&bytes).map_err(|_| "Invalid JSONL frame".into())
    }

    fn send(&mut self, frame: &Value) -> Result<(), String> {
        let bytes = serde_json::to_vec(frame).map_err(|e| e.to_string())?;
        if bytes.len() >= FRAME_LIMIT {
            return Err("Harness protocol frame too large".into());
        }
        self.output
            .write_all(&bytes)
            .and_then(|_| self.output.write_all(b"\n"))
            .and_then(|_| self.output.flush())
            .map_err(|e| e.to_string())
    }

    fn request(&mut self, mut frame: Value) -> Result<String, String> {
        self.sequence += 1;
        let id = self.sequence.to_string();
        frame["id"] = json!(id);
        frame["type"] = json!("request");
        self.send(&frame)?;
        Ok(id)
    }

    fn response(&mut self) -> Result<(String, Result<Value, String>), String> {
        let mut frame = self.read_frame()?;
        match frame["type"].as_str() {
            Some("cancel") => return Err("Harness run canceled".into()),
            Some("response") => {}
            _ => return Err("Expected a callback response".into()),
        }
        let id = frame["id"]
            .as_str()
            .ok_or("Missing callback id")?
            .to_owned();
        let reply = if !frame["error"].is_null() {
            Err(frame["error"]
                .as_str()
                .or(frame["error"]["message"].as_str())
                .unwrap_or("Host callback failed")
                .to_owned())
        } else {
            Ok(frame["result"].take())
        };
        Ok((id, reply))
    }

    fn model(&mut self, messages: &[Value], tools: &[Value]) -> Result<Value, String> {
        let id = self.request(json!({"method": "model", "messages": messages, "tools": tools}))?;
        let (received, result) = self.response()?;
        if received != id {
            return Err("Unexpected model callback id".into());
        }
        result
    }

    /// Fill available read slots as replies arrive, then return results in
    /// declaration order. The engine separates exclusive calls into singletons.
    fn tools(
        &mut self,
        calls: &[Value],
        limit: usize,
    ) -> Result<Vec<Result<Value, String>>, String> {
        let mut pending = HashMap::new();
        let mut results = vec![None; calls.len()];
        let mut next = 0;
        while next < calls.len() || !pending.is_empty() {
            while next < calls.len() && pending.len() < limit.max(1) {
                let id = self.request(json!({"method": "tool", "call": calls[next]}))?;
                pending.insert(id, next);
                next += 1;
            }
            let (id, result) = self.response()?;
            let index = pending.remove(&id).ok_or("Unexpected tool callback id")?;
            results[index] = Some(result);
        }
        results
            .into_iter()
            .map(|value| value.ok_or_else(|| "Missing tool result".into()))
            .collect()
    }
}

fn main() {
    let mut wire = Wire {
        input: BufReader::new(io::stdin()),
        output: BufWriter::new(io::stdout()),
        sequence: 0,
    };
    if std::env::args().nth(1).as_deref() == Some("--check") {
        if wire.send(&provenance()).is_err() {
            std::process::exit(1);
        }
        return;
    }
    let run = wire.read_frame().and_then(|start| {
        if start["type"] != "start" {
            return Err("Expected a start frame".into());
        }
        engine::run(start, &mut wire)
    });
    let mut result = match run {
        Ok(mut terminal) => {
            terminal["type"] = json!("done");
            terminal
        }
        Err(error) => json!({"type": "error", "message": error}),
    };
    if let Err(error) = wire.send(&result) {
        // An oversized final history must still yield a small terminal error.
        result = json!({"type": "error", "message": error});
        if wire.send(&result).is_err() {
            std::process::exit(1);
        }
    }
}
