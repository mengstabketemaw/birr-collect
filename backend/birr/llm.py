"""The model decides which tool and which words. `fake` is a rule-based stand-in
that needs no key; `gemini` is Gemini Flash with function calling."""

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

import httpx

from . import nlu

PROMPT_VERSION = "v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text()


@dataclass
class Call:
    name: str
    args: dict


@dataclass
class Decision:
    calls: list[Call] = field(default_factory=list)
    text: str | None = None
    raw: dict | None = None  # the model's own turn, sent back to it next time


class LLM(Protocol):
    version: str

    def decide(self, context: dict, tools: list[dict], turns: list[tuple[Decision, list[dict]]],
               attachment: tuple[bytes, str] | None = None) -> Decision:
        """`turns` are the earlier decisions of this run with their tool results."""


def make_llm(s) -> LLM:
    return GeminiLLM(s.gemini_api_key, s.gemini_model) if s.llm == "gemini" else FakeLLM()


class FakeLLM:
    version = "fake-v1"

    def decide(self, context, tools, turns, attachment=None) -> Decision:
        if turns:
            return Decision()  # the fixed wording answers
        event = context["event"]
        return getattr(self, "_" + event["type"])(event, context, attachment)

    def _customer_message(self, e, ctx, _):
        text, today = e["text"], date.fromisoformat(ctx["today"])
        items = ctx["open_items"]
        focus = next((i for i in items if i["code"] in _codes(text)), None) or next((i for i in items if i["code"] == ctx.get("focus")), None) or (items[0] if items else None)
        r = nlu.read_reply(text, focus["invoice_balance"] if focus else 0, today)
        calls = [Call("classify_reply", {"intent": r["intent"], "language": r["language"]})]
        if focus:
            code = {"invoice_code": focus["code"]}
            if r["intent"] == "promise":
                calls.append(Call("record_promise", {**code, "date_text": text, "amount_text": text}))
            elif r["intent"] == "plan_request":
                calls.append(Call("propose_payment_plan", {**code, "parts": []}))
            elif r["intent"] == "dispute":
                calls.append(Call("flag_dispute", {**code, "reason": text[:300]}))
        return Decision(calls)

    def _reminder_due(self, e, ctx, _):
        return Decision([Call("send_reminder", {"invoice_code": e["code"]})])

    def _owner_message(self, e, ctx, attachment):
        text = e.get("text") or ""
        if attachment:
            text = (_embedded_text(attachment[0]) + "\n" + text).strip()
        s = nlu.normalize(text)
        codes = _codes(text)
        if codes and re.search(r"discount|waive|write ?off|ቅናሽ|kinash", s):
            return Decision([Call("waive_or_discount", {"invoice_code": codes[0], "amount_text": text, "reason": text[:200]})])
        if codes and re.search(r"remind|አስታውስ|astawis", s):
            return Decision([Call("send_reminder", {"invoice_code": codes[0]})])
        if codes and re.search(r"\blink\b|ሊንክ", s):
            return Decision([Call("create_payment_link", {"invoice_code": codes[0]})])
        # Labelled lines from a paper invoice, or "Abebe Kebede 5,000 due Friday"
        labelled = {k.lower(): v.strip() for k, v in re.findall(r"(?im)^\s*(customer|amount|total|due|items?)\s*:\s*(.+)$", text)}
        if labelled:
            return Decision([Call("extract_invoice", {"customer_name": labelled.get("customer", ""), "amount_text": labelled.get("total") or labelled.get("amount", ""),
                                                      "due_date_text": labelled.get("due", ""), "description": labelled.get("items") or labelled.get("item", "")})])
        if m := re.match(r"\s*(?P<who>[^\d,]+?)[\s,]+(?P<amount>[\d,.]+\s?k?)\s*(?:birr|ብር)?\s*,?\s*(?:due|by|until|እስከ|eske)\s+(?P<due>.+)$", text, re.I):
            return Decision([Call("extract_invoice", {"customer_name": m["who"], "amount_text": m["amount"], "due_date_text": m["due"], "description": ""})])
        return Decision()


def _codes(text: str) -> list[str]:
    return [f"BC-{n}" for n in re.findall(r"\bBC-?(\d+)\b", text, re.I)]


def _embedded_text(data: bytes) -> str:
    """The fake can't see. Demo pictures carry their words in a PNG text chunk named 'invoice'."""
    m = re.search(rb"iTXtinvoice\x00\x00\x00\x00\x00(.*?)....(?:IDAT|IEND|iTXt|tEXt)", data, re.S)
    if not m:
        return ""
    return m[1][:-4].decode("utf-8", "ignore") if len(m[1]) > 4 else ""


class GeminiLLM:
    def __init__(self, key: str, model: str):
        self.version = f"{PROMPT_VERSION}/{model}"
        self._url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        self._http = httpx.Client(timeout=30, headers={"x-goog-api-key": key})

    def decide(self, context, tools, turns, attachment=None) -> Decision:
        parts: list[dict] = [{"text": json.dumps(context, ensure_ascii=False, default=str)}]
        if attachment:
            parts.append({"inline_data": {"mime_type": attachment[1], "data": base64.b64encode(attachment[0]).decode()}})
        contents = [{"role": "user", "parts": parts}]
        for decision, results in turns:
            contents.append(decision.raw)
            contents.append({"role": "user", "parts": [
                {"functionResponse": {"name": c.name, "response": r}} for c, r in zip(decision.calls, results)]})
        body = {"system_instruction": {"parts": [{"text": PROMPT}]}, "contents": contents,
                "tools": [{"functionDeclarations": tools}], "generationConfig": {"temperature": 0}}
        r = self._http.post(self._url, json=body)
        r.raise_for_status()
        candidate = (r.json().get("candidates") or [{}])[0]
        content = candidate.get("content") or {}
        got = content.get("parts") or []
        calls = [Call(p["functionCall"]["name"], p["functionCall"].get("args") or {}) for p in got if "functionCall" in p]
        text = "".join(p["text"] for p in got if "text" in p and not p.get("thought")).strip()
        return Decision(calls, text or None, content if got else {"role": "model", "parts": [{"text": ""}]})


def reader_for(llm: LLM):
    """Adapts a model to the reply suite: what would be recorded for this reply?"""
    from .tools import declarations, read_parts, read_promise

    def read(text: str, balance: int, today: date) -> dict:
        ctx = {"event": {"type": "customer_message", "text": text}, "today": today.isoformat(), "weekday": f"{today:%A}",
               "customer": {"name": "Test shop"}, "focus": "BC-1001", "recent": [], "promises": [],
               "open_items": [{"code": "BC-1001", "balance": balance, "invoice_balance": balance, "due": today.isoformat()}]}
        d = llm.decide(ctx, declarations("customer_message"), [])
        # Some models classify first and act in the next turn.
        calls = list(d.calls)
        if calls and all(c.name == "classify_reply" for c in calls) and calls[0].args.get("intent") in ("promise", "plan_request", "dispute"):
            calls += llm.decide(ctx, declarations("customer_message"), [(d, [{"ok": True}] * len(calls))]).calls
        by_name = {c.name: c.args for c in calls}
        seen = by_name.get("classify_reply", {})
        out = {"intent": "stop" if nlu.is_stop(text) else seen.get("intent"), "language": nlu.language_of(text)}
        if p := by_name.get("record_promise"):
            amount, day = read_promise(p, text, balance, today)
            out["date"], out["amount"] = day, balance if amount is None else amount
        if p := by_name.get("propose_payment_plan"):
            out["parts"] = read_parts(p, text, balance, today)
        return out
    return read
