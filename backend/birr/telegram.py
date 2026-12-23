"""Telegram updates → the owner's or a customer's side."""

import logging

from . import agent, messages, outbox, owner
from .audit import Run

log = logging.getLogger("birr.telegram")
MAX_FILE = 10_000_000


def handle(app, update: dict) -> str:
    """Handle one update once, however often Telegram repeats it."""
    with app.db.tx() as c:
        if not c.run("insert into telegram_updates (update_id) values (%s) on conflict do nothing", int(update["update_id"])):
            return "duplicate"
    if q := update.get("callback_query"):
        chat = q["message"]["chat"]["id"]
        with app.db.tx() as c:
            business = c.val("select route_owner_chat(%s)", chat)
        # Only the owner's chat may press buttons; a forwarded one does nothing.
        if business is None:
            return "ignored"
        toast = owner.on_button(app, business, q.get("data") or "")
        try:
            app.messenger.answer_callback(q["id"], toast)
        except Exception as e:
            log.warning("toast not shown: %s", e)
        return "button"
    m = update.get("message")
    if not m or m["chat"].get("type", "private") != "private":
        return "ignored"
    chat, text = m["chat"]["id"], m.get("text") or m.get("caption") or ""
    if text.startswith("/start ") and (out := _connect(app, chat, text.split(maxsplit=1)[1].strip())):
        return out
    with app.db.tx() as c:
        business = c.val("select route_owner_chat(%s)", chat)
        customer = None if business else c.one("select * from route_customer_chat(%s)", chat)
    if business:
        if text.startswith("/start "):  # an invite they tried themselves, or their own used code: not for the model
            app.messenger.send(chat, "This chat is already connected as the owner. An invite link is for your customer: "
                                     "forward it to them, or open it in their Telegram account.")
            return "owner"
        attachment = _file(app, m)
        if attachment == "unsupported":
            app.messenger.send(chat, "Please send a photo or a PDF under 10 MB.")
            return "owner"
        owner.on_message(app, business, text, attachment)
        return "owner"
    if customer:
        if text.strip() in ("/start", "") or text.startswith("/start "):
            return "ignored"
        agent.on_customer_message(app, customer["business_id"], customer["customer_id"], text)
        return "customer"
    app.messenger.send(chat, "Please open this bot with the link your supplier sent you.")
    return "unknown chat"


def _file(app, m: dict):
    if m.get("photo"):
        return app.messenger.download(m["photo"][-1]["file_id"]), "image/jpeg"
    if d := m.get("document"):
        mime = d.get("mime_type") or ""
        if (mime == "application/pdf" or mime.startswith("image/")) and d.get("file_size", 0) <= MAX_FILE:
            return app.messenger.download(d["file_id"]), mime
        return "unsupported"
    return None


def _connect(app, chat: int, code: str) -> str | None:
    """/start <code>: ties this chat to the owner or to one customer."""
    with app.db.tx() as c:
        business = c.val("select route_owner_code(%s)", code)
        customer = c.one("select * from route_link_code(%s)", code)
        taken = c.val("select route_owner_chat(%s)", chat) or c.one("select * from route_customer_chat(%s)", chat)
    if business:
        with app.db.tx(business) as c:
            # One use: the code can't hand the business to a second chat.
            if not c.run("update businesses set owner_chat_id = %s, owner_link_code = replace(gen_random_uuid()::text, '-', '') where id = %s and owner_chat_id is null", chat, business):
                return "ignored"
            outbox.to_owner(app, c, "You're connected. " + owner.HELP)
        outbox.flush(app, business)
        return "owner connected"
    if customer and not taken:
        with app.db.tx(customer["business_id"]) as c:
            u = c.one("select u.*, b.name as business from customers u join businesses b on b.id = u.business_id where u.id = %s", customer["customer_id"])
            if u["telegram_chat_id"]:
                return "ignored"
            c.run("update customers set telegram_chat_id = %s where id = %s", chat, u["id"])
            hello = messages.text("started", u["language"], name=u["contact_name"] or u["name"], business=u["business"])
            outbox.to_customer(app, c, u["id"], hello + "\n" + messages.text("stop_hint", u["language"]), kind="welcome")
            Run("customer_message").log(c, "connect_telegram", {}, {"ok": True}, customer_id=u["id"])
        outbox.flush(app, customer["business_id"])
        return "customer connected"
    return None
