"""Check the set-up before going live:  python -m books.doctor

Loads the workbook, runs the tie-out checks, then says hello to Gemini, Telegram and Twilio with the keys in .env.
It prints what works and what does not. It never prints a key.
"""
from __future__ import annotations

import sys

from .checks import run_checks
from .clean import load_books
from .config import Settings
from .llm import LLMError


def main() -> int:
    problems = 0
    books = load_books()
    checks = run_checks(books)
    failed = [c.name for c in checks if not c.ok]
    print(f"Workbook: {books.company}, {books.start.date()} to {books.end.date()}; {len(checks) - len(failed)} of {len(checks)} tie-out checks pass")
    problems += len(failed)
    for name in failed:
        print(f"  FAILED: {name}")

    settings = Settings.load()
    if not settings.gemini_api_key:
        print("Gemini: GEMINI_API_KEY is empty in .env")
        problems += 1
    else:
        llm = settings.llm()
        for model in list(llm.models):
            llm.models = [model]
            try:
                said = llm.write("Reply with the single word: ready", "Are you there?")
                print(f"Gemini: {model} answered ({said[:20]!r})")
            except LLMError as exc:
                print(f"Gemini: {model} did not answer: {str(exc)[:150]}")
        llm.models = settings.gemini_models

    if not settings.telegram_token:
        print("Telegram: TELEGRAM_BOT_TOKEN is empty in .env")
        problems += 1
    else:
        from .telegram import Telegram
        try:
            bot = Telegram(settings.telegram_token)
            me, hook = bot.call("getMe"), bot.call("getWebhookInfo") or {}
            print(f"Telegram: bot @{me.get('username')} is reachable at https://t.me/{me.get('username')}; "
                  + ("it is connected to the hosted app" if hook.get("url") else "not hosted yet (answer from this laptop with `python -m books.telegram`)"))
        except RuntimeError as exc:
            print(f"Telegram: {exc}")
            problems += 1
    if not (settings.twilio_account_sid and settings.twilio_auth_token):
        print("WhatsApp: off (optional second channel; the TWILIO_ lines in .env are empty)")
    else:
        from .whatsapp import Twilio, TwilioError
        try:
            twilio = Twilio(settings.twilio_account_sid, settings.twilio_auth_token)
            account = twilio.account()
            received, sent = twilio.used()
            print(f"WhatsApp: Twilio account is {account.get('status')} ({account.get('type')}); replies go out from "
                  f"{settings.twilio_whatsapp_number or 'the number the message was sent to'}")
            print(f"          WhatsApp messages on this account so far: {received} received, {sent} sent")
            print(f"          Twilio's webhook for incoming messages: {settings.public_url or '<public address of this app>'}/whatsapp/webhook (POST)")
            print("          No webhook setting? Run `python -m books.whatsapp` and the app fetches the messages itself.")
        except TwilioError as exc:
            print(f"WhatsApp: {exc}")
            problems += 1

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
