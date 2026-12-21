"""Settings from the environment (.env locally). Nothing secret has a usable
default outside APP_ENV=local, and every provider defaults to a fake."""

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]

LOCAL_SECRETS = {
    "gateway_webhook_secret": "local-gateway-secret",
    "finco_webhook_secret": "local-finco-secret",
    "telegram_webhook_secret": "local-telegram-secret",
    "tasks_secret": "local-tasks-secret",
    "owner_api_token": "local-owner-token",
}


@dataclass
class Settings:
    app_env: str = "local"
    database_url: str = f"postgresql://birr_app@/birr?host={ROOT}/.local/run&port=5439"
    public_url: str = "http://localhost:8000"
    web_url: str = "http://localhost:5173"
    # fake | gemini
    llm: str = "fake"
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-flash-latest"
    # fake | telegram
    messenger: str = "fake"
    telegram_bot_token: str = field(default="", repr=False)
    telegram_bot_username: str = "birr_collect_bot"
    # fake | gmail / google
    mailer: str = "fake"
    calendar: str = "fake"
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    google_refresh_token: str = field(default="", repr=False)
    gmail_sender: str = ""
    # sandbox is the only one built
    payment_provider: str = "sandbox"
    gateway_webhook_secret: str = field(default="", repr=False)
    finco_webhook_secret: str = field(default="", repr=False)
    telegram_webhook_secret: str = field(default="", repr=False)
    tasks_secret: str = field(default="", repr=False)
    owner_api_token: str = field(default="", repr=False)

    @property
    def local(self) -> bool:
        return self.app_env == "local"

    def __post_init__(self):
        for name, dev in LOCAL_SECRETS.items():
            value = getattr(self, name)
            if self.local:
                setattr(self, name, value or dev)
            elif not value or value == dev or len(value) < 24:
                raise RuntimeError(f"{name.upper()} must be set to a long random value outside local")
        if self.app_env not in ("local", "staging", "production"):
            raise RuntimeError(f"unknown APP_ENV {self.app_env!r}")
        needs = {
            ("llm", "gemini"): ["gemini_api_key"],
            ("messenger", "telegram"): ["telegram_bot_token"],
            ("mailer", "gmail"): ["google_client_id", "google_client_secret", "google_refresh_token", "gmail_sender"],
            ("calendar", "google"): ["google_client_id", "google_client_secret", "google_refresh_token"],
        }
        allowed = {"llm": {"fake", "gemini"}, "messenger": {"fake", "telegram"}, "mailer": {"fake", "gmail"},
                   "calendar": {"fake", "google"}, "payment_provider": {"sandbox"}}
        for name, values in allowed.items():
            if getattr(self, name) not in values:
                raise RuntimeError(f"{name.upper()} must be one of {sorted(values)}")
        for (name, value), keys in needs.items():
            missing = [k.upper() for k in keys if not getattr(self, k)]
            if getattr(self, name) == value and missing:
                raise RuntimeError(f"{name.upper()}={value} needs {', '.join(missing)}")

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env")
        given = {f.name: os.environ[f.name.upper()] for f in fields(cls) if os.environ.get(f.name.upper())}
        return cls(**given)
