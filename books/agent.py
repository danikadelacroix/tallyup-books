"""One question in, one reply out.

    question -> model picks a query function -> the call is checked against the question
             -> Python computes -> the same code writes the reply -> reply + where the numbers came from

The model chooses the report. It never does arithmetic and, by default, never writes a figure either:
the reply is the text the query function produced. A number guard can check that every figure in a reply
exists in the result, but it cannot check the words around it ("net sales ₹1,74,98,579" passes although that
is the gross figure). So letting the model word the reply is an option (worded=True, WORDED_REPLIES=1), with
the guard on, and it is off unless asked for.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import re
import logging
import time
from dataclasses import dataclass, field

import pandas as pd

from . import asked, basic, guard, tools
from .clean import Books
from .core import AskError, Result, day
from .llm import LLMError
from .memory import Memory, Turn

log = logging.getLogger("books.agent")

ROWS_FOR_MODEL = 15      # table rows the model is shown
ROWS_IN_CHAT = 8         # a longer table also goes out as a PDF
NOTES_IN_CHAT = 2

CANNOT = ("I can only answer from the books I have: sales, Swiggy and Zomato payouts, vendor bills, catering invoices, "
          "petty cash, cash and UPI counts, and the bank statement. Try asking it another way, or send /help for examples.")
BASIC_NOTE = ("(Basic mode: the language model is unavailable right now, so this is the standard report for your question. "
              "The names and dates in your question were applied by rule; any other condition in it may not have been.)")
UNSURE = ("I was not sure I had the right outlet, name or dates for that, so I have not given a figure. "
          "Please ask again with the name and the month, for example: Whitefield sales in October.")
UNSURE_PART = "I could not match one part of your question to the books, so it is not answered here. Please ask that part on its own."
DOWN = ("I could not reach the language model just now, and this is not one of the everyday questions I can answer without it. "
        "Please try again in a minute.")


@dataclass
class Reply:
    text: str                                      # the whole message, with no length limit
    body: str = ""                                 # the answer itself
    results: list[Result] = field(default_factory=list)
    wants_pdf: bool = False
    heard: str = ""                                # 'Heard: "..."' when the question came as a voice note
    note: str = ""                                 # e.g. the basic-mode notice
    files: bool = True                             # False when the channel cannot deliver a PDF
    meta: dict = field(default_factory=dict)       # for the question log

    def fitted(self, limit: int) -> str:
        """The message cut to a channel's length limit (WhatsApp allows 1,600 characters).

        The answer is kept whole and the notes under it are shortened step by step; what is dropped is in the PDF.
        """
        if len(self.text) <= limit:
            return self.text
        more = "The full working is in the PDF." if self.wants_pdf else "Reply PDF for the full working." if self.files else ""
        for level in (1, 2, 3) if self.results else ():
            text = _join(self.heard, self.body, (chat_footer(self.results, self.wants_pdf, level) + "\n" + more).strip(), self.note)
            if len(text) <= limit:
                return text
        tail = "The full answer is in the PDF." if self.wants_pdf else "Reply PDF for the full answer." if self.results and self.files else ""
        room = limit - len(_join(self.heard, "…", tail, self.note)) - 2
        return _join(self.heard, _cut(self.body, room) + "…", tail, self.note)


def _cut(text: str, room: int) -> str:
    """Shorten at a line break, or failing that at a space, so a figure is never cut in half."""
    head = text[:room + 1]
    at = head.rfind("\n")
    if at < room // 2:
        at = head.rfind(" ")
    return head[:at if at > 0 else room].rstrip(" ,;:")


def _join(*parts: str) -> str:
    return "\n\n".join(p for p in parts if p)


def period_hints(books: Books, today: dt.date | None = None) -> dict:
    """What 'last month' and 'last week' mean, worked out in code rather than left to the model."""
    today = today or dt.date.today()
    end = books.end
    last_of_month = calendar.monthrange(end.year, end.month)[1]
    latest_full = end if end.day == last_of_month else end.replace(day=1) - pd.Timedelta(days=1)
    previous = pd.Timestamp(today.replace(day=1)) - pd.Timedelta(days=1)        # last day of the calendar month before today
    month_end = previous if books.start <= previous.replace(day=1) and previous <= books.end else latest_full
    sunday = end - pd.Timedelta(days=(end.day_of_week + 1) % 7)                   # last Sunday on or before the end
    iso = lambda ts: str(pd.Timestamp(ts).date())
    return {
        "today": str(today), "start": iso(books.start), "end": iso(end), "year": int(end.year),
        "last_month": (iso(month_end.replace(day=1)), iso(month_end)),
        "last_month_name": month_end.strftime("%B %Y"),
        "last_week": (iso(sunday - pd.Timedelta(days=6)), iso(sunday)),
    }


def route_prompt(books: Books, hints: dict) -> str:
    return f"""You are the accounts assistant for {books.company}, a restaurant chain with {len(books.outlet_names)} outlets in Bengaluru: {', '.join(books.outlet_names)}.
The owner or the finance head messages you in a chat app on their phone. You answer only from the company's books: daily sales from the POS (channels: Dine-in, Takeaway, Swiggy, Zomato, Catering), Swiggy and Zomato payouts, vendor purchase bills, catering invoices, petty cash, daily cash and UPI counts, and the bank statement.

Your one job in this step is to pick the function that answers the question, with the right arguments. You never state a figure yourself and never do arithmetic: the functions compute everything.

Periods:
- The books cover {hints['start']} to {hints['end']} and nothing after. Today's real date is {hints['today']}.
- "last month" means {hints['last_month_name']}: {hints['last_month'][0]} to {hints['last_month'][1]}. "The month before" a month means the previous calendar month.
- "this month", "this week", "today", "yesterday", "now", "currently": the books stop on {hints['end']}, so use the latest such period in the books ({hints['last_month_name']}; week {hints['last_week'][0]} to {hints['last_week'][1]}; day {hints['end']}).
- "last week" means {hints['last_week'][0]} to {hints['last_week'][1]}.
- No period mentioned, or "overall", "so far", "till now", "this quarter": leave the dates out (the whole books).
- A month named without a year is in {hints['year']}. If they ask about a month outside the books, pass those dates anyway; the function explains that the books do not cover it.
- Balances (bank, what is owed to vendors, what clients owe) are always as of {hints['end']}; those functions take no dates.

Rules:
- If the question needs any figure, date or name from the books, call a function. Usually one is enough; call two only when the question has two separate parts that no single function covers.
- A follow-up ("and Swiggy?", "what about October?", "break that down by outlet", "why?") continues the earlier question: reuse the earlier function and arguments and change only what the follow-up changes.
- "Paid us" or "payout" in a period means money that reached the bank in that period (basis paid_in_period), unless they say "for orders in" or "order weeks".
- "Best" outlet or channel means highest net sales unless they name another measure.
- When they name an outlet, vendor, client or cashier, pass that name in the arguments as they wrote it, even if you do not recognise it. Never leave it out or answer for all of them instead: the function says so if the books have no such name.
- If the books do not hold what they ask (profit, cost of food sold, stock, menu items or dishes, staff attendance, individual customers, budgets, forecasts, tax advice), do not call a function. Say in one or two short sentences that the books do not have it and name the closest thing you can tell them. Do not state any figure in that reply.
- If the question is truly unclear, ask one short question. If a sensible default exists, use it instead of asking.
- For a greeting or thanks, reply in one short friendly line and say what you can help with.
- Reply in the language the user wrote in."""


WRITE_PROMPT = """You write the reply a restaurant owner reads on their phone, in a chat app. You get their question and the result the accounts system computed, as JSON.

Rules:
- Use only figures that appear in the result, copied exactly as written there: same digits, commas and decimals. Never round, add, subtract, average, convert to lakh or crore, or work out a new number, count or percentage.
- First sentence: the direct answer to what they asked. Then the two to five most useful supporting points from the result. Stay under about 100 words, even if they ask for detail: the full detail goes in a PDF.
- Answer every part of the question. If the result does not cover a part, say plainly that it does not.
- "answer_draft" is a correct plain answer; rephrase and trim it to fit the question rather than repeating all of it.
- A fact marked "must_state" is what the question is asking for. It must appear in your reply.
- If a fact is marked as an estimate, call it an estimate.
- If the question has an amount of its own (a target or a guess, as in "did we cross 30 lakh?"), do not repeat that amount. Give the figure from the result and say whether it is above or below what they asked about.
- Keep each figure next to the outlet, vendor, client or month it belongs to. A negative figure is a shortfall or a fall: say short, down or minus.
- If "pdf_attached" is true, say in a few words that the full list is in the PDF. Otherwise do not mention a PDF.
- Plain text only: no markdown, no asterisks, no tables, no headings. Short lines. You may use "•" for a short list.
- Do not add sources, notes or caveats of your own; a notes section is added below your reply automatically.
- Reply in the language of the question. Figures and names stay exactly as they are."""

HEARD_HINT = ("This is a voice note from a restaurant owner asking their accounts assistant a question. Write down what they asked as "
              "one clear question in English (translate if they spoke Hindi, Kannada or a mix). Keep names such as Zomato, Swiggy, "
              "Koramangala, Indiranagar, HSR Layout, Whitefield, Jayanagar, JP Nagar, Malleshwaram and Electronic City as they are. "
              "Output only the question. If you cannot make out a question, output the single word UNCLEAR.")


def chat_footer(results: list[Result], pdf: bool, level: int = 0) -> str:
    """The fixed part under every answer: how the question was read, data notes, and where the numbers came from.

    level 0 is everything; 1 keeps only the first reading line; 2 also drops the data notes; 3 keeps only the sources.
    """
    reading, notes, sources = [], [], []
    for r in results:
        reading += [x for x in r.reading if x not in reading]
        notes += [x for x in r.warnings if x not in notes]
        sources += [x for x in r.sources if x not in sources]
    lines = []
    if reading and level < 3:
        lines.append("How I read it: " + " ".join(reading if level == 0 else reading[:1]))
    if notes and level < 2:
        more = len(notes) - NOTES_IN_CHAT
        tail = f" (+{more} more{' in the PDF' if pdf else ''})" if more > 0 else ""
        lines.append("Data notes: " + " ".join(notes[:NOTES_IN_CHAT]) + tail)
    if sources:
        lines.append("From: " + "; ".join(sources))
    return "\n".join(lines)


def computed_text(results: list[Result], pdf: bool) -> str:
    """The reply as the query functions wrote it. A list an earlier part already showed is not printed twice."""
    parts, shown = [], []
    for result in results:
        first = result.tables[0] if result.tables else None
        listed = (first.title, first.shown_rows(ROWS_IN_CHAT)) if first else None
        parts.append(result.as_text(ROWS_IN_CHAT, pdf, table=listed not in shown))
        shown.append(listed)
    text = "\n\n".join(parts)
    return text + "\n\nThe full detail is in the PDF." if pdf and "PDF" not in text else text


def _for_the_owner(errors: list[str], meta: dict, instead: str) -> list[str]:
    """Messages written to correct the model's call make no sense to the person asking: replace them with one plain line."""
    internal = meta.get("refused") or []
    plain = [e for e in errors if e not in internal]
    return plain + [instead] if len(plain) < len(errors) else plain


_ARGUMENT_SLIP = re.compile(r"cannot be narrowed by|\bmust be\b|\bcan be up to\b|as a date\. Use a form")


def _to_the_owner(errors: list[str]) -> list[str]:
    """The messages the question check wrote for the person asking, such as 'November has 30 days'."""
    return list(dict.fromkeys(e for e in errors if isinstance(e, asked.ForOwner)))


def asks_for_file(question: str) -> bool:
    text = question.lower()
    return any(word in text for word in ("pdf", "report", "document", "file", "statement", "full list", "export", "print"))


class Agent:
    def __init__(self, books: Books, llm, memory: Memory | None = None, today: dt.date | None = None, worded: bool = False):
        self.books, self.llm, self.memory = books, llm, memory or Memory()
        self.worded = worded                       # True: the model rephrases the computed answer, and the guard checks it
        self.hints = period_hints(books, today)
        self.about_the_books = f"{day(books.start)} {day(books.end)} {self.hints['start']} {self.hints['end']} {len(books.outlet_names)} outlets"
        self.system = route_prompt(books, self.hints)
        self.declarations = tools.declarations()

    # ------------------------------------------------------------------ public

    def answer(self, chat: str, question: str, heard: bool = False, files: bool = True) -> Reply:
        """files=False for a channel that cannot deliver a PDF right now: none is made and none is mentioned."""
        started = time.time()
        question = question.strip()
        meta = {"question": question, "voice": heard, "calls": [], "mode": "model", "guard": "not needed"}
        calls, said = self._choose(chat, question, meta)
        results, errors = self._run(chat, question, calls, meta)

        if calls and not results and not _to_the_owner(errors):     # every call failed: let the model fix its arguments once, or explain
            calls, said = self._choose(chat, question, meta, problem="; ".join(e.rstrip(".") for e in errors))
            results, errors = self._run(chat, question, calls, meta) if calls else ([], errors)
            if not results and any(_ARGUMENT_SLIP.search(e) for e in errors):
                # garbled arguments twice: the keyword rules pick the report, still checked against the question
                routed = basic.guess(question, self.hints, self.books.outlet_names, self._before(chat))
                results, errors = self._run(chat, question, routed, meta) if routed else ([], errors)

        if results:
            pdf = files and (asks_for_file(question) or any(len(t.rows) > ROWS_IN_CHAT for r in results for t in r.tables))
            body = self._word(question, results, errors, pdf, meta)
            footer = chat_footer(results, pdf)
        else:
            pdf, footer = False, ""
            body = self._plain(question, said, errors, meta)
        note = BASIC_NOTE if meta["mode"] == "basic" and results else ""
        said_back = f'Heard: "{question}"' if heard else ""

        self.memory.remember(chat, Turn(question, [(r.tool, r.params) for r in results], body[:600]))
        text = _join(said_back, body, footer, note)
        meta |= {"ms": int((time.time() - started) * 1000), "model": getattr(self.llm, "last_model", ""), "pdf": pdf,
                 "reply_chars": len(text)}
        return Reply(text=text, body=body, results=results, wants_pdf=pdf, heard=said_back, note=note, files=files, meta=meta)

    def last_results(self, chat: str) -> list[Result]:
        """The results behind the latest answer in a chat, worked out again from the functions that were run.

        Only the latest turn counts: after a question the books could not answer there is nothing to send,
        and an older answer must not be passed off as the last one.
        """
        turns = self.memory.recall(chat)
        return [tools.call(self.books, name, args) for name, args in turns[-1].calls] if turns else []

    def hear(self, audio: bytes, mime_type: str = "audio/ogg") -> str:
        """A voice note as text, or '' if nothing could be made out."""
        text = self.llm.transcribe(audio, mime_type, HEARD_HINT).strip().strip('"')
        return "" if not text or text.upper().startswith("UNCLEAR") else text

    def forget(self, chat: str) -> None:
        self.memory.forget(chat)

    # ------------------------------------------------------------------ steps

    def _prompt(self, chat: str, question: str, problem: str = "") -> str:
        """The new message, with the last few turns of this chat above it so a follow-up makes sense."""
        lines = []
        for past in self.memory.recall(chat):
            ran = "; ".join(f"{name}({json.dumps(args, ensure_ascii=False)})" for name, args in past.calls) or "no function"
            lines += [f"User: {past.question}", f"You ran: {ran}", f"You replied: {past.reply}", ""]
        text = ("Earlier in this chat:\n" + "\n".join(lines) + "\nNew message from the user:\n" if lines else "") + question
        if problem:
            text += (f"\n\n[Your function call failed with: {problem}. If different arguments would fix it, call the function again. "
                     "Otherwise tell the user what is wrong in plain words, without any figure.]")
        return text

    def _choose(self, chat: str, question: str, meta: dict, problem: str = "") -> tuple[list, str]:
        try:
            choice = self.llm.choose(self.system, self._prompt(chat, question, problem), self.declarations)
            return choice.calls[:3], choice.text
        except LLMError as exc:
            log.warning("model unavailable for routing: %s", exc)
            meta["mode"] = "basic"
            return ([] if problem else basic.guess(question, self.hints, self.books.outlet_names, self._before(chat))), ""

    def _before(self, chat: str) -> list | None:
        """The calls behind the previous answer in this chat."""
        turns = self.memory.recall(chat)
        return turns[-1].calls if turns else None

    def _run(self, chat: str, question: str, calls: list, meta: dict) -> tuple[list[Result], list[str]]:
        results, chosen = [], calls
        calls, refused, notes = asked.settle(question, calls, self.books, self.hints, self._before(chat))
        errors = list(refused)
        meta["refused"] = [e for e in refused if not isinstance(e, asked.ForOwner)]     # written for the model, not for the person asking
        if errors or calls != chosen:
            meta["model_chose"] = [{"name": name, "args": args} for name, args in chosen]      # kept in the log when the code changed it
        for at, (name, args) in enumerate(calls):
            meta["calls"].append({"name": name, "args": args})
            try:
                result = tools.call(self.books, name, args)
                if at in notes:
                    result.headline.insert(0, notes[at])
                results.append(result)
            except AskError as exc:
                errors.append(str(exc))
                if _ARGUMENT_SLIP.search(str(exc)):                # about the shape of the call: means nothing to the person asking
                    meta["refused"].append(str(exc))
            except Exception:                      # a bug in a query must not take the bot down
                log.exception("query %s failed with %s", name, args)
                errors.append("That report could not be produced.")
        return results, errors

    def _word(self, question: str, results: list[Result], errors: list[str], pdf: bool, meta: dict) -> str:
        fallback = computed_text(results, pdf)
        if errors:
            fallback += "\n\n" + " ".join(_for_the_owner(errors, meta, UNSURE_PART))
        if meta["mode"] == "basic":
            meta["guard"] = "not needed (no model text)"
            return fallback
        if not self.worded:                        # the default: the code that computed the answer also writes it
            meta["guard"] = "not needed (computed text)"
            return fallback
        payload = {"question": question, "pdf_attached": pdf,
                   "results": [r.for_llm(ROWS_FOR_MODEL) for r in results], "could_not_answer": _for_the_owner(errors, meta, UNSURE_PART)}
        prompt = json.dumps(payload, ensure_ascii=False, default=str)
        def problems(draft: str) -> tuple[list[str], list[str]]:
            try:
                return (guard.check(draft, results, question, ROWS_FOR_MODEL, also=" ".join(errors), names=tuple(self.books.outlet_names)),
                        guard.left_out(draft, results))
            except Exception:                       # a reply that cannot be checked is not sent
                log.exception("the guard could not check a reply")
                return ["the reply could not be checked"], []

        try:
            draft = self.llm.write(WRITE_PROMPT, prompt)
            wrong, missing = problems(draft)
            if not wrong and not missing:
                meta["guard"] = "passed"
                return _tidy(draft)
            meta["guard_rejected"] = wrong + missing
            again = (f" These did not match the result: {'; '.join(wrong)}. Use only figures copied from the result, "
                     "each next to the name it belongs to, and do not repeat an amount that is only in the question." if wrong else "") \
                + (f" It left out what the question asks for: {'; '.join(missing)}. State it." if missing else "")
            draft = self.llm.write(WRITE_PROMPT, prompt + "\n\nYour last draft was not sent." + again + " Write the reply again.")
            wrong, missing = problems(draft)
            if not wrong and not missing:
                meta["guard"] = "passed on second try"
                return _tidy(draft)
            meta["guard"] = "failed twice, sent the computed answer"
            meta["guard_rejected"] = wrong + missing
        except LLMError as exc:
            log.warning("model unavailable for wording: %s", exc)
            meta["guard"] = "model unavailable, sent the computed answer"
        return fallback

    def _plain(self, question: str, said: str, errors: list[str], meta: dict) -> str:
        """A reply with no computed result behind it: a clarification, a refusal, or an error. It may not carry figures."""
        if _to_the_owner(errors):                  # the books cannot answer this as asked, and the reason is known
            return " ".join(_to_the_owner(errors))
        reasons = [e for e in dict.fromkeys(errors) if e not in (meta.get("refused") or [])]
        if reasons and not self.worded:            # why a report could not run, in the words of the code that refused
            return " ".join(reasons)
        if errors and not said:
            return " ".join(_for_the_owner(errors, meta, UNSURE))
        if not said:
            return DOWN if meta["mode"] == "basic" else CANNOT
        # With nothing computed, the only figures it may repeat are the ones that describe the books themselves
        # (the dates they cover, how many outlets) and those in an error message the code wrote. Not what the user typed.
        invented = guard.unbacked(said, " ".join(errors) + " " + self.about_the_books)
        if invented:
            meta["guard"] = "blocked a figure with no computation behind it"
            meta["guard_rejected"] = invented
            return CANNOT
        return _tidy(said)


def _tidy(text: str) -> str:
    """Chat apps show the text as typed, so strip markdown the model may still add."""
    return text.replace("**", "").replace("__", "").replace("`", "").strip()
