"""Telegram: the public bot anyone can open.

Hosted:  with TELEGRAM_BOT_TOKEN set, the web app registers /telegram/webhook with Telegram by itself.
Laptop:  python -m books.telegram     (asks Telegram for new messages; no public address needed)
"""
from __future__ import annotations

import logging
import sys
import threading
import time

import httpx

from .chat import Desk, NO_MEDIA, chunks

log = logging.getLogger("books.telegram")


class Telegram:
    """The few Bot API calls this bot needs."""

    def __init__(self, token: str):
        self._api = f"https://api.telegram.org/bot{token}/"
        self._files = f"https://api.telegram.org/file/bot{token}/"
        self._http = httpx.Client(timeout=70)

    def call(self, method: str, files=None, **params) -> dict:
        try:
            if files:
                response = self._http.post(self._api + method, data=params, files=files)
            else:
                response = self._http.post(self._api + method, json=params)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(f"Telegram {method} failed: {type(exc).__name__}") from None   # never echo the URL: it holds the token
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} refused: {data.get('description', '')}")
        return data.get("result")

    def send_text(self, chat_id, text: str) -> None:
        for chunk in chunks(text, 4000):
            self.call("sendMessage", chat_id=chat_id, text=chunk, link_preview_options={"is_disabled": True})

    def send_pdf(self, chat_id, name: str, data: bytes, caption: str = "") -> None:
        self.call("sendDocument", files={"document": (name, data, "application/pdf")}, chat_id=str(chat_id), caption=caption)

    def typing(self, chat_id, action: str = "typing") -> None:
        try:
            self.call("sendChatAction", chat_id=chat_id, action=action)
        except RuntimeError:
            pass

    def download(self, file_id: str) -> bytes:
        path = self.call("getFile", file_id=file_id)["file_path"]
        try:
            response = self._http.get(self._files + path)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Telegram file download failed: {type(exc).__name__}") from None
        return response.content


class TelegramChannel:
    def __init__(self, desk: Desk, telegram: Telegram, allowed: set[str] | None = None, secret: str = ""):
        self.desk, self.telegram, self.allowed, self.secret = desk, telegram, allowed or set(), secret
        self._seen: list[int] = []
        self._locks: dict = {}                    # one per chat: its messages are answered in the order they came
        self._guard = threading.Lock()

    def handle(self, update: dict) -> None:
        update_id = update.get("update_id")
        if update_id in self._seen:
            return
        self._seen = (self._seen + [update_id])[-200:]
        message = update.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id is None:
            return
        try:
            with self._one_at_a_time(chat_id):      # a follow-up sent quickly must wait for the answer it builds on
                self._respond(chat_id, message)
        except Exception:
            log.exception("failed to handle a message")
            try:
                self.telegram.send_text(chat_id, "Sorry, something went wrong on my side. Please try that again.")
            except RuntimeError:
                pass

    def _one_at_a_time(self, chat_id) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(chat_id, threading.Lock())

    def _respond(self, chat_id, message: dict) -> None:
        if self.allowed and str(chat_id) not in self.allowed:
            return self.telegram.send_text(chat_id, f"This assistant is private to {self.desk.books.company}'s finance team.")
        text, audio = message.get("text") or "", None
        voice = message.get("voice") or message.get("audio")
        if voice:
            if voice.get("file_size", 0) > 15_000_000:
                return self.telegram.send_text(chat_id, "That voice note is too long for me. Please keep it under a couple of minutes.")
            audio = self.telegram.download(voice["file_id"])
        elif not text.strip():
            return self.telegram.send_text(chat_id, NO_MEDIA)

        self.telegram.typing(chat_id)
        out = self.desk.reply(str(chat_id), text, audio, (voice or {}).get("mime_type") or "audio/ogg")
        self.telegram.send_text(chat_id, out.within(8000))         # two messages at most; what is cut is in the PDF
        if out.pdf:
            self.telegram.typing(chat_id, "upload_document")
            self.telegram.send_pdf(chat_id, out.pdf_name, out.pdf, "Full details")

    def use_webhook(self, public_url: str) -> None:
        self.telegram.call("setWebhook", url=public_url + "/telegram/webhook", secret_token=self.secret, allowed_updates=["message"])
        self._menu()
        log.info("Telegram webhook set")

    def hosted_at(self) -> str:
        """The webhook address Telegram currently calls, or '' if the bot is not connected to a hosted app."""
        return (self.telegram.call("getWebhookInfo") or {}).get("url", "")

    def _menu(self) -> None:
        try:
            self.telegram.call("setMyCommands", commands=[
                {"command": "start", "description": "What I can do"},
                {"command": "help", "description": "Example questions"},
                {"command": "pdf", "description": "The last answer as a PDF"},
                {"command": "reset", "description": "Start a fresh conversation"}])
        except RuntimeError as exc:
            log.warning("%s", exc)

    def poll(self) -> None:
        self.telegram.call("deleteWebhook")
        self._menu()
        log.info("polling Telegram; press Ctrl+C to stop")
        offset = 0
        while True:
            try:
                updates = self.telegram.call("getUpdates", offset=offset, timeout=50, allowed_updates=["message"])
            except RuntimeError as exc:
                if "Conflict" in str(exc):          # Telegram hands each message to one listener only
                    log.warning("Another copy of this bot is running (another terminal, or the hosted app). The two take each "
                                "other's messages, so replies come late or twice. Stop one of them.")
                else:
                    log.warning("%s; retrying in 5 s", exc)
                time.sleep(5)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                self.handle(update)


if __name__ == "__main__":
    from .agent import Agent
    from .bot import set_up_logging
    from .clean import load_books
    from .config import Settings

    set_up_logging()
    config = Settings.load()
    if not (config.telegram_token and config.gemini_api_key):
        sys.exit("Missing in .env: TELEGRAM_BOT_TOKEN and GEMINI_API_KEY are both needed.")
    channel = TelegramChannel(Desk(Agent(load_books(), config.llm(), worded=config.worded_replies), slash=True), Telegram(config.telegram_token), config.allowed_chats)
    if channel.hosted_at() and "--take-over" not in sys.argv:
        # Telegram delivers to one place only. Polling here would cut the hosted app off until it restarts.
        sys.exit("This bot is connected to the hosted app. Run with --take-over to answer from this laptop instead.")
    channel.poll()
