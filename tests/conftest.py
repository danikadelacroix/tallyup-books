import pytest

from books.clean import load_books


@pytest.fixture(scope="session")
def books():
    return load_books()


def fact(result, label_start: str):
    """The value of the first fact whose label starts with the given text."""
    for f in result.facts:
        if f.label.startswith(label_start):
            return f.value
    raise AssertionError(f"no fact starting with {label_start!r} in {[f.label for f in result.facts]}")


def table(result, title_start: str):
    for t in result.tables:
        if t.title.startswith(title_start):
            return t
    raise AssertionError(f"no table starting with {title_start!r} in {[t.title for t in result.tables]}")


def rows_by_first(tbl) -> dict:
    return {row[0]: row for row in tbl.rows}


SETTINGS = ["GEMINI_API_KEY", "GEMINI_MODELS", "GEMINI_API", "GEMINI_THINKING", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
            "TWILIO_WHATSAPP_NUMBER", "WHATSAPP_POLL", "TELEGRAM_BOT_TOKEN", "PUBLIC_URL", "RENDER_EXTERNAL_URL", "WEBHOOK_SECRET", "ALLOWED_CHAT_IDS"]


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    """Tests never read the real .env, so they pass the same with or without keys on this machine."""
    from books import config
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: False)
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
