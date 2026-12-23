"""Writes matching.json: SMS in the exact wording of Finco's recorded fixtures,
with invented people, against seeded invoices. Run after editing, then
`tools/finco-rows.sh` to parse it with Finco."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

EAT = timezone(timedelta(hours=3))
CUSTOMERS = [
    {"name": "Abebe Kebede Store", "contact": "Abebe Kebede", "phone": "0911223245", "invoices": [[4200, "2026-12-20"]]},
    {"name": "Selam Mini Market", "contact": "ሰላማዊት ኃይሌ", "phone": "0911448470", "invoices": [[10000, "2026-12-21"], [2500, "2026-12-28"]]},
    # Same first two names: only the grandfather's name tells them apart.
    {"name": "Dawit Tadesse Bekele", "contact": None, "phone": "0922112771", "invoices": [[6000, "2026-12-19"]]},
    {"name": "Dawit Tadesse Girma", "contact": None, "phone": "0922119999", "invoices": [[6000, "2026-12-22"]]},
    # One letter apart.
    {"name": "Bekele Haile", "contact": None, "phone": "0933000001", "invoices": [[1500, "2026-12-15"]]},
    # Equal amounts.
    {"name": "Hana Suk", "contact": "Hana Bekele", "phone": "0933553414", "invoices": [[3000, "2026-12-18"]]},
    {"name": "Meskel Cafe", "contact": "Yohannes Girma", "phone": "0944116612", "invoices": [[3000, "2026-12-20"]],
     "known": [["name", "Mahlet Kebede Tesfaye"], ["account_last4", "0366"]]},
    {"name": "Tigist Corner", "contact": "ትዕግስት አለሙ", "phone": None, "invoices": [[20000, "2026-12-24"]], "promise": [8000, "2026-12-22"]},
]
OWN = [{"name": "Mulugeta Assefa"}]


def birr(x):
    return f"{x:,.2f}"


def telebirr(name, last4, amount, ref, extra=""):
    return "127", (f"Dear Mulugeta\nYou have received ETB {birr(amount)} from {name}(2519****{last4}){extra}  on 21/12/2026 09:30:12. Your transaction number is {ref}. "
                   "Your current E-Money Account balance is ETB 90,665.16.\nThank you for using telebirr\nEthio telecom")


def telebirr_bank(bank, amount, ref):
    return "127", (f"Dear Mulugeta,\nYou have received  ETB {birr(amount)} by transaction number {ref} on 2026-12-21 09:30:12 from {bank} to your telebirr Account 251911000111 - "
                   "Mulugeta Assefa Worku. Your current balance is ETB 93,000.00.\nThank you for using telebirr\nEthio telecom")


def cbe(name, last4, amount):
    return "CBE", (f"Dear Mulugeta Assefa Worku You have received ETB {birr(amount)} from account 1********{last4} ({name}) to your account 1********4321. Your current balance is "
                   "ETB25,132.86. Thanks for Banking with CBE. https://mbreciept.cbe.com.et/v2-eeeeeeeeeeeeeeeeeeee  for feedback: https://forms.gle/xxxxxxxxxxxxxxxxx")


def cbe_plain(amount):
    return "CBE", (f"Dear Mr Mulugeta your Account 1********4321 has been credited with ETB {amount:.2f}. Your Current Balance is ETB 44763.03. Thank you for Banking with CBE! "
                   "for Reciept https://apps.cbe.com.et:100/BranchReceipt/FT262861BBBB&00004321")


def zemen(amount):
    return "Zemen Bank", (f"Dear Customer,\nBirr {amount} Miscellaneous- deposit has been made to A/c No 131xxxxxxxx5678 on 21-Dec-2026 . The A/c Available Bal.is Birr 62173.17 and the "
                          "transaction Branch is Meskel Flower Banking Center (MFBC).\nThank you for banking with Zemen Bank")


# (what it shows, sms, whose money it really is or None, what must happen)
CASES = [
    ("name and amount", telebirr("Abebe Kebede", "3245", 4200, "DLL1AAAAA1"), "Abebe Kebede Store", "auto"),
    ("name in small letters, three names", telebirr("abebe kebede alemu", "3245", 4200, "DLL1AAAAA2"), "Abebe Kebede Store", "auto"),
    ("name and phone, part of the amount", telebirr("Abebe Kebede", "3245", 1000, "DLL1AAAAA3"), "Abebe Kebede Store", "auto"),
    ("name fits, but neither number nor amount does", telebirr("Abebe Kebede", "7777", 999, "DLL1AAAAA4"), None, "ask"),
    ("Ge'ez name in our books, Latin on the SMS", telebirr("Selamawit Haile", "8470", 10000, "DLL1AAAAA5"), "Selam Mini Market", "auto"),
    ("same, with an extra id after the number", telebirr("Selamawit Haile", "8470", 2500, "DLL1AAAAA6", " 100409"), "Selam Mini Market", "auto"),
    ("Ge'ez name with unwritten vowels, amount of a promise", cbe("Tigist Alemu Desta", "5512", 8000), "Tigist Corner", "auto"),
    ("everything owed at once", telebirr("Selamawit Haile", "1212", 12500, "DLL1AAAAA7"), "Selam Mini Market", "auto"),
    ("look-alikes: the full name tells", cbe("Dawit Tadesse Bekele", "4410", 6000), "Dawit Tadesse Bekele", "auto"),
    ("look-alikes: two names only", telebirr("Dawit Tadesse", "5550", 6000, "DLL1AAAAA8"), "Dawit Tadesse Girma", "ask"),
    ("look-alikes: two names, but a known phone", telebirr("Dawit Tadesse", "9999", 6000, "DLL1AAAAA9"), "Dawit Tadesse Girma", "auto"),
    ("one letter off is another person", telebirr("Bekela Haile", "6060", 1500, "DLL1BBBBB1"), None, "ask"),
    ("a different father's name", telebirr("Bekele Hailu", "6061", 1500, "DLL1BBBBB2"), None, "ask"),
    ("two invoices of 3,000, stranger's name", telebirr("Samuel Worku", "1111", 3000, "DLL1BBBBB3"), "Hana Suk", "ask"),
    ("two invoices of 3,000, name known", telebirr("Hana Bekele", "3414", 3000, "DLL1BBBBB4"), "Hana Suk", "auto"),
    ("payer learned from an earlier answer", cbe("Mahlet Kebede Tesfaye", "0366", 3000), "Meskel Cafe", "auto"),
    ("known digits, somebody else's name", cbe("Solomon Tsegaye Abate", "0366", 3000), None, "ask"),
    ("known telebirr digits on a bank account", cbe("Rahel Mesfin Tola", "3414", 3000), None, "ask"),
    ("only an amount, from a bank", telebirr_bank("Zemen Bank", 4200, "DLL1BBBBB5"), "Abebe Kebede Store", "ask"),
    ("only an amount, no payer at all", cbe_plain(4200), "Abebe Kebede Store", "ask"),
    ("branch deposit", zemen(20000), "Tigist Corner", "ask"),
    ("nothing fits", telebirr("Lidya Solomon", "2020", 77, "DLL1BBBBB6"), None, "ask"),
    ("the owner's own money", telebirr("Mulugeta Assefa", "4321", 4200, "DLL1BBBBB7"), None, "own"),
    ("a refund from a merchant", ("127", "Dear Mulugeta\nYou have received ETB 3,000.00 from Binary Technologies PLC - short code 500458 on 21/12/2026 09:30:12. Your transaction number is "
                                  "DLL1BBBBB8. Your current E-Money Account balance is ETB 2,686.06.To download your payment information please click this link: "
                                  "https://transactioninfo.ethiotelecom.et/receipt/DLL1BBBBB8"), None, "ask"),
    ("money going out", ("127", "Dear Mulugeta\nYou have transferred ETB 4,200.00 to Abebe Kebede (2519****3245) on 21/12/2026 09:30:12. Your transaction number is DLL1BBBBB9. The service fee "
                         "is  ETB 0.87 and  15% VAT on the service fee is ETB 0.13. Your current E-Money Account  balance is ETB 2,791.06.\nThank you for using telebirr\nEthio telecom"), None, "dropped"),
    ("a loan paid out", ("127", "Dear Mulugeta\nYour credit request with 31500001 contract number is successful. The credit amount is ETB 4,200.00 and facilitation fee ETB 20.00."), None, "dropped"),
]

if __name__ == "__main__":
    at = datetime(2026, 12, 21, 9, 30, 20, tzinfo=EAT)
    out = {"note": "Made by make_matching.py. Wording from Finco's fixtures; every person is invented.", "customers": CUSTOMERS, "own_accounts": OWN,
           "cases": [{"name": n, "sender": s, "body": b, "received_at": at.isoformat(), "truth": truth, "expect": e} for n, (s, b), truth, e in CASES]}
    (Path(__file__).parent / "matching.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
