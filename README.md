# Birr Collect

An agent that collects what customers owe a small Ethiopian supplier. It turns
invoices into tracked debts, reminds customers on Telegram in Amharic, English
or Latin-letter Amharic, understands their answers, matches the money that
arrives and tells the owner what to expect.

Code decides money and timing. The model only reads messages and words replies,
and its text is checked against the ledger before it is sent.

[Watch the demo](demo/birr-collect-demo.mp4) (94 seconds, AI voice-over, long
waits cut) or see the [screenshots](demo). Real Gemini; test phones stand in for
Telegram, and the payments are simulated.

## Run it on this computer

Needs Postgres programs (`initdb`), [uv](https://docs.astral.sh/uv/), Node and
Rust. No account or key: every outside service has a local stand-in.

    (cd backend && uv sync)
    (cd web && npm ci)
    cargo build --release --manifest-path tools/finco-bridge/Cargo.toml
    tools/dev.sh --fresh

Open http://localhost:5173 and sign in with `local-owner-token`. "Test phones"
stands in for Telegram and can move the agent's clock. Without `--fresh`,
`tools/dev.sh` keeps the data from last time. The private database lives in
`.local/`; `tools/dev-db.sh stop` stops it.

The demo, from invoice photo to paid, against that server on fresh data:

    cd backend && uv run python -m birr.demo          # waits before each scene
    cd backend && uv run python -m birr.demo --auto

## Checks

    cd backend
    uv run pytest -q -n 8              # starts its own throwaway Postgres
    uv run python -m birr.reply_suite  # 40 labelled replies, with the model .env selects
    uv run python -m birr.simulate     # v1 against v2 reminders
    cd .. && tools/finco-rows.sh --check   # matching suite against Finco's own parser

`.github/workflows/ci.yml` runs the same.

## Real services

Copy `.env.example` to `.env` and fill in only what you want to switch on. Each
one is independent. `.env` is git-ignored.

| Service | Set | Where it comes from |
|---|---|---|
| Gemini | `LLM=gemini`, `GEMINI_API_KEY` | Google AI Studio |
| Telegram | `MESSENGER=telegram`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` | @BotFather |
| Gmail, Calendar | `MAILER=gmail`, `CALENDAR=google`, `GOOGLE_*`, `GMAIL_SENDER` | an OAuth client in Google Cloud |
| Supabase | `DATABASE_URL`, as the role `birr_app` | the project's connection string |

**Telegram without a public address.** Start with
`tools/dev.sh --fresh --real-telegram`, which prints a `/start` code for the
owner and each customer, then in a second terminal
`cd backend && uv run python -m birr.telegram_poll`. A person joins by sending
the bot their code. The demo script itself needs `MESSENGER=fake`.

**Finco.** `db/finco/birr_collect_webhook.sql` goes into *Finco's* Supabase
project. It signs each parsed bank or telebirr message of one user and posts it
to `/ingest/finco`. Read its header first: it needs this service's public URL,
that user's id, and `FINCO_WEBHOOK_SECRET` stored in Vault. The same user id
goes in `businesses.finco_user_id`.

**Deployed.** With `APP_ENV` other than `local`, the service refuses to start
until every secret in `.env.example` is set, and the local-only routes are off.
Something must call `POST /tasks/tick` regularly.

## Where things are

| Path | What |
|---|---|
| `db/migrations` | Schema, balances, row-level security, append-only audit |
| `backend/birr/ledger.py`, `payments.py`, `matcher.py` | Money in, and whose it is |
| `backend/birr/agent.py`, `tools.py`, `messages.py`, `prompts/` | The model loop, its ten tools and the outbound check |
| `backend/birr/tick.py`, `ladder.py`, `promises.py`, `risk.py`, `forecast.py` | Everything on a schedule |
| `backend/birr/providers` | Payment gateway, Telegram, Gmail, Calendar |
| `web` | The owner's web app |

## Limits

- The gateway is a sandbox: no real money moves through pay links.
- The stand-in model follows rules written alongside the 40-reply suite, so its
  score says nothing about Gemini. `gemini-flash-lite-latest` read 40 of 40 on
  22 Dec 2026; run the suite again after changing the model or the prompt.
- The stand-in cannot read real photos; the demo photo carries its text with it.
- The simulation compares ladders under assumed behaviour, not real shops.
- Bank and telebirr SMS carry no invoice code, so matching relies on name,
  account and amount. When unsure it asks the owner.
- Dates are Gregorian. A bare "on the 15th" is asked about, not guessed.
- Finco messages older than 30 days are ignored.
