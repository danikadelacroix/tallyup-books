"""The part every channel shares: greetings, voice notes, the answer, the PDF and the question log."""
import datetime as dt

import pytest

from books import chat
from books.agent import Agent
from books.chat import Desk
from books.llm import Choice, ScriptedLLM

ZOMATO_OCT = ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"})
GOOD = "Zomato paid ₹23,00,066.65 into the bank in October 2026."


def desk(books, choices=None, texts=None, heard="", files=True):
    return Desk(Agent(books, ScriptedLLM(choices, texts, heard), today=dt.date(2026, 12, 15), worded=True), files)


@pytest.fixture(autouse=True)
def log_file(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "LOG_FILE", tmp_path / "questions.jsonl")
    return tmp_path / "questions.jsonl"


@pytest.mark.parametrize("hello", ["/start", "Hi", "hello!", "join silver-fox"])
def test_a_greeting_explains_what_it_is_and_how_to_use_it(books, hello):
    text = desk(books).reply("c", hello).text
    assert "accounts assistant for Namma Oota Kitchens Pvt Ltd" in text and "voice note" in text
    assert "Which outlet did best last month?" in text and "1 Sep 2026 to 30 Nov 2026" in text


def test_welcome_and_help_fit_in_one_whatsapp_message(books):
    d = desk(books)
    assert len(d.welcome()) < 1500 and len(d.help()) < 1500


def test_text_question_gets_an_answer_and_is_logged_without_the_chat_id(books, log_file):
    out = desk(books, [Choice([ZOMATO_OCT])], [GOOD]).reply("whatsapp:+919800000000", "How much did Zomato pay us in October?")
    assert out.text.startswith(GOOD) and "From: " in out.text and out.pdf is None
    logged = log_file.read_text()
    assert '"guard": "passed"' in logged and "aggregator_payouts" in logged and "9800000000" not in logged


def test_long_list_comes_with_a_pdf(books):
    out = desk(books, [Choice([("vendor_payables", {})])], ["You owe 41 vendors ₹42,11,215.50."]).reply("c", "Which vendors haven't we paid?")
    assert out.pdf_name == "vendor-bills-unpaid-as-of-30-nov-2026.pdf" and out.pdf[:5] == b"%PDF-" and len(out.pdf) > 3000


def test_voice_note_is_transcribed_then_answered(books):
    d = desk(books, [Choice([ZOMATO_OCT])], [GOOD], heard="How much did Zomato pay us in October?")
    out = d.reply("c", audio=b"ogg-bytes", audio_type="audio/ogg; codecs=opus")
    assert out.text.startswith('Heard: "How much did Zomato pay us in October?"')
    assert d.agent.llm.seen[0] == {"job": "transcribe", "mime_type": "audio/ogg", "bytes": 9}


def test_unclear_voice_note(books):
    assert "couldn't make out" in desk(books, heard="UNCLEAR").reply("c", audio=b"x").text


def test_nothing_to_read(books):
    assert "typed questions and voice notes" in desk(books).reply("c", "").text


def test_pdf_on_request_rebuilds_the_last_answer(books):
    d = desk(books, [Choice([ZOMATO_OCT])], [GOOD])
    assert "Ask me a question first" in d.reply("c", "pdf").text
    d.reply("c", "How much did Zomato pay us in October?")
    out = d.reply("c", "PDF")
    assert out.pdf[:5] == b"%PDF-" and out.pdf_name.startswith("zomato") and out.only_file


def test_reset_forgets_the_conversation(books):
    d = desk(books, [Choice([ZOMATO_OCT])], [GOOD])
    d.reply("c", "How much did Zomato pay us in October?")
    assert "cleared" in d.reply("c", "reset").text and d.agent.memory.recall("c") == []


def test_a_long_reply_can_be_fitted_to_a_channel_and_keeps_the_answer_whole(books):
    out = desk(books, [Choice([ZOMATO_OCT])], [GOOD]).reply("c", "How much did Zomato pay us in October?")
    short = out.within(700)
    assert len(out.text) > 700 >= len(short)
    assert short.startswith(GOOD) and "From: " in short and "Reply PDF for the full working." in short
    assert desk(books).reply("c", "hi").within(700) == desk(books).welcome()          # not an answer: left as it is


def test_a_channel_that_cannot_send_files_never_mentions_a_pdf(books):
    d = desk(books, files=False)                              # no model either: the plain computed answer
    out = d.reply("c", "Which vendors haven't we paid, and how much do we owe them?")
    assert out.pdf is None and "41 in all." in out.text and "PDF" not in out.text and "PDF" not in out.within(600)
    assert "PDF" not in d.welcome() and "PDF" not in d.help()
    assert "can't send files" in d.reply("c", "pdf").text


def test_long_messages_are_split_on_line_breaks():
    pieces = chat.chunks("\n".join(f"line {i} " + "x" * 80 for i in range(120)), 4000)
    assert len(pieces) == 3 and all(len(p) <= 4000 for p in pieces)


def test_a_pdf_that_cannot_be_built_does_not_lose_the_answer(books, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("no room on the page")
    monkeypatch.setattr(chat, "build_pdf", broken)
    d = desk(books, [Choice([("vendor_payables", {})])], ["You owe 41 vendors ₹42,11,215.50."])
    out = d.reply("c1", "Which vendors haven't we paid?")
    assert out.text.startswith("You owe 41 vendors ₹42,11,215.50.") and out.pdf is None
    assert d.reply("c1", "pdf").text == "Sorry, I could not put that answer in a PDF."


def test_pdf_after_a_question_the_books_cannot_answer_does_not_send_an_older_answer(books):
    d = desk(books, [Choice([("vendor_payables", {})]), Choice([], "The books don't have what is needed to work out profit.")], ["You owe 41 vendors ₹42,11,215.50."])
    d.reply("c1", "Which vendors haven't we paid?")
    d.reply("c1", "What was our profit in October?")
    out = d.reply("c1", "pdf")
    assert out.pdf is None and out.text.startswith("There is no answer to put in a PDF yet")


def test_a_pdf_that_cannot_be_built_is_not_promised_in_the_reply(books, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("no font")
    monkeypatch.setattr(chat, "build_pdf", broken)
    out = desk(books, [Choice([("vendor_payables", {"status": "overdue"})])]).reply("c1", "Which vendors are overdue?")
    assert out.pdf is None and "₹18,60,082.70" in out.text
    assert "in the PDF" not in out.text and out.text.endswith(chat.PDF_FAILED) and out.within(1600) == out.text[:len(out.within(1600))]
    assert "in the PDF" not in out.within(1600)
