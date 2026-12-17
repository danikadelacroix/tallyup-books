"""The WhatsApp channel: a fake Twilio for the conversation, and Twilio's own library to sign test webhooks."""
import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from books import bot, chat
from books.agent import Agent
from books.config import Settings, whatsapp_number
from books.llm import Choice, ScriptedLLM
from books.whatsapp import LIMIT, ROOM, Shelf, Twilio, TwilioError, WhatsApp

ZOMATO_OCT = ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"})
GOOD = "Zomato paid ₹23,00,066.65 into the bank in October 2026."
ME, SANDBOX = "whatsapp:+919800000000", "whatsapp:+14155238886"
TOKEN = "test-auth-token"
MEDIA = "https://api.twilio.com/2010-04-01/Accounts/ACtest/Messages/MM1/Media/ME1"


class FakeTwilio:
    def __init__(self, refuse_files_with=""):
        self.texts, self.files, self.fetched, self.refuse = [], [], [], refuse_files_with
        self._validator = RequestValidator(TOKEN)

    def genuine(self, url, form, signature):
        return bool(signature) and self._validator.validate(url, form, signature)

    def send_text(self, to, text, sender=""):
        self.texts.append((to, text, sender))

    def send_file(self, to, url, sender=""):
        if self.refuse:
            raise TwilioError("Twilio refused", self.refuse)
        self.files.append((to, url, sender))

    def download(self, url):
        self.fetched.append(url)
        return b"ogg-bytes"


@pytest.fixture(autouse=True)
def log_file(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "LOG_FILE", tmp_path / "questions.jsonl")


def channel(books, choices=None, texts=None, heard="", allowed=(), twilio=None, public_url="https://books.example", files=None):
    agent = Agent(books, ScriptedLLM(choices, texts, heard), today=dt.date(2026, 12, 15), worded=True)
    return WhatsApp(agent, twilio or FakeTwilio(), set(allowed), public_url, files)


def form(body="", sid="SM1", **extra):
    return {"MessageSid": sid, "AccountSid": "ACtest", "From": ME, "To": SANDBOX, "Body": body, "NumMedia": "0", **extra}


def test_a_question_is_answered_from_the_sandbox_number_in_one_message(books):
    w = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    w.handle(form("How much did Zomato pay us in October?"))
    (to, text, sender), = w.twilio.texts
    assert (to, sender) == (ME, SANDBOX) and text.startswith(GOOD) and len(text) <= ROOM < LIMIT
    assert "From: " in text and w.twilio.files == []


def test_every_reply_is_exactly_one_whatsapp_message(books):
    """No model at all (basic mode gives the longest replies): each sample question is one message that fits."""
    for question in chat.EXAMPLES + chat.MORE_EXAMPLES:
        w = channel(books)
        w.handle(form(question))
        assert len(w.twilio.texts) == 1 and w.twilio.files == [], question
        assert len(w.twilio.texts[0][1]) <= ROOM, question


def test_long_list_carries_a_link_to_its_pdf_in_the_same_message(books):
    w = channel(books, [Choice([("vendor_payables", {})])], ["You owe 41 vendors ₹42,11,215.50."])
    w.handle(form("Which vendors haven't we paid?"))
    (to, text, sender), = w.twilio.texts
    assert w.twilio.files == [] and len(text) <= ROOM
    assert text.startswith("You owe 41 vendors ₹42,11,215.50.") and "From: Purchase invoices" in text
    link = text.splitlines()[-1].removeprefix("Full details (PDF): ")
    assert link.startswith("https://books.example/files/") and link.endswith("/vendor-bills-unpaid-as-of-30-nov-2026.pdf")
    name, data = w.shelf.get(link.split("/")[-2])
    assert name == "vendor-bills-unpaid-as-of-30-nov-2026.pdf" and data[:5] == b"%PDF-"


def test_asking_for_the_pdf_sends_the_file_alone(books):
    w = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    w.handle(form("How much did Zomato pay us in October?", sid="SM1"))
    w.handle(form("pdf", sid="SM2"))
    assert len(w.twilio.texts) == 1                              # only the first answer was text
    (to, url, sender), = w.twilio.files
    assert url.startswith("https://books.example/files/") and url.endswith(".pdf") and sender == SANDBOX


def test_if_the_file_cannot_be_attached_its_link_is_sent_instead(books):
    w = channel(books, [Choice([ZOMATO_OCT])], [GOOD], twilio=FakeTwilio(refuse_files_with="63019"))
    w.handle(form("How much did Zomato pay us in October?", sid="SM1"))
    w.handle(form("pdf", sid="SM2"))
    assert len(w.twilio.texts) == 2 and w.twilio.texts[1][1].startswith("The PDF is here: https://books.example/files/")


def test_without_a_public_address_there_is_no_pdf_and_no_mention_of_one(books):
    w = channel(books, public_url="")                          # fetching messages from a laptop, nothing to link to
    w.handle(form("Which vendors haven't we paid, and how much do we owe them?"))
    (to, text, sender), = w.twilio.texts
    assert "41 vendors" in text and "PDF" not in text and "/files/" not in text and w.twilio.files == []


def test_voice_note_is_fetched_from_twilio_and_answered(books):
    w = channel(books, [Choice([ZOMATO_OCT])], [GOOD], heard="How much did Zomato pay us in October?")
    w.handle(form("", NumMedia="1", MediaUrl0=MEDIA, MediaContentType0="audio/ogg"))
    assert w.twilio.fetched == [MEDIA]
    assert w.twilio.texts[0][1].startswith('Heard: "How much did Zomato pay us in October?"')


def test_a_photo_gets_a_hint_and_is_not_downloaded(books):
    w = channel(books)
    w.handle(form("", NumMedia="1", MediaUrl0=MEDIA, MediaContentType0="image/jpeg"))
    assert "typed questions and voice notes" in w.twilio.texts[0][1] and w.twilio.fetched == []


def test_the_same_message_is_answered_once(books):
    w = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    w.handle(form("How much did Zomato pay us in October?", sid="SM9"))
    w.handle(form("How much did Zomato pay us in October?", sid="SM9"))
    assert len(w.twilio.texts) == 1


def test_a_private_bot_turns_other_numbers_away(books):
    w = channel(books, allowed=["+911111111111"])
    w.handle(form("Which outlet did best last month?"))
    assert "private" in w.twilio.texts[0][1]


# ---------------------------------------------------------------- the Twilio client itself

def twilio_with(handler, **kwargs):
    slept = []
    client = Twilio("ACtest", TOKEN, SANDBOX, http=httpx.Client(transport=httpx.MockTransport(handler)), sleep=slept.append, **kwargs)
    return client, slept


def test_sending_uses_basic_auth_and_the_whatsapp_addresses():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(201, json={"sid": "SM2", "status": "queued"})

    client, _ = twilio_with(handler)
    client.send_text(ME, "Hello")
    client.send_file(ME, "https://books.example/files/k/list.pdf")
    first, second = seen
    assert str(first.url) == "https://api.twilio.com/2010-04-01/Accounts/ACtest/Messages.json"
    assert first.headers["authorization"].startswith("Basic ")
    assert dict(httpx.QueryParams(first.content.decode())) == {"From": SANDBOX, "To": ME, "Body": "Hello"}
    assert dict(httpx.QueryParams(second.content.decode())) == {"From": SANDBOX, "To": ME, "MediaUrl": "https://books.example/files/k/list.pdf"}


def test_messages_leave_at_least_three_seconds_apart():
    client, slept = twilio_with(lambda request: httpx.Response(201, json={}))
    client.send_text(ME, "one")
    client.send_text(ME, "two")
    assert len(slept) == 1 and 3 < slept[0] <= 3.2


def test_an_over_long_text_is_split_rather_than_refused():
    bodies = []
    client, _ = twilio_with(lambda request: bodies.append(httpx.QueryParams(request.content.decode())["Body"]) or httpx.Response(201, json={}), gap=0)
    client.send_text(ME, "\n".join("line " + "x" * 90 for _ in range(40)))
    assert len(bodies) == 3 and all(len(b) <= LIMIT for b in bodies)


def test_a_refusal_names_the_twilio_error_and_never_the_token():
    client, _ = twilio_with(lambda request: httpx.Response(400, json={"code": 63015, "message": "Channel Sandbox can only send messages to phone numbers that have joined the Sandbox"}))
    with pytest.raises(TwilioError) as caught:
        client.send_text(ME, "Hello")
    assert caught.value.code == "63015" and "joined the sandbox" in str(caught.value) and TOKEN not in str(caught.value)


def test_voice_notes_are_fetched_only_from_twilio_and_with_the_account_login():
    seen = []
    client, _ = twilio_with(lambda request: seen.append(request) or httpx.Response(200, content=b"ogg"))
    assert client.download(MEDIA) == b"ogg" and seen[0].headers["authorization"].startswith("Basic ")
    for elsewhere in ("https://example.com/voice.ogg", "http://api.twilio.com/x", "https://api.twilio.com.evil.example/x"):
        with pytest.raises(TwilioError):
            client.download(elsewhere)
    assert len(seen) == 1


def test_the_shelf_gives_unguessable_links_and_forgets_old_files():
    shelf = Shelf(keep=2)
    first, second, third = (shelf.put(f"{n}.pdf", b"%PDF-" + n.encode()) for n in "abc")
    assert len(first.split("/")[0]) >= 20 and first.split("/")[0] != second.split("/")[0]
    assert shelf.get(first.split("/")[0]) is None                    # only the last two are kept
    assert shelf.get(third.split("/")[0]) == ("c.pdf", b"%PDF-c") and shelf.get("made-up") is None


def test_the_sandbox_number_can_be_typed_any_way():
    assert whatsapp_number("+1 415 523 8886") == whatsapp_number("whatsapp:+14155238886") == whatsapp_number("14155238886") == SANDBOX
    assert whatsapp_number("") == ""


def test_settings_build_the_model_client():
    llm = Settings(gemini_api_key="k", gemini_models=["m1", "m2"]).llm()
    assert llm.models == ["m1", "m2"]


# ---------------------------------------------------------------- the webhook

def signed(url, fields, token=TOKEN):
    return {"X-Twilio-Signature": RequestValidator(token).compute_signature(url, fields)}


def test_webhook_takes_only_requests_twilio_signed(books, monkeypatch):
    w = channel(books, public_url="")
    hook = "http://testserver/whatsapp/webhook"
    with TestClient(bot.app) as client:                       # no keys in the test environment: nothing is started
        assert client.post("/whatsapp/webhook", data=form("hi")).status_code == 404
        monkeypatch.setattr(bot, "whatsapp", w)
        assert client.get("/health").json() == {"ok": True, "whatsapp": True, "telegram": False}
        assert client.post("/whatsapp/webhook", data=form("hi")).status_code == 403
        assert client.post("/whatsapp/webhook", data=form("hi"), headers=signed(hook, form("hi"), "another-token")).status_code == 403
        assert client.post("/whatsapp/webhook", data=form("hello"), headers=signed(hook, form("hi"))).status_code == 403     # body changed after signing
        ok = client.post("/whatsapp/webhook", data=form("hi"), headers=signed(hook, form("hi")))
        assert ok.status_code == 204 and ok.text == ""           # an empty reply: the answer goes out through Twilio's API
        assert len(w.twilio.texts) == 1 and "accounts assistant" in w.twilio.texts[0][1]


def test_webhook_behind_a_proxy_checks_the_public_address_and_serves_the_pdf_there(books, monkeypatch):
    w = channel(books, [Choice([("vendor_payables", {})])], ["You owe 41 vendors ₹42,11,215.50."], public_url="", files=True)
    fields = form("Which vendors haven't we paid?")          # the blank fields of a real message are part of the signature
    fields |= {"ProfileName": "", "SmsStatus": "received"}
    proxy = {"X-Forwarded-Proto": "https", "Host": "books-on-chat.onrender.com"}
    with TestClient(bot.app) as client:
        monkeypatch.setattr(bot, "whatsapp", w)
        ok = client.post("/whatsapp/webhook", data=fields, headers=proxy | signed("https://books-on-chat.onrender.com/whatsapp/webhook", fields))
        assert ok.status_code == 204
        link = w.twilio.texts[0][1].splitlines()[-1].removeprefix("Full details (PDF): ")
        assert link.startswith("https://books-on-chat.onrender.com/files/")
        pdf = client.get(link.replace("https://books-on-chat.onrender.com", ""))
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content[:5] == b"%PDF-"
        assert client.head(link.replace("https://books-on-chat.onrender.com", "")).status_code == 200
        assert client.get("/files/wrong-key/vendor-bills-unpaid-as-of-30-nov-2026.pdf").status_code == 404


def test_the_app_starts_whatsapp_when_the_twilio_lines_are_filled(monkeypatch):
    for name, value in {"GEMINI_API_KEY": "k", "TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": TOKEN, "TWILIO_WHATSAPP_NUMBER": "+1 415 523 8886"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(bot, "whatsapp", None)
    with TestClient(bot.app) as client:
        assert client.get("/health").json() == {"ok": True, "whatsapp": True, "telegram": False}
        assert bot.whatsapp.twilio.number == SANDBOX and bot.whatsapp.desk.files
        assert client.post("/whatsapp/webhook", data=form("hi")).status_code == 403


# ---------------------------------------------------------------- fetching messages when there is no webhook

MESSAGES = {"messages": [          # as Twilio lists them: newest first
    {"sid": "SM3", "direction": "inbound", "from": ME, "to": SANDBOX, "body": "", "num_media": "1"},
    {"sid": "SM2", "direction": "outbound-api", "from": SANDBOX, "to": ME, "body": "an earlier reply", "num_media": "0"},
    {"sid": "SM1", "direction": "inbound", "from": ME, "to": SANDBOX, "body": "hi", "num_media": "0"},
]}


def listing(request):
    if request.url.path.endswith("/Messages.json"):
        return httpx.Response(200, json=MESSAGES)
    if request.url.path.endswith("/Messages/SM3/Media.json"):
        return httpx.Response(200, json={"media_list": [{"sid": "ME1", "content_type": "audio/ogg", "uri": "/2010-04-01/Accounts/ACtest/Messages/SM3/Media/ME1.json"}]})
    return httpx.Response(404, json={"code": 20404, "message": "not found"})


def test_the_inbox_lists_what_people_sent_oldest_first_in_the_webhook_shape():
    seen = []
    client, _ = twilio_with(lambda request: seen.append(request) or listing(request))
    first, second = client.inbox()
    assert dict(seen[0].url.params) == {"To": SANDBOX, "PageSize": "20"} and seen[0].headers["authorization"].startswith("Basic ")
    assert first == {"MessageSid": "SM1", "From": ME, "To": SANDBOX, "Body": "hi", "NumMedia": "0"}
    assert client.with_media(second) == {"MessageSid": "SM3", "From": ME, "To": SANDBOX, "Body": "", "NumMedia": "1",
                                         "MediaUrl0": "https://api.twilio.com/2010-04-01/Accounts/ACtest/Messages/SM3/Media/ME1", "MediaContentType0": "audio/ogg"}
    assert client.used() == (2, 1)


class FakeInbox(FakeTwilio):
    """A Twilio whose inbox grows between two looks."""
    def __init__(self, *looks):
        super().__init__()
        self.looks = list(looks)

    def inbox(self, number="", newest=20):
        return self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]

    def with_media(self, f):
        return f


def test_polling_answers_new_messages_once_and_ignores_what_was_there_at_the_start(books):
    old, new = form("an old question", sid="SM1"), form("hi", sid="SM2")
    w = channel(books, twilio=FakeInbox([old], [old], [old, new], [old, new]), public_url="")
    w.poll(every=0, sleep=lambda seconds: None, rounds=3)
    (to, text, sender), = w.twilio.texts
    assert to == ME and "accounts assistant" in text
