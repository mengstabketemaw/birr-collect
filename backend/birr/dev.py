"""Local only, fake Telegram only: play both the owner and the customers from the browser."""

from datetime import datetime
from itertools import count
from time import time

from fastapi import FastAPI
from pydantic import BaseModel

from . import telegram
from .demo_photo import invoice_png
from . import tick as ticks

_ids = count(int(time() * 1000))


class Say(BaseModel):
    chat_id: int
    text: str | None = None
    button: str | None = None
    photo: list[str] | None = None  # the words on a pretend photo


class SetClock(BaseModel):
    now: datetime | None = None


def dev_routes(api: FastAPI, app) -> None:
    @api.get("/dev/state")
    def state():
        with app.db.tx() as c:
            b = c.val("select all_businesses() limit 1")
        if b is None:
            return {"chats": [], "now": app.clock.now()}
        with app.db.tx(b) as c:
            chats = [{"chat_id": r["owner_chat_id"], "name": f"{r['owner_name']} (owner)"} for r in c.q("select owner_chat_id, owner_name from businesses")]
            chats += [{"chat_id": r["telegram_chat_id"], "name": r["name"]} for r in c.q("select telegram_chat_id, name from customers where telegram_chat_id is not null order by name")]
            log = c.q("""select m.id, coalesce(u.telegram_chat_id, b.owner_chat_id) as chat_id, m.direction, m.text, m.buttons, m.created_at, m.status
                         from interactions m join businesses b on b.id = m.business_id left join customers u on u.id = m.customer_id
                         where m.channel = 'telegram' and m.status in ('sent','received') order by m.created_at desc, m.sent_at desc limit 200""")
        return {"chats": chats, "messages": log[::-1], "now": app.clock.now()}

    @api.post("/dev/say")
    def say(x: Say):
        update: dict = {"update_id": next(_ids)}
        if x.button:
            update["callback_query"] = {"id": "dev", "data": x.button, "message": {"chat": {"id": x.chat_id}}}
        else:
            update["message"] = {"chat": {"id": x.chat_id, "type": "private"}, "text": x.text or ""}
            if x.photo:
                app.messenger.files["dev"] = (invoice_png(x.photo), "image/png")
                update["message"]["photo"] = [{"file_id": "dev"}]
        return {"result": telegram.handle(app, update)}

    @api.post("/dev/clock")
    def clock(x: SetClock):
        app.clock.set(x.now)
        return {"now": app.clock.now()}

    @api.post("/dev/tick")
    def tick():
        return ticks.tick(app)
