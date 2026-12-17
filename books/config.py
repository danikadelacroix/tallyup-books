"""Settings, read from the environment (a local `.env` file when developing). Secrets live nowhere else."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field

from dotenv import load_dotenv


DEFAULT_MODELS = "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.6-flash,gemini-3.8-flash"


@dataclass
class Settings:
    gemini_api_key: str = ""
    gemini_models: list[str] = field(default_factory=lambda: DEFAULT_MODELS.split(","))
    gemini_api: str = "generate_content"
    gemini_thinking: str = "low"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_whatsapp_number: str = ""        # written the way Twilio writes it: whatsapp:+14155238886
    whatsapp_poll: bool = False             # fetch messages from Twilio instead of waiting for its webhook
    telegram_token: str = ""
    public_url: str = ""
    webhook_secret: str = ""
    allowed_chats: set[str] = field(default_factory=set)
    worded_replies: bool = False            # let the model rephrase the computed answer (checked by the number guard)

    def llm(self):
        from .llm import Gemini
        return Gemini(self.gemini_api_key, self.gemini_models, self.gemini_api, self.gemini_thinking)

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv()
        get = lambda name: os.getenv(name, "").strip()
        token = get("TELEGRAM_BOT_TOKEN")
        # If no webhook secret is given, derive one from the bot token so there is one thing fewer to set up.
        secret = get("WEBHOOK_SECRET") or (hashlib.sha256(("hook:" + token).encode()).hexdigest()[:40] if token else "")
        return cls(
            gemini_api_key=get("GEMINI_API_KEY"),
            gemini_models=[m.strip() for m in (get("GEMINI_MODELS") or DEFAULT_MODELS).split(",") if m.strip()],
            gemini_api=get("GEMINI_API") or "generate_content",
            gemini_thinking=get("GEMINI_THINKING") or "low",
            twilio_account_sid=get("TWILIO_ACCOUNT_SID"),
            twilio_auth_token=get("TWILIO_AUTH_TOKEN"),
            twilio_whatsapp_number=whatsapp_number(get("TWILIO_WHATSAPP_NUMBER")),
            whatsapp_poll=get("WHATSAPP_POLL").lower() in ("1", "true", "yes"),
            telegram_token=token,
            public_url=(get("PUBLIC_URL") or get("RENDER_EXTERNAL_URL")).rstrip("/"),     # Render sets the second one itself
            webhook_secret=secret,
            allowed_chats={c.strip() for c in get("ALLOWED_CHAT_IDS").split(",") if c.strip()},
            worded_replies=get("WORDED_REPLIES").lower() in ("1", "true", "yes"),
        )


def whatsapp_number(text: str) -> str:
    """'+1 415 523 8886', '14155238886' or 'whatsapp:+14155238886' all become 'whatsapp:+14155238886'."""
    digits = re.sub(r"\D", "", text)
    return f"whatsapp:+{digits}" if digits else ""
