//! Recorded SMS in, Finco `messages` rows out: the same parser, message id and
//! row shape a phone would sync to Supabase.
//!
//!     finco-bridge < sms.json > rows.json
//!
//! Input: [{"sender", "body", "received_at" (RFC 3339)}]. Output, in the same
//! order: {"outcome": "parsed", "row": {…}} or {"outcome": "ignored" | …}.
//! The SMS text itself is never written out.

use std::io::Read;

use chrono::{DateTime, FixedOffset};
use finco_core::store::message_id;
use finco_core::{Outcome, Parser, Sms};
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
struct Msg {
    sender: String,
    body: String,
    received_at: DateTime<FixedOffset>,
}

fn main() -> anyhow::Result<()> {
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text)?;
    let messages: Vec<Msg> = serde_json::from_str(&text)?;
    let parser = Parser::with_defaults()?;
    let mut out: Vec<Value> = Vec::new();
    for m in &messages {
        let ms = m.received_at.timestamp_millis();
        out.push(match parser.parse(&Sms { sender: &m.sender, body: &m.body, received_at: m.received_at }) {
            Outcome::Parsed(p) => json!({ "outcome": "parsed", "row": {
                "id": message_id(&m.sender, ms, &m.body),
                "received_at": ms,
                "parsed": serde_json::to_string(&p)?,
                "updated_at": ms,
                "deleted": 0,
            }}),
            Outcome::Ignored { .. } => json!({ "outcome": "ignored" }),
            Outcome::Unrecognized { reason } => json!({ "outcome": "unrecognized", "reason": reason }),
            Outcome::UnknownSender => json!({ "outcome": "unknown_sender" }),
        });
    }
    println!("{}", serde_json::to_string_pretty(&out)?);
    Ok(())
}
