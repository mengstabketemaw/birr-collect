import httpx
import pytest

from birr.llm import GeminiLLM

OK = {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "classify_reply", "args": {"intent": "other"}}}]}}]}


def reply(answer):
    return httpx.Response(answer[0], json=answer[1])


def gemini(*answers):
    left, llm = list(answers), GeminiLLM("key", "model")
    llm.waits = (0, 0)
    llm._http = httpx.Client(transport=httpx.MockTransport(lambda _: reply(left.pop(0))))
    return llm, left


def test_a_busy_gemini_is_tried_again():
    llm, left = gemini((503, {}), (429, {}), (200, OK))
    assert llm.decide({}, [], []).calls[0].name == "classify_reply" and not left


def test_it_gives_up_after_the_last_wait():
    llm, left = gemini(*[(503, {})] * 4)
    with pytest.raises(httpx.HTTPStatusError):
        llm.decide({}, [], [])
    assert len(left) == 1


def test_a_wrong_key_is_not_retried():
    llm, left = gemini((400, {}), (200, OK))
    with pytest.raises(httpx.HTTPStatusError):
        llm.decide({}, [], [])
    assert len(left) == 1
