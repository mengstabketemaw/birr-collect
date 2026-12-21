"""Real Telegram without a public address: python -m birr.telegram_poll

Asks Telegram for updates and runs the scheduler once a minute. For local use
with MESSENGER=telegram; a deployed service uses the webhook instead.
"""

import logging
import time

from . import telegram
from .app import App
from .config import Settings
from .tick import tick


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # httpx logs full URLs, and Telegram's hold the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = Settings.from_env()
    if s.messenger != "telegram":
        raise SystemExit("set MESSENGER=telegram and TELEGRAM_BOT_TOKEN in .env first")
    app, offset, last = App.build(s), 0, 0.0
    print("listening; Ctrl-C stops")
    while True:
        try:
            for u in app.messenger.updates(offset):
                offset = u["update_id"] + 1
                telegram.handle(app, u)
        except RuntimeError as e:
            logging.warning("%s", e)
            time.sleep(3)
        except Exception:
            logging.exception("an update failed")
        if time.time() - last > 60:
            last = time.time()
            tick(app)


if __name__ == "__main__":
    main()
