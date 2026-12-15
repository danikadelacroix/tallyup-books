"""The language model, behind three small jobs: pick a function, word a reply, write down a voice note.

Talks to the Gemini API over plain HTTPS. Several models can be listed; if one is out of free quota,
overloaded or retired, the next is tried. Nothing in here touches the books or does any maths.
"""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field

import httpx

BASE = "https://generativelanguage.googleapis.com/v1beta"


class LLMError(Exception):
    """The model could not be reached or gave nothing usable."""


@dataclass
class Choice:
    calls: list[tuple[str, dict]] = field(default_factory=list)   # functions the model wants run
    text: str = ""                                                # or what it said instead
    model: str = ""


class Gemini:
    def __init__(self, api_key: str, models: list[str], api: str = "generate_content", thinking: str = "low",
                 timeout: float = 20.0, patience: float = 45.0):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set.")
        self.models = [m.strip() for m in models if m.strip()]
        self.api, self.thinking = api, thinking
        self.patience = patience                  # seconds after which no further model is tried for one request
        self._client = httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0), headers={"x-goog-api-key": api_key, "Api-Revision": "2026-05-20"})
        self._resting: dict[str, float] = {}      # model -> time until which it goes to the back of the queue
        self.last_model = ""

    # ------------------------------------------------------------------ the three jobs

    def choose(self, system: str, prompt: str, tools: list[dict]) -> Choice:
        calls, text = self._ask(system, [("text", prompt)], tools)
        return Choice(calls=calls, text=text, model=self.last_model)

    def write(self, system: str, prompt: str) -> str:
        _, text = self._ask(system, [("text", prompt)])
        if not text:
            raise LLMError("The model returned an empty reply.")
        return text

    def transcribe(self, audio: bytes, mime_type: str, hint: str) -> str:
        _, text = self._ask("", [("text", hint), ("audio", base64.b64encode(audio).decode(), mime_type)])
        return text

    # ------------------------------------------------------------------ plumbing

    def _ask(self, system: str, parts: list[tuple], tools: list[dict] | None = None) -> tuple[list, str]:
        """Send one request, trying each model in turn. Returns (function calls, text).

        A model that was busy, silent or out of quota a moment ago goes to the back of the queue for a while,
        so one bad model does not slow every question down. It is still tried if all the others fail."""
        errors, started = [], time.time()
        awake = [m for m in self.models if self._resting.get(m, 0) <= started]
        build, read = (_interactions_body, _interactions_read) if self.api == "interactions" else (_generate_body, _generate_read)
        for model in awake + [m for m in self.models if m not in awake]:
            if errors and time.time() - started > self.patience:
                break
            url, body = build(model, system, parts, tools, self.thinking)
            try:
                response = self._client.post(url, json=body)
            except httpx.HTTPError as exc:                    # no answer in time: costly to try again, so a longer rest
                self._resting[model] = time.time() + 300
                errors.append(f"{model}: {type(exc).__name__}")
                continue
            if response.status_code == 200:
                try:
                    calls, text = read(response.json())
                except (ValueError, KeyError, TypeError, LLMError) as exc:
                    errors.append(f"{model}: unreadable answer ({exc})")
                    continue
                self.last_model = model
                return calls, text.strip()
            if response.status_code in (429, 500, 503):       # out of quota, or overloaded
                self._resting[model] = time.time() + 60
            errors.append(f"{model}: HTTP {response.status_code} {_reason(response)}")
        raise LLMError("; ".join(errors) or "no model configured")


# ---- the Interactions endpoint: POST /interactions (GEMINI_API=interactions) ----------------------

def _interactions_body(model, system, parts, tools, thinking):
    content = [{"type": "text", "text": p[1]} if p[0] == "text" else {"type": "audio", "data": p[1], "mime_type": p[2]} for p in parts]
    body = {"model": model, "input": content, "store": False}
    if system:
        body["system_instruction"] = system
    if tools:
        body["tools"] = [{"type": "function", **t} for t in tools]
    if thinking:
        body["generation_config"] = {"thinking_level": thinking}
    return f"{BASE}/interactions", body


def _interactions_read(data: dict) -> tuple[list, str]:
    if data.get("status") == "failed" or (data.get("errors") and not data.get("steps")):
        raise LLMError(str((data.get("errors") or [{}])[0].get("message", "failed"))[:120])
    calls, text = [], []
    for step in data.get("steps") or []:
        if step.get("type") == "function_call":
            calls.append((step["name"], dict(step.get("arguments") or {})))
        elif step.get("type") == "model_output":
            content = step.get("content")
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
            text += [b.get("text", "") for b in blocks if b.get("type") == "text"]
    return calls, "".join(text)


# ---- the default endpoint: POST /models/{model}:generateContent ------------------------------------
# Both endpoints were tried with the same request on 15 Dec 2026: this one answered in 2 to 4 seconds,
# /interactions took 5 to 45.

def _upper_types(schema):
    if isinstance(schema, dict):
        return {k: (v.upper() if k == "type" and isinstance(v, str) else _upper_types(v)) for k, v in schema.items()}
    return [_upper_types(v) for v in schema] if isinstance(schema, list) else schema


def _generate_body(model, system, parts, tools, thinking):
    content = [{"text": p[1]} if p[0] == "text" else {"inlineData": {"mimeType": p[2], "data": p[1]}} for p in parts]
    body = {"contents": [{"role": "user", "parts": content}]}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        body["tools"] = [{"functionDeclarations": [_upper_types(t) for t in tools]}]
    return f"{BASE}/models/{model}:generateContent", body


def _generate_read(data: dict) -> tuple[list, str]:
    candidates = data.get("candidates") or []
    if not candidates:
        raise LLMError(str(data.get("promptFeedback", {}).get("blockReason", "no candidates")))
    parts = candidates[0].get("content", {}).get("parts") or []
    calls = [(p["functionCall"]["name"], dict(p["functionCall"].get("args") or {})) for p in parts if "functionCall" in p]
    return calls, "".join(p.get("text", "") for p in parts if "text" in p and not p.get("thought"))


def _reason(response: httpx.Response) -> str:
    try:
        data = response.json()
        error = data.get("error") or (data.get("errors") or [{}])[0]
        return str(error.get("status") or error.get("message") or "")[:120]
    except (ValueError, AttributeError, IndexError):
        return ""


class ScriptedLLM:
    """A stand-in used by the tests and by `python -m books.ask --offline`: it replays prepared answers."""

    def __init__(self, choices=None, texts=None, heard: str = ""):
        self.choices, self.texts, self.heard = list(choices or []), list(texts or []), heard
        self.seen: list[dict] = []
        self.last_model = "scripted"

    def choose(self, system, prompt, tools):
        self.seen.append({"job": "choose", "system": system, "prompt": prompt})
        return self._next(self.choices, "choice")

    def write(self, system, prompt):
        self.seen.append({"job": "write", "system": system, "prompt": prompt})
        return self._next(self.texts, "text")

    def transcribe(self, audio, mime_type, hint):
        self.seen.append({"job": "transcribe", "mime_type": mime_type, "bytes": len(audio)})
        return self.heard

    @staticmethod
    def _next(queue, what):
        if not queue:
            raise LLMError(f"no scripted {what} left")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
