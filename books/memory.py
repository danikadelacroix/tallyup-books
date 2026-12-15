"""Short memory of each chat, so a follow-up like "and Swiggy?" knows what came before.

Kept in the process only: a restart forgets it, and nothing about a chat is written to disk.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class Turn:
    question: str
    calls: list[tuple[str, dict]]        # (function, arguments) that answered it
    reply: str
    at: float = field(default_factory=time.time)


class Memory:
    def __init__(self, turns: int = 6, forget_after_minutes: int = 120):
        self.turns, self.forget_after = turns, forget_after_minutes * 60
        self._chats: dict[str, deque[Turn]] = {}

    def recall(self, chat: str) -> list[Turn]:
        history = self._chats.get(chat)
        if not history:
            return []
        if time.time() - history[-1].at > self.forget_after:
            del self._chats[chat]
            return []
        return list(history)

    def remember(self, chat: str, turn: Turn) -> None:
        self._chats.setdefault(chat, deque(maxlen=self.turns)).append(turn)

    def forget(self, chat: str) -> None:
        self._chats.pop(chat, None)
