use crate::{provenance, Wire};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

// Keep imported messages opaque. In particular, image blocks, context annotations, and
// provider protocol references must survive a turn without conversion to plain text.
fn text_of(content: &Value) -> String {
    if let Some(text) = content.as_str() {
        return text.to_owned();
    }
    content
        .as_array()
        .into_iter()
        .flatten()
        .filter(|block| block["type"] == "text")
        .filter_map(|block| block["text"].as_str())
        .collect()
}

fn take_array(value: &mut Value, key: &str) -> Result<Vec<Value>, String> {
    match value.get_mut(key).map(Value::take) {
        None | Some(Value::Null) => Ok(vec![]),
        Some(Value::Array(items)) => Ok(items),
        _ => Err(format!("{key} must be an array")),
    }
}

fn initial_history(start: &mut Value) -> Result<(String, Vec<Value>), String> {
    let mut history = take_array(start, "messages")?;
    let mut system = history
        .iter()
        .filter(|row| row["role"] == "system")
        .map(|row| text_of(&row["content"]))
        .collect::<Vec<_>>()
        .join("\n\n");
    if system.is_empty() {
        system = start["systemPrompt"]
            .as_str()
            .unwrap_or_default()
            .to_owned();
    }
    history.retain(|row| row["role"] != "system");
    if !system.is_empty() {
        history.insert(0, json!({"role": "system", "content": system}));
    }
    if !history.last().is_some_and(|row| row["role"] == "user") {
        history.push(json!({"role": "user", "content": start["prompt"].as_str().unwrap_or("")}));
    }
    Ok((system, history))
}

fn apply_snapshot(history: &mut Vec<Value>, snapshot: Value, system: &str) -> Result<(), String> {
    let Value::Array(mut rows) = snapshot else {
        return Err("contextSnapshot must be an array".into());
    };
    let snapshot_system = rows
        .first()
        .filter(|row| row["role"] == "system")
        .map(|row| text_of(&row["content"]))
        .unwrap_or_default();
    if snapshot_system != system || rows.iter().skip(1).any(|row| row["role"] == "system") {
        return Err("contextSnapshot cannot change the system prompt".into());
    }
    let mut pending = HashSet::new();
    for row in &rows {
        let role = row["role"].as_str().unwrap_or("");
        if !matches!(role, "system" | "developer" | "assistant" | "tool" | "user") {
            return Err("Invalid contextSnapshot role".into());
        }
        if role == "tool" {
            if !row["tool_call_id"]
                .as_str()
                .is_some_and(|id| pending.remove(id))
            {
                return Err("Unmatched contextSnapshot tool result".into());
            }
            continue;
        }
        if !pending.is_empty() {
            return Err("Incomplete contextSnapshot tool group".into());
        }
        if let Some(calls) = row.get("tool_calls").filter(|calls| !calls.is_null()) {
            for call in calls
                .as_array()
                .ok_or("Invalid contextSnapshot tool calls")?
            {
                let id = call["id"].as_str().unwrap_or("");
                let name = call["function"]["name"].as_str().unwrap_or("");
                if role != "assistant" || id.is_empty() || name.is_empty() || !pending.insert(id) {
                    return Err("Invalid contextSnapshot tool call".into());
                }
            }
        }
    }
    if !pending.is_empty() {
        return Err("Incomplete contextSnapshot tool group".into());
    }
    // The system head belongs to the session, not to the fitted history.
    if rows.first().is_some_and(|row| row["role"] == "system") {
        if system.is_empty() {
            rows.remove(0);
        } else {
            rows[0] = json!({"role": "system", "content": system});
        }
    }
    *history = rows;
    Ok(())
}

struct Tools {
    schemas: Vec<Value>,
    parallel: HashMap<String, bool>,
}

impl Tools {
    fn from_start(start: &mut Value) -> Result<Self, String> {
        let mut schemas = vec![];
        let mut parallel = HashMap::new();
        for row in take_array(start, "tools")? {
            let spec = row.get("function").filter(|v| !v.is_null()).unwrap_or(&row);
            let name = spec["name"].as_str().ok_or("Tool name must be a string")?;
            if name == "run_code" {
                return Err("tool name \"run_code\" is reserved".into());
            }
            let mode = start["executionModes"]
                .get(name)
                .filter(|mode| !mode.is_null())
                .unwrap_or(&row["executionMode"]);
            if parallel
                .insert(name.to_owned(), mode == "parallel")
                .is_some()
            {
                return Err(format!("Duplicate tool name: {name}"));
            }
            schemas.push(json!({
                "type": "function",
                "function": {
                    "name": name,
                    "description": spec["description"].as_str().unwrap_or(""),
                    "parameters": spec.get("parameters").filter(|s| !s.is_null()).cloned()
                        .unwrap_or_else(|| json!({"type": "object"})),
                }
            }));
        }
        // JavaScript's stable lexical ordering compares UTF-16 code units.
        schemas.sort_by(|a, b| {
            let a = a["function"]["name"].as_str().unwrap();
            let b = b["function"]["name"].as_str().unwrap();
            a.encode_utf16().cmp(b.encode_utf16())
        });
        Ok(Self { schemas, parallel })
    }

    fn execution_mode(&self, call: &Value) -> Option<bool> {
        self.parallel.get(call["name"].as_str()?).copied()
    }

    fn dispatch(
        &self,
        mut calls: &[Value],
        limit: usize,
        wire: &mut Wire,
        history: &mut Vec<Value>,
    ) -> Result<(), String> {
        while let Some(first) = calls.first() {
            let Some(parallel) = self.execution_mode(first) else {
                let name = first["name"].as_str().unwrap();
                history.push(tool_result(first, Err(format!("unknown tool \"{name}\""))));
                calls = &calls[1..];
                continue;
            };
            // Only a contiguous set of explicitly parallel tools may overlap. An
            // unknown or exclusive entry is a barrier on both sides of its call.
            let count = if parallel {
                calls
                    .iter()
                    .take_while(|call| self.execution_mode(call) == Some(true))
                    .count()
            } else {
                1
            };
            let (group, remaining) = calls.split_at(count);
            let results = wire.tools(group, limit)?;
            if results.len() != group.len() {
                return Err("Missing tool callback result".into());
            }
            history.extend(
                group
                    .iter()
                    .zip(results)
                    .map(|(call, result)| tool_result(call, result)),
            );
            calls = remaining;
        }
        Ok(())
    }
}

fn tool_result(call: &Value, result: Result<Value, String>) -> Value {
    let content = match result {
        Ok(Value::String(text)) => text,
        Ok(value) => value.to_string(),
        Err(message) => format!("[tool error] Error: {message}"),
    };
    json!({"role": "tool", "tool_call_id": call["id"], "content": content})
}

fn append_assistant(
    history: &mut Vec<Value>,
    text: &str,
    calls: &mut [Value],
    protocol_ref: &Value,
) -> Result<(), String> {
    if text.is_empty() && calls.is_empty() {
        return Ok(());
    }
    let mut assistant = json!({"role": "assistant", "content": text});
    if !calls.is_empty() {
        let mut definitions = Vec::with_capacity(calls.len());
        for call in calls {
            let id = call["id"]
                .as_str()
                .ok_or("Invalid model tool call ID")?
                .to_owned();
            let name = call["name"]
                .as_str()
                .ok_or("Invalid model tool name")?
                .to_owned();
            let arguments = call
                .get_mut("arguments")
                .map(Value::take)
                .filter(|v| !v.is_null())
                .unwrap_or_else(|| json!({}));
            definitions.push(json!({"id": id, "type": "function", "function": {
                "name": name, "arguments": arguments.to_string(),
            }}));
            *call = json!({"id": id, "name": name, "arguments": arguments});
        }
        assistant["tool_calls"] = Value::Array(definitions);
    }
    if protocol_ref.as_str().is_some_and(|id| !id.is_empty()) {
        assistant["_protocol_ref"] = protocol_ref.clone();
    }
    history.push(assistant);
    Ok(())
}

pub fn run(mut start: Value, wire: &mut Wire) -> Result<Value, String> {
    let (system, mut messages) = initial_history(&mut start)?;
    let tools = Tools::from_start(&mut start)?;
    let max_turns = start["maxTurns"].as_u64().unwrap_or(0);
    let parallel_limit = match start
        .get("maxParallelToolCalls")
        .filter(|value| !value.is_null())
    {
        None => 10,
        Some(value) => value
            .as_u64()
            .and_then(|n| usize::try_from(n).ok())
            .filter(|n| *n > 0)
            .ok_or("maxParallelToolCalls must be a positive integer")?,
    };
    let mut turns = 0;
    loop {
        // This adapter's model view excludes developer projection records. They
        // still belong to the session and remain in its returned history.
        let mut reply = if messages.iter().any(|row| row["role"] == "developer") {
            let visible: Vec<_> = messages
                .iter()
                .filter(|row| row["role"] != "developer")
                .cloned()
                .collect();
            wire.model(&visible, &tools.schemas)?
        } else {
            wire.model(&messages, &tools.schemas)?
        };
        turns += 1;
        if !reply.is_object() {
            return Err("Model callback must return an object".into());
        }
        if let Some(snapshot) = reply.get_mut("contextSnapshot") {
            apply_snapshot(&mut messages, snapshot.take(), &system)?;
        }
        for row in take_array(&mut reply, "contextMessages")? {
            if row["role"] != "user" && row["role"] != "developer" {
                return Err("contextMessages must contain user or developer messages".into());
            }
            messages.push(row);
        }
        let mut calls = take_array(&mut reply, "tool_calls")?;
        let text = reply["text"].as_str().unwrap_or("");
        let stop = reply["stop_reason"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or("end_turn");
        let mut error = None;
        let reason = match stop {
            "stop" | "end_turn" | "tool_use" | "tool_calls" | "completed" => {
                append_assistant(&mut messages, text, &mut calls, &reply["protocolRef"])?;
                if calls.is_empty() {
                    "end_turn"
                } else {
                    tools.dispatch(&calls, parallel_limit, wire, &mut messages)?;
                    if max_turns == 0 || turns < max_turns {
                        continue;
                    }
                    "max_turns"
                }
            }
            "max_tokens" | "max-tokens" | "length" => {
                // A truncated tool call has no valid response and must never run.
                append_assistant(&mut messages, text, &mut [], &reply["protocolRef"])?;
                stop
            }
            _ => {
                error = Some(if text.is_empty() {
                    format!("Provider stopped: {stop}")
                } else {
                    text.to_owned()
                });
                stop
            }
        };
        let mut result = json!({
            "text": text, "stop_reason": reason, "turns": turns,
            "segment_boundary": reason == "max_turns" && error.is_none(),
            "messages": messages, "harness": provenance(),
        });
        if let Some(error) = error {
            result["error"] = Value::String(error);
        }
        return Ok(result);
    }
}
