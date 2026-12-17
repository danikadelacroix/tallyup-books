"""What every chat channel shares: greetings, voice notes, the checked answer, the PDF and the question log.

A channel (WhatsApp, Telegram) only turns its own kind of message into a call to Desk.reply() and sends back
what it returns. Nothing in here knows which channel it is talking to.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import pathlib
from dataclasses import dataclass

from .agent import Agent, Reply
from .core import day
from .llm import LLMError
from .report import build_pdf, file_name

log = logging.getLogger("books.chat")
LOG_FILE = pathlib.Path(__file__).resolve().parent.parent / "logs" / "questions.jsonl"

EXAMPLES = [
    "How much did Zomato pay us in October, and does it match our sales?",
    "Which vendors haven't we paid, and how much do we owe them?",
    "Which outlet did best last month?",
    "Who owes us money that is late?",
    "What happens to cash if we pay all the overdue vendors?",
]
MORE_EXAMPLES = [
    "Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?",
    "How did each channel do in November?",
    "What do we owe the Green Valley vendors?",
    "Which cashier has the biggest cash shortage?",
    "How much petty cash was spent without a bill?",
    "What did we pay in rent and salaries in October?",
    "Where do we stand today?",
    "What problems did you find in the data?",
]
HELLO = {"start", "hi", "hii", "hello", "hey", "namaste", "menu", "good morning", "good evening"}
HELP = {"help", "examples", "?"}
RESET = {"reset", "clear", "new chat", "start over"}
PDF = {"pdf", "pdf please", "send pdf", "send the pdf", "as pdf", "as a pdf", "full list", "full details"}
NO_MEDIA = "I can read typed questions and voice notes. Send \"help\" for examples."


@dataclass
class Out:
    """One reply: the text, and a PDF when there is one."""
    text: str
    pdf: bytes | None = None
    pdf_name: str = ""
    answer: Reply | None = None             # set when the text is an answer from the books
    only_file: bool = False                 # the person asked for the PDF itself: the file is the reply

    def within(self, limit: int) -> str:
        """The text for a channel with a length limit. An answer is trimmed carefully; anything else is short already."""
        return self.answer.fitted(limit) if self.answer else self.text


class Desk:
    def __init__(self, agent: Agent, files: bool = True, slash: bool = False):
        self.agent, self.books = agent, agent.books
        self.files = files                      # False when the channel has no way to deliver a PDF
        self.slash = slash                      # Telegram shows /help as something to tap; WhatsApp does not

    def _word(self, command: str) -> str:
        return "/" + command if self.slash else command.upper()

    def welcome(self) -> str:
        b = self.books
        return (f"Hi, I'm the accounts assistant for {b.company}.\n\n"
                "Ask me about the books in plain words, by typing or with a voice note. I work the answer out from the sheet "
                "each time and tell you where every number came from.\n\nTry:\n"
                + "\n".join("• " + q for q in EXAMPLES)
                + f"\n\nThe books cover {day(b.start)} to {day(b.end)}."
                + (f" Long lists come with a PDF.\nSend {self._word('help')} for more examples, {self._word('pdf')} to get the last "
                   f"answer as a file, {self._word('reset')} to start a fresh conversation." if self.files else
                   f"\nSend {self._word('help')} for more examples, {self._word('reset')} to start a fresh conversation."))

    def help(self) -> str:
        return ("You can ask about sales, Swiggy and Zomato payouts, vendor bills, catering invoices, petty cash, "
                "cash and UPI differences, and the bank account. Follow-ups work: after an answer, try \"and Swiggy?\" "
                "or \"break that down by outlet\".\n\nMore things to try:\n"
                + "\n".join("• " + q for q in MORE_EXAMPLES)
                + (f"\n\nSend {self._word('pdf')} to get the last answer as a file. " if self.files else "\n\n")
                + f"{self._word('reset')} clears the conversation.")

    def reply(self, chat: str, text: str = "", audio: bytes | None = None, audio_type: str = "audio/ogg") -> Out:
        text = (text or "").strip()
        word = text.lower().lstrip("/").split("@")[0].strip(" .!")
        if word in HELLO or word.startswith("join "):
            self.agent.forget(chat)
            return Out(self.welcome())
        if word in HELP:
            return Out(self.help())
        if word in RESET:
            self.agent.forget(chat)
            return Out("Done. I've cleared this conversation; ask me anything about the books.")
        if word in PDF:
            return self._last_as_pdf(chat)

        heard = False
        if audio is not None:
            if len(audio) > 15_000_000:
                return Out("That voice note is too long for me. Please keep it under a couple of minutes.")
            try:
                text = self.agent.hear(audio, audio_type.split(";")[0].strip() or "audio/ogg")
            except LLMError:
                return Out("I can't listen to voice notes right now. Please type the question.")
            if not text:
                return Out("I couldn't make out a question in that voice note. Please try again or type it.")
            heard = True
        if not text:
            return Out(NO_MEDIA)

        answer = self.agent.answer(chat, text[:1500], heard=heard, files=self.files)
        record(chat, answer.meta)
        out = Out(answer.text, answer=answer)
        if answer.wants_pdf and answer.results:
            try:
                out.pdf = build_pdf(answer.results, self.books.company, self.books.as_of, text[:300])
                out.pdf_name = file_name(answer.results)
            except Exception:                   # the text answer still goes out, and must not point at a file that is not coming
                log.exception("the PDF could not be built")
                answer.wants_pdf = False
                answer.body, answer.text = _no_pdf(answer.body), _no_pdf(answer.text) + "\n\n" + PDF_FAILED
                out.text = answer.text
        return out

    def _last_as_pdf(self, chat: str) -> Out:
        if not self.files:
            return Out("I can't send files in this chat right now.")
        results = self.agent.last_results(chat)
        if not results:
            return Out("There is no answer to put in a PDF yet. Ask me a question first.")
        try:
            pdf = build_pdf(results, self.books.company, self.books.as_of)
        except Exception:
            log.exception("the PDF could not be built")
            return Out("Sorry, I could not put that answer in a PDF.")
        return Out("Here is the last answer in full.", pdf, file_name(results), only_file=True)


def chunks(text: str, size: int) -> list[str]:
    """Split a long message on line breaks so each piece fits the channel's limit."""
    pieces, current = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            pieces.append(line[:size])
            line = line[size:]
        if len(current) + len(line) + 1 > size:
            pieces.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    return pieces + ([current] if current else [])


PDF_FAILED = "I could not make the PDF this time. Send PDF to try again."


def _no_pdf(text: str) -> str:
    """The reply without the lines that point at a PDF."""
    for said, instead in (("; the full list is in the PDF.", "."), ("\n\nThe full detail is in the PDF.", ""), (" in the PDF)", ")")):
        text = text.replace(said, instead)
    return text


def record(chat: str, meta: dict) -> None:
    """One line per question: what was asked, which function answered it, and whether the number guard passed."""
    entry = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
             "chat": hashlib.sha256(chat.encode()).hexdigest()[:10], **meta}
    line = json.dumps(entry, ensure_ascii=False, default=str)
    log.info("question %s", line)
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
