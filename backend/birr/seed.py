"""Made-up demo data: python -m birr.seed <admin database url> [--real-telegram]

--real-telegram leaves everyone's chat empty: people join by sending the bot
/start and their code, which this prints.

Refuses to run on a database that already has a business.
"""

import sys
from datetime import datetime, timedelta
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .clock import ADDIS, at

FINCO_USER = UUID("11111111-1111-4111-8111-111111111111")
OWNER_CHAT = 9001

# name, contact, phone, language, chat, [(birr, issued days ago, due days ago, paid days after due or None)], [promise outcomes, days ago]
CUSTOMERS = [
    ("Selam Mini Market", "Selamawit Haile", "0911448470", "am", 1001, [(8200, 80, 60, 0), (6400, 55, 40, -1), (7100, 35, 20, 1)], [("kept", 40)]),
    ("Abebe Kebede Store", "Abebe Kebede", "0911223245", "am-latn", 1002, [(5600, 85, 70, 3), (5200, 50, 35, 5), (6000, 12, -3, None)], [("kept", 32), ("partly_kept", 60)]),
    ("Bole Fresh Restaurant", "Dawit Tadesse", "0922112771", "en", 1003, [(12000, 88, 74, 12), (9000, 60, 45, 16), (15000, 40, 12, None), (4000, 9, -5, None)], [("broken", 9), ("broken", 20)]),
    ("Hana Suk", "Hana Bekele", "0933553414", "am", 1004, [(3000, 70, 55, 0), (3500, 40, 26, 0), (3000, 10, -4, None)], []),
    ("Meskel Cafe", "Yohannes Girma", "0944116612", "en", 1005, [(4500, 75, 61, 6), (4500, 45, 31, 8), (3000, 16, 2, None)], [("kept", 24)]),
    ("Tigist Wholesale Corner", "Tigist Alemu", "0955229083", "am", None, [(20000, 7, -7, None)], []),
]


def seed(c, now: datetime, chats: bool = True) -> UUID:
    today = now.astimezone(ADDIS).date()
    c.execute("set search_path = birr")
    if c.execute("select 1 from businesses").fetchone():
        raise SystemExit("this database already has a business; nothing was changed")
    b = c.execute("""insert into businesses (name, owner_name, owner_chat_id, finco_user_id, created_at) values ('Addis Beverage Supply', 'Mulugeta Assefa', %s, %s, %s)
                     returning id""", [OWNER_CHAT if chats else None, FINCO_USER, now]).fetchone()["id"]
    c.execute("""insert into policy (business_id, own_accounts) values (%s, '[{"name": "Mulugeta Assefa"}]')""", [b])
    n = 0
    for name, contact, phone, lang, chat, invoices, promises in CUSTOMERS:
        u = c.execute("""insert into customers (business_id, name, contact_name, phone, language, telegram_chat_id) values (%s,%s,%s,%s,%s,%s) returning id""",
                      [b, name, contact, phone, lang, chat if chats else None]).fetchone()["id"]
        first = None
        for birr, issued, due_ago, paid_after in invoices:
            due = today - timedelta(days=due_ago)
            code = f"BC-{1001 + n}"
            n += 1
            inv = c.execute("""insert into invoices (business_id, customer_id, code, amount, balance, issued_on, due_date, source, description, created_at)
                               values (%s,%s,%s,%s,%s,%s,%s,'seed','Soft drinks and water',%s) returning id""",
                            [b, u, code, birr * 100, birr * 100, today - timedelta(days=issued), due, at(today - timedelta(days=issued), 10)]).fetchone()["id"]
            first = first or inv
            if paid_after is not None:
                paid = at(due + timedelta(days=paid_after), 11)
                e = c.execute("""insert into payment_events (business_id, source, external_id, amount, payer_name, occurred_at, raw_fields, status, customer_id, created_at)
                                 values (%s,'finco',%s,%s,%s,%s,'{"seed": true}','applied',%s,%s) returning id""",
                              [b, f"seed-{code}", birr * 100, contact, paid, u, paid]).fetchone()["id"]
                c.execute("insert into allocations (business_id, payment_event_id, invoice_id, amount) values (%s,%s,%s,%s)", [b, e, inv, birr * 100])
        for status, ago in promises:
            day = today - timedelta(days=ago)
            c.execute("""insert into promises (business_id, customer_id, invoice_id, amount, promised_on, status, created_at, checked_at)
                         values (%s,%s,%s,300000,%s,%s,%s,%s)""", [b, u, first, day, status, at(day - timedelta(days=3), 12), at(day, 17)])
    c.execute("update businesses set next_invoice_no = %s where id = %s", [1001 + n, b])
    return b


def main(url: str, chats: bool = True) -> None:
    with psycopg.connect(url, row_factory=dict_row) as c:
        b = seed(c, datetime.now(ADDIS), chats)
        codes = c.execute("""select 'owner' as name, owner_link_code as code from businesses where id = %s
                             union all (select name, link_code from customers where business_id = %s order by name)""", [b, b]).fetchall()
    print(f"seeded business {b}")
    if not chats:
        print("\n".join(f"{r['name']}: /start {r['code']}" for r in codes))


if __name__ == "__main__":
    main(sys.argv[1], chats="--real-telegram" not in sys.argv)
