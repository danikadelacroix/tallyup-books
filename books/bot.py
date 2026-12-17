"""The web app that the chat channels call.

Run it:  python -m books.bot        (or: uvicorn books.bot:app --host 0.0.0.0 --port $PORT when hosted)

  POST /telegram/webhook     Telegram delivers every message to the bot here
  GET  /health               200 when the books tie out and a channel is running, 503 with the reason when not
  POST /whatsapp/webhook     only with the optional WhatsApp channel: Twilio delivers messages here
  GET  /files/<key>/<name>   only with WhatsApp: a PDF linked from a reply
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, Request, Response

from .agent import Agent
from .chat import Desk
from .checks import failed, run_checks
from .clean import load_books
from .config import Settings
from .telegram import Telegram, TelegramChannel
from .whatsapp import Twilio, WhatsApp

log = logging.getLogger("books.bot")
whatsapp: WhatsApp | None = None
telegram: TelegramChannel | None = None
not_ready: list[str] = []          # why the app is not answering, for /health


def set_up_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)      # httpx logs full URLs, which can hold a bot token
    logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global whatsapp, telegram
    set_up_logging()
    settings = Settings.load()
    not_ready.clear()
    books = load_books()
    broken = failed(run_checks(books))         # the same tie-outs the doctor runs: totals against the sheet, payouts against the bank
    for check in broken:
        log.error("tie-out check failed: %s (%s)", check.name, check.detail)
    if broken:
        not_ready.append(f"{len(broken)} tie-out check(s) on the books failed: " + "; ".join(c.name for c in broken))
        log.error("The books do not tie out, so no channel is started: a wrong figure is worse than no answer")
    elif not settings.gemini_api_key:
        not_ready.append("GEMINI_API_KEY is missing")
        log.warning("GEMINI_API_KEY is missing; nothing is started")
    else:
        agent = Agent(books, settings.llm(), worded=settings.worded_replies)
        if settings.twilio_account_sid and settings.twilio_auth_token:
            twilio = Twilio(settings.twilio_account_sid, settings.twilio_auth_token, settings.twilio_whatsapp_number)
            # With a webhook the public address is known from each call; when polling it must be set for PDFs to work.
            whatsapp = WhatsApp(agent, twilio, settings.allowed_chats, settings.public_url, files=None if settings.whatsapp_poll else True)
            if settings.whatsapp_poll:                      # for a Twilio number that has no webhook setting
                threading.Thread(target=whatsapp.poll, daemon=True).start()
            else:
                log.info("WhatsApp is on; Twilio should call %s/whatsapp/webhook", settings.public_url or "<this app's public address>")
        if settings.telegram_token:
            telegram = TelegramChannel(Desk(agent, slash=True), Telegram(settings.telegram_token), settings.allowed_chats, settings.webhook_secret)
            if settings.public_url:
                try:
                    telegram.use_webhook(settings.public_url)
                except RuntimeError as exc:
                    log.warning("%s", exc)
        if not (whatsapp or telegram):
            not_ready.append("no chat channel is set up: TELEGRAM_BOT_TOKEN is missing")
            log.warning("No channel is set up: fill TELEGRAM_BOT_TOKEN in .env")
        if settings.public_url.startswith("https://"):
            threading.Thread(target=_keep_awake, args=(settings.public_url,), daemon=True).start()
    yield


def _keep_awake(address: str, every: int = 600) -> None:
    """A free host puts the app to sleep after 15 quiet minutes and takes about a minute to wake, which is a long
    wait for the first question of the day. So the app calls its own address every 10 minutes."""
    while True:
        time.sleep(every)
        try:
            httpx.get(address + "/health", timeout=20)
        except httpx.HTTPError:
            pass


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.api_route("/", methods=["GET", "HEAD"])
@app.api_route("/health", methods=["GET", "HEAD"])
def health(response: Response) -> dict:
    """Ready means: the books passed their tie-out checks at startup and a chat channel is running."""
    ok = bool(whatsapp or telegram)
    status = {"ok": ok, "whatsapp": whatsapp is not None, "telegram": telegram is not None}
    if not ok:
        response.status_code = 503
        status["why"] = list(not_ready) or ["no chat channel is running"]
    return status


@app.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request, background: BackgroundTasks) -> Response:
    if whatsapp is None:
        return Response(status_code=404)
    # Twilio sends a plain form. Blank values are kept because they are part of what Twilio signs.
    form = dict(parse_qsl((await request.body()).decode("utf-8", "replace"), keep_blank_values=True))
    here = _address(request)
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    asked = [base + path for base in dict.fromkeys([whatsapp.public_url, here]) if base]
    signature = request.headers.get("x-twilio-signature", "")
    if not any(whatsapp.twilio.genuine(url, form, signature) for url in asked):
        log.warning("refused a WhatsApp webhook call: the Twilio signature did not match (Auth Token or webhook address is off)")
        return Response(status_code=403)
    background.add_task(whatsapp.handle, form, here)      # answer Twilio at once (it waits 15 seconds), do the work after
    return Response(status_code=204)                      # empty: the reply is sent through Twilio's API, not from here


def _address(request: Request) -> str:
    """This app's public address as the caller used it. Behind a host's proxy that is in the forwarded headers."""
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{scheme}://{host}"


@app.api_route("/files/{key}/{name}", methods=["GET", "HEAD"])
def file(key: str, name: str) -> Response:
    found = whatsapp.shelf.get(key) if whatsapp else None
    if not found or found[0] != name:
        return Response(status_code=404)
    return Response(content=found[1], media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{found[0]}"'})


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request, background: BackgroundTasks,
                           x_telegram_bot_api_secret_token: str | None = Header(default=None)) -> Response:
    if telegram is None or not telegram.secret or x_telegram_bot_api_secret_token != telegram.secret:
        return Response(status_code=403)
    background.add_task(telegram.handle, await request.json())
    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8000")), log_level="warning")
