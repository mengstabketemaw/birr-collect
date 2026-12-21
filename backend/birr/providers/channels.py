"""Telegram, Gmail and Google Calendar, each with a fake that only remembers."""

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.message import EmailMessage

import httpx


@dataclass
class Sent:
    to: str
    text: str
    buttons: list | None = None
    subject: str | None = None


@dataclass
class FakeMessenger:
    """Buttons are rows of [label, callback_data]."""
    sent: list[Sent] = field(default_factory=list)
    files: dict[str, tuple[bytes, str]] = field(default_factory=dict)

    def send(self, chat_id: int, text: str, buttons: list | None = None) -> None:
        self.sent.append(Sent(str(chat_id), text, buttons))

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        pass

    def download(self, file_id: str) -> bytes:
        return self.files[file_id][0]


class TelegramMessenger:
    def __init__(self, token: str):
        self._base, self._files = f"https://api.telegram.org/bot{token}", f"https://api.telegram.org/file/bot{token}"
        self._http = httpx.Client(timeout=40)

    def _call(self, method: str, **params) -> dict:
        try:
            r = self._http.post(f"{self._base}/{method}", json=params)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            # The URL holds the token, so the original error must not reach a log.
            raise RuntimeError(f"telegram {method}: {type(e).__name__}") from None
        if not data.get("ok"):
            raise RuntimeError(f"telegram {method}: {data.get('description')}")
        return data["result"]

    def send(self, chat_id: int, text: str, buttons: list | None = None) -> None:
        extra = {}
        if buttons:
            extra["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
        self._call("sendMessage", chat_id=chat_id, text=text, **extra)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self._call("answerCallbackQuery", callback_query_id=callback_id, text=text)

    def updates(self, offset: int) -> list[dict]:
        return self._call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])

    def download(self, file_id: str) -> bytes:
        path = self._call("getFile", file_id=file_id)["file_path"]
        try:
            r = self._http.get(f"{self._files}/{path}")
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"telegram download: {type(e).__name__}") from None
        return r.content


@dataclass
class FakeMailer:
    sent: list[Sent] = field(default_factory=list)

    def send(self, to: str, subject: str, text: str) -> None:
        self.sent.append(Sent(to, text, subject=subject))


@dataclass
class FakeCalendar:
    events: list[dict] = field(default_factory=list)

    def add(self, title: str, when: datetime, details: str = "") -> None:
        self.events.append({"title": title, "when": when, "details": details})


class _Google:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str):
        self._creds = {"client_id": client_id, "client_secret": client_secret, "refresh_token": refresh_token}
        self._http = httpx.Client(timeout=20)

    def _post(self, url: str, body: dict) -> None:
        t = self._http.post("https://oauth2.googleapis.com/token", data={**self._creds, "grant_type": "refresh_token"})
        t.raise_for_status()
        r = self._http.post(url, json=body, headers={"Authorization": f"Bearer {t.json()['access_token']}"})
        r.raise_for_status()


class GmailMailer(_Google):
    def __init__(self, *creds: str, sender: str):
        super().__init__(*creds)
        self.sender = sender

    def send(self, to: str, subject: str, text: str) -> None:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.sender, to, subject
        m.set_content(text)
        self._post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                   {"raw": base64.urlsafe_b64encode(m.as_bytes()).decode()})


class GoogleCalendar(_Google):
    def add(self, title: str, when: datetime, details: str = "") -> None:
        self._post("https://www.googleapis.com/calendar/v3/calendars/primary/events",
                   {"summary": title, "description": details, "start": {"dateTime": when.isoformat()},
                    "end": {"dateTime": (when + timedelta(minutes=30)).isoformat()}})
