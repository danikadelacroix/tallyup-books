"""The Gemini client: request and response shapes, and moving to the next model when one is unavailable. No network."""
import json

import httpx
import pytest

from books import tools
from books.llm import Gemini, LLMError


def client(handler, api="interactions", models=("model-a", "model-b")):
    llm = Gemini("test-key", list(models), api=api)
    llm._client = httpx.Client(transport=httpx.MockTransport(handler), headers=dict(llm._client.headers))
    return llm


def test_interactions_request_and_function_call():
    seen = {}

    def handler(request):
        seen["url"], seen["key"], seen["body"] = str(request.url), request.headers["x-goog-api-key"], json.loads(request.content)
        return httpx.Response(200, json={"status": "completed", "steps": [
            {"type": "thought", "signature": "abc"},
            {"type": "function_call", "id": "c1", "name": "sales_summary", "arguments": {"group_by": ["outlet"]}}]})

    choice = client(handler).choose("You are the assistant.", "Which outlet did best?", tools.declarations())
    assert choice.calls == [("sales_summary", {"group_by": ["outlet"]})] and choice.model == "model-a"
    body = seen["body"]
    assert seen["url"].endswith("/v1beta/interactions") and seen["key"] == "test-key"
    assert body["model"] == "model-a" and body["store"] is False and body["system_instruction"] == "You are the assistant."
    assert body["input"] == [{"type": "text", "text": "Which outlet did best?"}]
    assert body["tools"][0]["type"] == "function" and body["tools"][0]["name"] == "sales_summary"
    assert body["tools"][0]["parameters"]["properties"]["start_date"]["type"] == "string"


def test_interactions_text_and_audio():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [{"type": "text", "text": " Which outlet did best? "}]}]})

    assert client(handler).transcribe(b"ogg-bytes", "audio/ogg", "Write it down.") == "Which outlet did best?"
    audio = seen["body"]["input"][1]
    assert audio["type"] == "audio" and audio["mime_type"] == "audio/ogg" and audio["data"] == "b2dnLWJ5dGVz"
    assert "tools" not in seen["body"]


def test_next_model_is_used_when_one_is_out_of_quota_and_it_is_then_rested():
    asked = []

    def handler(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        if model == "model-a":
            return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}})
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [{"type": "text", "text": "ok"}]}]})

    llm = client(handler)
    assert llm.write("s", "p") == "ok" and llm.last_model == "model-b"
    assert llm.write("s", "p") == "ok"
    assert asked == ["model-a", "model-b", "model-b"]            # model-a is skipped for a minute after the 429


def test_a_model_that_is_busy_or_does_not_answer_in_time_is_skipped_next_time():
    for failure in ("busy", "silent"):
        asked = []

        def handler(request):
            model = json.loads(request.content)["model"]
            asked.append(model)
            if model == "model-a" and failure == "busy":
                return httpx.Response(503, json={"error": {"message": "high demand"}})
            if model == "model-a":
                raise httpx.ReadTimeout("no answer", request=request)
            return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [{"type": "text", "text": "ok"}]}]})

        llm = client(handler)
        assert llm.write("s", "p") == "ok" and llm.write("s", "p") == "ok"
        assert asked == ["model-a", "model-b", "model-b"], failure


def test_a_resting_model_is_still_tried_when_the_others_fail():
    asked, down = [], {"model-a"}

    def handler(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        if model in down:
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [{"type": "text", "text": "ok"}]}]})

    llm = client(handler)
    assert llm.write("s", "p") == "ok"                       # model-a is busy and goes to the back of the queue
    down.clear(); down.add("model-b")                        # now the other one is busy
    assert llm.write("s", "p") == "ok" and llm.last_model == "model-a"
    assert asked == ["model-a", "model-b", "model-b", "model-a"]


def test_it_stops_trying_models_once_the_question_has_waited_long_enough():
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["model"])
        return httpx.Response(503, json={"error": {"message": "high demand"}})

    llm = client(handler, models=("model-a", "model-b", "model-c"))
    llm.patience = -1                                        # any wait is already too long
    with pytest.raises(LLMError):
        llm.write("s", "p")
    assert asked == ["model-a"]


def test_all_models_failing_raises_without_leaking_the_key():
    llm = client(lambda request: httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}}))
    with pytest.raises(LLMError) as error:
        llm.write("s", "p")
    assert "model-a: HTTP 503 UNAVAILABLE" in str(error.value) and "test-key" not in str(error.value)


def test_empty_answer_is_an_error():
    llm = client(lambda request: httpx.Response(200, json={"steps": []}))
    with pytest.raises(LLMError):
        llm.write("s", "p")


def test_older_generate_content_endpoint_still_supported():
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"functionCall": {"name": "open_balances", "args": {}}}]}}]})

    choice = client(handler, api="generate_content").choose("sys", "Where do we stand?", tools.declarations())
    assert choice.calls == [("open_balances", {})]
    assert seen["url"].endswith("/models/model-a:generateContent")
    declared = seen["body"]["tools"][0]["functionDeclarations"][0]
    assert declared["parameters"]["type"] == "OBJECT" and declared["parameters"]["properties"]["start_date"]["type"] == "STRING"
