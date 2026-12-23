"""The demo, against a running local server (tools/dev.sh) on fresh seed data:

    python -m birr.demo            pauses before each scene, for recording
    python -m birr.demo --auto     runs straight through

Everything goes in through the same doors as in production: Telegram updates,
the sandbox gateway's signed webhook, and Finco's signed webhook with rows
made by Finco's own parser.
"""

import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from .clock import ADDIS
from .config import ROOT, Settings
from .money import fmt
from .providers.payments import sign
from .seed import FINCO_USER, OWNER_CHAT

SHOP = 1001  # Selam Mini Market
BRIDGE = ROOT / "tools/finco-bridge/target/release/finco-bridge"


def telebirr(name: str, last4: str, birr: str, ref: str, when: datetime) -> dict:
    body = (f"Dear Mulugeta\nYou have received ETB {birr} from {name}(2519****{last4})  on {when:%d/%m/%Y %H:%M:%S}. Your transaction number is {ref}. "
            "Your current E-Money Account balance is ETB 90,665.16.\nThank you for using telebirr\nEthio telecom")
    return {"sender": "127", "body": body, "received_at": when.isoformat()}


def parse_with_finco(sms: dict) -> dict:
    out = subprocess.run([str(BRIDGE)], input=json.dumps([sms]), capture_output=True, text=True, check=True).stdout
    return json.loads(out)[0]["row"]


class Demo:
    def __init__(self, http, settings: Settings, *, pause=lambda title: None, parse=parse_with_finco, say=print):
        self.http, self.s, self.pause, self.parse, self.print = http, settings, pause, parse, say
        self.seen: set[str] = set()

    def scene(self, title: str):
        self.pause(title)
        self.print(f"\n━━ {title}")

    def post(self, path: str, **kw):
        r = self.http.post(path, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{path}: {r.status_code} {r.text}")
        return r

    def state(self) -> dict:
        return self.http.get("/dev/state").json()

    def show(self) -> list[dict]:
        """Print what is new on both phones."""
        names = {c["chat_id"]: c["name"] for c in self.state()["chats"]}
        new = [m for m in self.state()["messages"] if m["id"] not in self.seen]
        for m in new:
            self.seen.add(m["id"])
            who = names[m["chat_id"]]
            self.print(f"  {who + ' writes' if m['direction'] == 'in' else 'to ' + who}: " + m["text"].replace("\n", "\n      "))
            for row in m["buttons"] or []:
                self.print("      " + "  ".join(f"[{label}]" for label, _ in row))
        return new

    def say(self, chat: int, text: str = "", **kw):
        self.post("/dev/say", json={"chat_id": chat, "text": text, **kw})
        return self.show()

    def tap(self, label: str):
        for m in reversed(self.state()["messages"]):
            for row in m["buttons"] or []:
                for text, data in row:
                    if m["chat_id"] == OWNER_CHAT and label in text:
                        self.print(f"  (owner taps {text})")
                        self.post("/dev/say", json={"chat_id": OWNER_CHAT, "button": data})
                        return self.show()
        raise SystemExit(f"no button {label!r}")

    def clock(self, when: datetime):
        self.post("/dev/clock", json={"now": when.isoformat()})

    def tick(self):
        self.post("/dev/tick")
        return self.show()

    def sms(self, sms: dict) -> str:
        row = {**self.parse(sms), "user_id": str(FINCO_USER)}
        body = json.dumps({"type": "INSERT", "table": "messages", "record": row}).encode()
        r = self.post("/ingest/finco", content=body, headers={"content-type": "application/json", "x-birr-signature": sign(self.s.finco_webhook_secret, body)})
        self.print(f"  (SMS → Finco's parser → signed webhook: {r.json()['result']})")
        self.show()
        return r.json()["result"]

    def run(self, today: date) -> None:
        at = lambda d, h: datetime(d.year, d.month, d.day, h, tzinfo=ADDIS)  # noqa: E731
        later = today + timedelta(days=7)
        self.clock(at(today, 9))
        self.seen = {m["id"] for m in self.state()["messages"]}

        self.scene("1. The owner photographs a paper invoice")
        self.say(OWNER_CHAT, photo=["Customer: Selam Mini Market", "Items: 40 crates soft drinks", "Total: 10,000 birr", f"Due: {today:%d/%m/%Y}"])
        code = re.search(r"BC-\d+", self.tap("Confirm")[-1]["text"])[0]

        self.scene("2. It is due today: the reminder goes out with a pay link")
        self.tick()

        self.scene("3. The customer answers in Amharic: half now, the rest next week")
        self.say(SHOP, "ግማሹን አሁን ቀሪውን በሚቀጥለው ሳምንት እከፍላለሁ")
        offer = next(m for m in self.tap("Approve") if m["chat_id"] == SHOP)

        self.scene("4. Installment 1 through the sandbox gateway")
        link = re.search(r"/pay/\w+", offer["text"])[0]
        page = self.http.get(link, follow_redirects=False).headers["location"]
        self.post(re.search(r"/sandbox/pay/\w+", page)[0], data={"callback": "yes"})
        self.show()

        self.scene("5. A week later, installment 2 comes as a plain telebirr transfer")
        self.clock(at(later, 10))
        result = self.sms(telebirr("Selamawit Haile", "8470", "5,000.00", "DLS1DEMO01", at(later, 10)))
        if result != "applied":
            raise SystemExit("installment 2 was not matched")

        self.scene("6. 3,000 birr from a stranger fits two invoices: the owner decides, once")
        self.clock(at(later, 11))
        self.sms(telebirr("Samuel Worku", "1111", "3,000.00", "DLS1DEMO02", at(later, 11)))
        self.tap("Meskel Cafe")

        self.scene("7. The dashboard")
        d = self.http.get("/api/dashboard", headers={"Authorization": f"Bearer {self.s.owner_api_token}"}).json()
        self.print(f"  Owed: {fmt(d['outstanding'])} birr. Came in this week: {fmt(d['metrics']['collected_7d'])} birr.")
        for r in d["risk"]:
            self.print(f"  {r['name']:26} {r['risk_band']:7} {r['risk_score']:3}  {' · '.join(r['risk_reasons'])}")
        self.print("  Next four weeks, at least / expected: " + "   ".join(f"{fmt(w['low'] // 100 * 100)} / {fmt(w['expected'] // 100 * 100)}" for w in d["forecast"]))
        paid = next(i for i in self.http.get("/api/invoices", headers={"Authorization": f"Bearer {self.s.owner_api_token}"}).json() if i["code"] == code)
        if paid["status"] != "paid":
            raise SystemExit(f"{code} should be paid")
        self.print(f"\n{code} went from photo to paid. Open {self.s.web_url} to look around.")


def main() -> None:
    s = Settings.from_env()
    if not s.local or s.messenger != "fake":
        raise SystemExit("the demo script needs APP_ENV=local and MESSENGER=fake")
    if not Path(BRIDGE).exists():
        raise SystemExit("build the bridge first: cargo build --release --manifest-path tools/finco-bridge/Cargo.toml")
    auto = "--auto" in sys.argv
    pause = (lambda title: None) if auto else (lambda title: input(f"\n[Enter] {title} "))
    with httpx.Client(base_url=s.public_url, timeout=30) as http:
        Demo(http, s, pause=pause).run(datetime.now(ADDIS).date())


if __name__ == "__main__":
    main()
