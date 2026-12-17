"""Ask a question from the terminal, without a chat app.

    python -m books.ask "Which outlet did best last month?"
    python -m books.ask --offline "Which vendors haven't we paid?"     (no model: keyword routing only)
    python -m books.ask                                                 (a chat; follow-ups work)
    python -m books.ask --whatsapp                                      (shows exactly what WhatsApp would receive,
                                                                         without sending anything through Twilio)
"""
from __future__ import annotations

import sys

from .agent import Agent
from .clean import load_books
from .config import Settings
from .llm import ScriptedLLM


class Printed:
    """Stands in for Twilio: prints each message the WhatsApp channel would send, and sends nothing."""

    def send_text(self, to, text, sender=""):
        print(f"\n{text}\n\n[one WhatsApp message, {len(text)} of 1,600 characters]")

    def send_file(self, to, url, sender=""):
        print(f"\n[one WhatsApp message: the PDF at {url}]")


def main(argv: list[str]) -> None:
    offline, as_whatsapp = "--offline" in argv, "--whatsapp" in argv
    words = [a for a in argv if not a.startswith("--")]
    settings = Settings.load()
    if not offline and not settings.gemini_api_key:
        sys.exit("GEMINI_API_KEY is not set in .env. Add it, or pass --offline for keyword-only mode.")
    agent = Agent(load_books(), ScriptedLLM() if offline else settings.llm(), worded=settings.worded_replies)
    asked = 0

    if as_whatsapp:
        from .whatsapp import WhatsApp
        channel = WhatsApp(agent, Printed(), public_url=settings.public_url or "https://your-app.example")

    def ask(question: str) -> None:
        nonlocal asked
        asked += 1
        if as_whatsapp:
            channel.handle({"MessageSid": f"terminal-{asked}", "From": "whatsapp:terminal", "Body": question, "NumMedia": "0"})
            return
        reply = agent.answer("terminal", question)
        print("\n" + reply.text)
        calls = "; ".join(f"{c['name']}({c['args']})" for c in reply.meta["calls"]) or "no function"
        print(f"\n[{calls} | guard: {reply.meta['guard']} | {reply.meta['ms']} ms | {reply.meta.get('model') or 'no model'}{' | PDF' if reply.wants_pdf else ''}]\n")

    if words:
        ask(" ".join(words))
        return
    print("Ask about the books. Empty line to quit.")
    while True:
        try:
            question = input("> ").strip()
        except EOFError:
            break
        if not question:
            break
        ask(question)


if __name__ == "__main__":
    main(sys.argv[1:])
