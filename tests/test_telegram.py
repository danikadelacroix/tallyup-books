"""The Telegram channel, with a fake Telegram and a scripted model."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from books import bot, chat
from books.agent import Agent
from books.chat import Desk
from books.llm import Choice, ScriptedLLM
from books.telegram import TelegramChannel

ZOMATO_OCT = ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"})
GOOD = "Zomato paid ₹23,00,066.65 into the bank in October 2026."


class FakeTelegram:
    def __init__(self, webhook=""):
        self.sent, self.pdfs, self.calls, self.webhook = [], [], [], webhook

    def call(self, method, **params):
        self.calls.append((method, params))
        return {"url": self.webhook} if method == "getWebhookInfo" else True

    def send_text(self, chat_id, text):
        self.sent.append((chat_id, text))

    def send_pdf(self, chat_id, name, data, caption=""):
        self.pdfs.append((chat_id, name, data))

    def typing(self, chat_id, action="typing"):
        pass

    def download(self, file_id):
        return b"voice-bytes"


@pytest.fixture(autouse=True)
def log_file(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "LOG_FILE", tmp_path / "questions.jsonl")


def channel(books, choices=None, texts=None, heard="", allowed=()):
    agent = Agent(books, ScriptedLLM(choices, texts, heard), today=dt.date(2026, 12, 15), worded=True)
    return TelegramChannel(Desk(agent, slash=True), FakeTelegram(), set(allowed), "secret")


def message(text=None, update_id=1, chat=7, **extra):
    return {"update_id": update_id, "message": {"chat": {"id": chat}, **({"text": text} if text else {}), **extra}}


def test_text_question_gets_the_whole_answer(books):
    t = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    t.handle(message("How much did Zomato pay us in October?"))
    assert t.telegram.sent[0][0] == 7 and t.telegram.sent[0][1].startswith(GOOD) and "Data notes: " in t.telegram.sent[0][1]


def test_long_answer_sends_the_pdf_as_a_file(books):
    t = channel(books, [Choice([("vendor_payables", {})])], ["You owe 41 vendors ₹42,11,215.50."])
    t.handle(message("Which vendors haven't we paid?"))
    chat_id, name, data = t.telegram.pdfs[0]
    assert name == "vendor-bills-unpaid-as-of-30-nov-2026.pdf" and data[:5] == b"%PDF-"


def test_voice_note_is_transcribed_then_answered(books):
    t = channel(books, [Choice([ZOMATO_OCT])], [GOOD], heard="How much did Zomato pay us in October?")
    t.handle(message(voice={"file_id": "abc", "mime_type": "audio/ogg", "file_size": 20000}))
    assert t.telegram.sent[0][1].startswith('Heard: "How much did Zomato pay us in October?"')


def test_the_same_update_is_answered_once_and_strangers_are_turned_away(books):
    t = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    t.handle(message("How much did Zomato pay us in October?", update_id=5))
    t.handle(message("How much did Zomato pay us in October?", update_id=5))
    assert len(t.telegram.sent) == 1
    private = channel(books, allowed=["99"])
    private.handle(message("Which outlet did best last month?", chat=7))
    assert "private" in private.telegram.sent[0][1]


def test_photo_or_sticker_gets_a_hint(books):
    t = channel(books)
    t.handle(message(photo=[{"file_id": "x"}]))
    assert "typed questions and voice notes" in t.telegram.sent[0][1]


def test_webhook_needs_the_secret(books, monkeypatch):
    t = channel(books)
    with TestClient(bot.app) as client:
        assert client.post("/telegram/webhook", json=message("/start")).status_code == 403          # Telegram is off
        monkeypatch.setattr(bot, "telegram", t)
        assert client.post("/telegram/webhook", json=message("/start"), headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 403
        ok = client.post("/telegram/webhook", json=message("/start"), headers={"X-Telegram-Bot-Api-Secret-Token": "secret"})
        assert ok.status_code == 200 and len(t.telegram.sent) == 1


def test_going_live_registers_the_webhook_with_its_secret_and_the_command_menu(books):
    t = channel(books)
    t.use_webhook("https://books.example")
    (first, params), (second, menu) = t.telegram.calls
    assert first == "setWebhook" and params["url"] == "https://books.example/telegram/webhook" and params["secret_token"] == "secret"
    assert second == "setMyCommands" and [c["command"] for c in menu["commands"]] == ["start", "help", "pdf", "reset"]


def test_a_laptop_can_see_that_the_bot_is_already_hosted(books):
    assert channel(books).hosted_at() == ""
    hosted = channel(books)
    hosted.telegram.webhook = "https://books.example/telegram/webhook"
    assert hosted.hosted_at() == "https://books.example/telegram/webhook"


def test_pdf_command_sends_the_last_answer_as_a_file(books):
    t = channel(books, [Choice([ZOMATO_OCT])], [GOOD])
    t.handle(message("How much did Zomato pay us in October?", update_id=1))
    t.handle(message("/pdf", update_id=2))
    assert t.telegram.pdfs[0][1].startswith("zomato") and t.telegram.pdfs[0][2][:5] == b"%PDF-"


def test_the_app_runs_on_telegram_alone(books, monkeypatch):
    """Only the Gemini key and the bot token are set: Telegram is on, WhatsApp is off, nothing else is needed."""
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(bot, "telegram", None)
    monkeypatch.setattr(bot, "whatsapp", None)
    with TestClient(bot.app) as client:
        assert client.get("/health").json() == {"ok": True, "whatsapp": False, "telegram": True}
        assert bot.telegram.secret and bot.telegram.desk.slash
        assert client.post("/whatsapp/webhook", data={"Body": "hi"}).status_code == 404
        assert client.post("/telegram/webhook", json=message("/start")).status_code == 403          # no secret header


def test_telegram_shows_commands_it_can_tap(books):
    t = channel(books)
    t.handle(message("/start"))
    assert "/help for more examples" in t.telegram.sent[0][1] and "/pdf" in t.telegram.sent[0][1] and "/reset" in t.telegram.sent[0][1]


def test_a_runaway_reply_is_two_messages_at_most(books):
    """One enormous answer must not turn into hundreds of Telegram messages."""
    from books.agent import Reply
    from books.chat import Out, chunks
    huge = Out("x", answer=Reply(text="word " * 40_000, body="word " * 40_000))
    assert len(huge.within(8000)) <= 8000 and len(chunks(huge.within(8000), 4000)) <= 3


def test_health_says_not_ready_when_nothing_is_running(monkeypatch):
    """No key and no bot token: the app is up but cannot answer, and the health check must not say it can."""
    for name in ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(bot, "telegram", None)
    monkeypatch.setattr(bot, "whatsapp", None)
    with TestClient(bot.app) as client:
        reply = client.get("/health")
        assert reply.status_code == 503 and reply.json() == {"ok": False, "whatsapp": False, "telegram": False, "why": ["GEMINI_API_KEY is missing"]}


def test_the_app_does_not_answer_from_books_that_fail_their_checks(monkeypatch):
    from books.checks import Check
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(bot, "telegram", None)
    monkeypatch.setattr(bot, "whatsapp", None)
    monkeypatch.setattr(bot, "run_checks", lambda books: [Check("Summary sales by outlet", False, "off by ₹10")])
    with TestClient(bot.app) as client:
        reply = client.get("/health")
        assert reply.status_code == 503 and bot.telegram is None and "Summary sales by outlet" in reply.json()["why"][0]
        assert client.post("/telegram/webhook", json=message("/start")).status_code == 403


def test_two_quick_messages_in_one_chat_are_answered_one_after_the_other(books):
    """Telegram delivers each message on its own thread. A follow-up must not be answered before the question it builds on is remembered."""
    import threading, time
    t = channel(books)
    running, most = [], []

    def slow(chat_id, message):
        running.append(1)
        most.append(len(running))
        time.sleep(0.05)
        running.pop()
    t._respond = slow
    threads = [threading.Thread(target=t.handle, args=(message("hi", update_id=n),)) for n in range(1, 5)]
    [th.start() for th in threads]
    [th.join() for th in threads]
    assert len(most) == 4 and max(most) == 1


def test_text_typed_into_a_money_column_is_noticed_not_zeroed_quietly(books, tmp_path):
    import openpyxl
    from books.checks import failed, run_checks
    from books.clean import DATA_FILE, load_books
    assert not [n for n in books.notes if n.tab == "Amounts"] and not failed(run_checks(books))       # the sheet as given is clean
    wb = openpyxl.load_workbook(DATA_FILE, data_only=True)
    sheet = wb["Daily sales"]
    header = [c.value for c in sheet[1]]
    sheet.cell(row=2, column=header.index(next(h for h in header if h and "Gross" in str(h))) + 1).value = "12,000 approx"
    wb.save(tmp_path / "typo.xlsx")
    broken = load_books(tmp_path / "typo.xlsx")
    assert [n.count for n in broken.notes if n.tab == "Amounts"] == [1]
    assert "Every amount in the sheet is a number" in [c.name for c in failed(run_checks(broken))]
