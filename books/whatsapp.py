"""WhatsApp, through Twilio.

In:   Twilio POSTs every WhatsApp message to /whatsapp/webhook as a signed form. A voice note arrives as a link.
      Where no webhook can be set, the same messages are fetched from Twilio every two seconds instead:
          python -m books.whatsapp
Out:  replies go back through Twilio's REST API, one message per reply. A long list carries a link to its PDF,
      served by this app; asking for "pdf" sends the file itself.

Twilio's limits this file works inside: 1,600 characters per message, one message every three seconds, and a
small message allowance on a trial account.
"""
from __future__ import annotations

import logging
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit

import httpx
from twilio.request_validator import RequestValidator

from .chat import Desk, NO_MEDIA, chunks

log = logging.getLogger("books.whatsapp")
LIMIT = 1600                  # Twilio refuses a longer message body (error 21617)
ROOM = 1500                   # what replies are fitted to, leaving a margin
GAP = 3.2                     # seconds between two messages from the sandbox number
API = "https://api.twilio.com"
HINTS = {                     # the Twilio errors worth explaining in the log
    "63015": "the recipient has not joined the sandbox, or joined more than three days ago",
    "63016": "more than 24 hours since their last message; they need to write first",
    "63038": "the trial account's limit of 50 messages in 24 hours is used up",
    "63019": "Twilio could not fetch the PDF link; check PUBLIC_URL",
}


class TwilioError(RuntimeError):
    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class Twilio:
    """The three things needed from Twilio: check a webhook is genuine, send a message, fetch a voice note."""

    def __init__(self, account_sid: str, auth_token: str, number: str = "", http: httpx.Client | None = None,
                 gap: float = GAP, sleep=time.sleep):
        self.number = number
        self._sid, self._token = account_sid, auth_token
        self._validator = RequestValidator(auth_token)
        self._http = http or httpx.Client(timeout=30)
        self._gap, self._sleep, self._last, self._lock = gap, sleep, 0.0, threading.Lock()

    def genuine(self, url: str, form: dict, signature: str) -> bool:
        """True if Twilio signed this request with our Auth Token (Twilio's own validator does the check)."""
        return bool(signature) and self._validator.validate(url, form, signature)

    def send_text(self, to: str, text: str, sender: str = "") -> None:
        for piece in chunks(text, LIMIT):
            self._send(to, sender, Body=piece)

    def send_file(self, to: str, url: str, sender: str = "") -> None:
        self._send(to, sender, MediaUrl=url)         # WhatsApp shows no caption on a document, so no Body here

    def download(self, url: str) -> bytes:
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname != urlsplit(API).hostname:
            raise TwilioError("the media link does not point at Twilio")      # never send our credentials elsewhere
        try:
            response = self._http.get(url, auth=(self._sid, self._token), follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise TwilioError(f"Twilio media download failed: {type(exc).__name__}") from None
        return response.content

    def account(self) -> dict:
        return self._get(f"/2010-04-01/Accounts/{self._sid}.json")

    def inbox(self, number: str = "", newest: int = 20) -> list[dict]:
        """The latest WhatsApp messages people sent to our number, oldest first, shaped like a webhook form."""
        listed = self._get(f"/2010-04-01/Accounts/{self._sid}/Messages.json", To=number or self.number, PageSize=newest)
        forms = []
        for m in reversed(listed.get("messages", [])):
            if m.get("direction") != "inbound":
                continue
            form = {"MessageSid": m["sid"], "From": m.get("from", ""), "To": m.get("to", ""), "Body": m.get("body") or "",
                    "NumMedia": str(m.get("num_media") or 0)}
            forms.append(form)
        return forms

    def used(self) -> tuple[int, int]:
        """WhatsApp messages on this account so far: (received, sent). A trial account has a small allowance."""
        listed = self._get(f"/2010-04-01/Accounts/{self._sid}/Messages.json", PageSize=500).get("messages", [])
        ours = [m for m in listed if str(m.get("from", "")).startswith("whatsapp:") or str(m.get("to", "")).startswith("whatsapp:")]
        received = sum(m.get("direction") == "inbound" for m in ours)
        return received, len(ours) - received

    def with_media(self, form: dict) -> dict:
        """Add the link and type of a message's first attachment, the way a webhook form carries them."""
        if int(form.get("NumMedia") or 0) > 0 and "MediaUrl0" not in form:
            items = self._get(f"/2010-04-01/Accounts/{self._sid}/Messages/{form['MessageSid']}/Media.json").get("media_list", [])
            if items:
                form |= {"MediaUrl0": API + items[0]["uri"].removesuffix(".json"), "MediaContentType0": items[0].get("content_type", "")}
        return form

    def _get(self, path: str, **params) -> dict:
        try:
            return self._json(self._http.get(API + path, params=params, auth=(self._sid, self._token)))
        except httpx.HTTPError as exc:
            raise TwilioError(f"Twilio request failed: {type(exc).__name__}") from None

    def _send(self, to: str, sender: str, **fields) -> None:
        with self._lock:                              # one message every three seconds, whoever it is for
            wait = self._last + self._gap - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            try:
                response = self._http.post(f"{API}/2010-04-01/Accounts/{self._sid}/Messages.json",
                                           auth=(self._sid, self._token), data={"From": sender or self.number, "To": to, **fields})
            except httpx.HTTPError as exc:
                raise TwilioError(f"Twilio send failed: {type(exc).__name__}") from None
            finally:
                self._last = time.monotonic()
        self._json(response)

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code >= 400:
            code = str(data.get("code", ""))
            hint = f" ({HINTS[code]})" if code in HINTS else ""
            raise TwilioError(f"Twilio refused, HTTP {response.status_code}, error {code}: {data.get('message', '')}{hint}", code)
        return data


class Shelf:
    """PDFs waiting to be fetched. Each gets a link nobody can guess, good for a few hours."""

    def __init__(self, keep: int = 40, hours: float = 6):
        self._files: dict[str, tuple[str, bytes, float]] = {}
        self._keep, self._seconds = keep, hours * 3600

    def put(self, name: str, data: bytes) -> str:
        now = time.time()
        fresh = [(k, v) for k, v in self._files.items() if now - v[2] < self._seconds]
        self._files = dict(fresh[-(self._keep - 1):])
        token = secrets.token_urlsafe(18)
        self._files[token] = (name, data, now)
        return f"{token}/{name}"

    def get(self, token: str) -> tuple[str, bytes] | None:
        found = self._files.get(token)
        if not found or time.time() - found[2] > self._seconds:
            return None
        return found[0], found[1]


class WhatsApp:
    def __init__(self, agent, twilio: Twilio, allowed: set[str] | None = None, public_url: str = "", files: bool | None = None):
        # A PDF travels as a link to this app, so without a public address there are no files.
        self.desk = Desk(agent, files=bool(public_url) if files is None else files)
        self.twilio, self.shelf = twilio, Shelf()
        self.allowed, self.public_url = allowed or set(), public_url
        self._seen: list[str] = []

    def handle(self, form: dict, base_url: str = "") -> None:
        """One inbound message. Runs after the webhook has already answered Twilio, so it may take its time."""
        sid, sender, to = form.get("MessageSid", ""), form.get("From", ""), form.get("To", "")
        if not sender or sid in self._seen:
            return
        self._seen = (self._seen + [sid])[-500:]
        try:
            self._respond(form, sender, to, self.public_url or base_url)
        except TwilioError as exc:
            log.warning("%s", exc)
        except Exception:
            log.exception("failed to handle a message")
            try:
                self.twilio.send_text(sender, "Sorry, something went wrong on my side. Please try that again.", to)
            except TwilioError:
                pass

    def _respond(self, form: dict, sender: str, to: str, base_url: str) -> None:
        if self.allowed and sender.removeprefix("whatsapp:") not in self.allowed:
            return self.twilio.send_text(sender, f"This assistant is private to {self.desk.books.company}'s finance team.", to)
        audio, kind = None, form.get("MediaContentType0", "")
        if int(form.get("NumMedia") or 0) > 0:
            if not kind.startswith("audio/"):
                return self.twilio.send_text(sender, NO_MEDIA, to)
            try:
                audio = self.twilio.download(form.get("MediaUrl0", ""))
            except TwilioError as exc:
                log.warning("%s", exc)
                return self.twilio.send_text(sender, "I couldn't open that voice note. Please try again or type the question.", to)

        # One message per reply: a trial account has a small allowance, and a second message would wait 3 seconds.
        out = self.desk.reply(sender, form.get("Body", ""), audio, kind or "audio/ogg")
        if not out.pdf:
            return self.twilio.send_text(sender, out.within(ROOM), to)
        link = f"{base_url}/files/{self.shelf.put(out.pdf_name, out.pdf)}"
        if out.only_file:                                   # they asked for the PDF itself
            try:
                return self.twilio.send_file(sender, link, to)
            except TwilioError as exc:
                if exc.code in ("63015", "63016", "63038"):   # nothing can be sent to them right now
                    raise
                log.warning("%s", exc)
                return self.twilio.send_text(sender, f"The PDF is here: {link}", to)
        line = f"Full details (PDF): {link}"
        self.twilio.send_text(sender, out.within(ROOM - len(line) - 2) + "\n\n" + line, to)

    def poll(self, every: float = 2.0, sleep=time.sleep, rounds: int | None = None) -> None:
        """Fetch new messages from Twilio instead of waiting for a webhook. Needs no public address."""
        try:
            self._seen = [form["MessageSid"] for form in self.twilio.inbox(newest=50)]      # do not answer old messages
        except TwilioError as exc:
            log.warning("%s", exc)
        log.info("checking Twilio for WhatsApp messages every %s seconds; press Ctrl+C to stop", every)
        while rounds is None or rounds > 0:
            rounds = None if rounds is None else rounds - 1
            sleep(every)
            try:
                for form in self.twilio.inbox():
                    if form["MessageSid"] not in self._seen:
                        self.handle(self.twilio.with_media(form))
            except TwilioError as exc:
                log.warning("%s; trying again", exc)


if __name__ == "__main__":
    from .agent import Agent
    from .bot import set_up_logging
    from .clean import load_books
    from .config import Settings

    set_up_logging()
    config = Settings.load()
    missing = [name for name, value in (("GEMINI_API_KEY", config.gemini_api_key), ("TWILIO_ACCOUNT_SID", config.twilio_account_sid),
                                        ("TWILIO_AUTH_TOKEN", config.twilio_auth_token), ("TWILIO_WHATSAPP_NUMBER", config.twilio_whatsapp_number)) if not value]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}")
    WhatsApp(Agent(load_books(), config.llm(), worded=config.worded_replies), Twilio(config.twilio_account_sid, config.twilio_auth_token, config.twilio_whatsapp_number),
             config.allowed_chats, config.public_url).poll()
