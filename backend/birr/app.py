"""Everything the service is wired to. Tests build one with fakes."""

from dataclasses import dataclass
from typing import Any

from .clock import Clock
from .config import Settings
from .db import Database
from .llm import make_llm
from .providers.channels import (FakeCalendar, FakeMailer, FakeMessenger, GmailMailer, GoogleCalendar,
                                 TelegramMessenger)
from .providers.payments import SandboxProvider


@dataclass
class App:
    settings: Settings
    db: Database
    clock: Clock
    messenger: Any
    mailer: Any
    calendar: Any
    payments: Any
    llm: Any

    @classmethod
    def build(cls, s: Settings, clock: Clock | None = None) -> "App":
        clock = clock or Clock()
        db = Database(s.database_url, clock=clock)
        google = (s.google_client_id, s.google_client_secret, s.google_refresh_token)
        return cls(
            settings=s, db=db, clock=clock,
            messenger=TelegramMessenger(s.telegram_bot_token) if s.messenger == "telegram" else FakeMessenger(),
            mailer=GmailMailer(*google, sender=s.gmail_sender) if s.mailer == "gmail" else FakeMailer(),
            calendar=GoogleCalendar(*google) if s.calendar == "google" else FakeCalendar(),
            payments=SandboxProvider(db, s.gateway_webhook_secret, s.public_url),
            llm=make_llm(s),
        )
