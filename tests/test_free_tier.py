"""The free path (FREE_TIER.md): an OpenAI-compatible provider, a client-side web search, a daily call cap. No key and
no network: the HTTP layer and the search sources are stand-ins."""
import json

import httpx
import pytest

from nearmisslens import openclient, orchestrator as O, search
from nearmisslens.agent import Tool, run_agent
from nearmisslens.budget import DailyBudget
from nearmisslens.jobs import FREE_USED, Jobs, Paused, plain_reason
from tests.test_agent import FakeClient, call, usage
from tests.test_orchestrator import REPORT, PAGE, _finish


@pytest.fixture
def free_env(monkeypatch, tmp_path):
    for k in ("NML_LLM_BASE_URL", "NML_LLM_MODEL", "NML_LLM_KEY", "NML_LLM_TOOL_CHOICE", "NML_LLM_FORCE_AFTER",
              "NML_LLM_REASONING_EFFORT", "GROQ_API_KEY", "TAVILY_API_KEY", "NML_SEARCH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NML_PROVIDER", "openai-compat")
    monkeypatch.setenv("NML_LLM_PRESET", "groq")
    monkeypatch.setattr(openclient.SETTINGS, "cache_dir", tmp_path / "cache")
    monkeypatch.setattr(openclient.SETTINGS, "runs_dir", tmp_path / "runs")
    openclient._SHARED.clear()
    yield
    openclient._SHARED.clear()


def test_provider_defaults_to_meta_and_refuses_unknown_names(monkeypatch):
    from nearmisslens.config import provider
    monkeypatch.delenv("NML_PROVIDER", raising=False)
    assert provider() == "meta"
    monkeypatch.setenv("NML_PROVIDER", "nope")
    with pytest.raises(RuntimeError):
        provider()


def test_compat_settings_come_from_the_preset_and_can_be_overridden(free_env, monkeypatch):
    c = openclient.OpenWeightsClient.compat()
    assert c.base_url == "https://api.groq.com/openai/v1" and c.key_env == "GROQ_API_KEY" and c.price is None
    assert c.server_tools is False and c.turn_aware and c.usd({"input_tokens": 10 ** 6}) == 0.0
    monkeypatch.setenv("NML_LLM_KEY", "k")
    monkeypatch.setenv("NML_LLM_MODEL", "some/other-model")
    monkeypatch.setenv("NML_LLM_REASONING_EFFORT", "none")
    c = openclient.OpenWeightsClient.compat()
    assert c.key_env == "NML_LLM_KEY" and c.model == "some/other-model" and c.effort is None
    assert openclient.desk_client() is openclient.chat_client()  # one client, so a run's requests count together


def test_to_chat_for_a_free_endpoint():
    payload = {"instructions": "", "reasoning": {"effort": "low"}, "x_turns_left": 1,
               "tools": [{"type": "function", "name": "finish", "parameters": {"type": "object", "properties": {
                   "p": {"type": ["string", "null"]}}, "additionalProperties": False}}, {"type": "web_search"}],
               "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}]}
    body = openclient.to_chat(payload, "m", 0, "auto", None, "simple")
    assert body["messages"] == [{"role": "user", "content": "hi"}]  # no empty system message; text as a string
    assert "reasoning_effort" not in body and [t["function"]["name"] for t in body["tools"]] == ["finish"]
    assert body["tool_choice"] == {"type": "function", "function": {"name": "finish"}}  # the last turn finishes
    assert body["tools"][0]["function"]["parameters"] == {"type": "object", "properties": {
        "p": {"type": "string", "nullable": True}}}
    payload["x_turns_left"] = 5
    assert openclient.to_chat(payload, "m", 0, "auto", None)["tool_choice"] == "auto"
    fmt = {"text": {"format": {"type": "json_schema", "name": "a", "schema": {"type": "object"}, "strict": True}},
           "input": payload["input"]}
    assert openclient.to_chat(fmt)["response_format"]["json_schema"]["name"] == "a"


REAL_CLIENT = httpx.Client


def _transport(monkeypatch, handler):
    real = REAL_CLIENT
    monkeypatch.setattr(openclient.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(openclient.time, "sleep", lambda s: None)


def test_a_daily_allowance_stops_at_once_and_a_minute_limit_is_retried(free_env, monkeypatch):
    monkeypatch.setenv("NML_LLM_KEY", "k")
    answers = [httpx.Response(429, headers={"retry-after": "2"}, text="rate limit: requests per minute"),
               httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})]
    _transport(monkeypatch, lambda req: answers.pop(0))
    c = openclient.OpenWeightsClient.compat()
    assert c.create_response({"input": []})["output"][0]["content"][0]["text"] == "ok" and c.requests == 2
    _transport(monkeypatch, lambda req: httpx.Response(429, text="Rate limit reached: tokens per day (TPD)"))
    with pytest.raises(openclient.FreeQuotaUsed):
        c.create_response({"input": []})
    assert plain_reason(openclient.FreeQuotaUsed("x")) == FREE_USED


def test_the_servers_own_daily_call_cap(free_env, monkeypatch, tmp_path):
    monkeypatch.setenv("NML_LLM_KEY", "k")
    _transport(monkeypatch, lambda req: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    b = DailyBudget(usd=1.0, requests=10, path=tmp_path / "b.json", calls=2)
    c = openclient.OpenWeightsClient.compat()
    c.on_call = b.model_call
    c.create_response({"input": []})
    c.create_response({"input": []})
    with pytest.raises(openclient.FreeQuotaUsed):
        c.create_response({"input": []})
    assert b.calls_left() == 0 and b.state()["calls"] == 2
    jobs = Jobs(lambda q: {}, b, 0.0, tmp_path / "jobs", min_calls=1)
    with pytest.raises(Paused, match="free reviews are used up"):
        jobs.submit({})
    assert DailyBudget(path=tmp_path / "c.json", calls=0).calls_left() is None  # no cap: never paused for calls


class Source:
    def __init__(self, name, rows=None, fail=False):
        self.name, self.rows, self.fail, self.asked = name, rows or [], fail, 0

    def available(self):
        return True

    def search(self, query, n):
        self.asked += 1
        if self.fail:
            raise search.SearchError(f"{self.name} is down")
        return self.rows


def test_search_falls_back_caches_and_counts(free_env, monkeypatch):
    down, ddg = Source("tavily", fail=True), Source("ddgs", [{"title": "T", "url": "https://a.example/x", "snippet": "s"},
                                                            {"title": "bad", "url": "javascript:x", "snippet": ""}])
    monkeypatch.setattr(search, "sources", lambda: [down, ddg])
    got = search.search("seattle  vision   zero")
    assert got == {"source": "ddgs", "results": [{"title": "T", "url": "https://a.example/x", "snippet": "s"}]}
    search.search("seattle vision zero")
    assert ddg.asked == 1  # the second answer came from the cache
    seen = []
    tool = search.web_search_tool(lambda q, out: seen.append(q), max_searches=1)
    assert tool.fn(query="a b")["source"] == "ddgs" and "error" in tool.fn(query="c") and seen == ["a b"]
    monkeypatch.setattr(search, "sources", lambda: [])
    assert "no web search source" in search.search("anything new")["error"]


def test_the_desk_on_a_free_model_searches_here_and_flattens_the_datasets(free_env, monkeypatch):
    """No server tools are sent; web_search and the datasets are plain functions, and a search is kept in web."""
    monkeypatch.setattr(O.engineer, "plan", lambda address, letter_client=None: REPORT)
    monkeypatch.setattr(O, "page_text", lambda url: PAGE)
    ds = Tool("seattle_open_data.crashes", "crashes near a point", {"type": "object", "properties": {}, "required": [],
                                                                     "additionalProperties": False}, lambda: {"records": 3})
    monkeypatch.setattr(O, "dataset_tools", lambda city, desk: ({"type": "namespace"}, [ds]))
    monkeypatch.setattr(search, "search", lambda q, n=8: {"source": "ddgs", "results": [
        {"title": "Crash", "url": "https://news.example/x", "snippet": ""}]})
    fc = FakeClient([
        {"id": "0", "output": [call("web_search", {"query": "crash broadway pine"}, "s"),
                               call("seattle_open_data__crashes", {}, "d")], "usage": usage()},
        {"id": "1", "output": [call("investigate", {"address": "Broadway & E Pine, Seattle", "draft_letter": False}, "a")], "usage": usage()},
        {"id": "2", "output": [_finish([{"text": "The corner had 40 injury crashes.", "receipt": "D1"},
                                        {"text": "12 pedestrians were injured there.", "receipt": "D1"},
                                        {"text": "The record shows 40 injury crashes at the corner.", "receipt": "D1"}],
                                       [{"url": "https://news.example/x", "quote": "A pedestrian was hit at Broadway and East Pine"}])], "usage": usage()}])
    fc.server_tools = False
    out = O.run_case("A news story about Broadway & E Pine", "seattle", fc)
    first = fc.payloads[0]
    assert all(t.get("type") == "function" for t in first["tools"]) and "include" in first
    names = {t["name"] for t in first["tools"]}
    assert {"web_search", "seattle_open_data__crashes"} <= names and "tool search" not in first["instructions"]
    assert out["finished"] and out["web"][0]["action"]["query"] == "crash broadway pine"
    assert [s["tool"] for s in out["trace"]][:2] == ["web_search", "seattle_open_data__crashes"]


def test_the_meta_desk_still_sends_its_server_tools(monkeypatch):
    monkeypatch.setattr(O.engineer, "plan", lambda address, letter_client=None: REPORT)
    monkeypatch.setattr(O, "page_text", lambda url: PAGE)
    monkeypatch.setattr(O, "dataset_tools", lambda city, desk: (None, []))
    fc = FakeClient([{"id": "1", "output": [{"type": "message", "content": [{"type": "output_text", "text": "x"}]}],
                      "usage": usage()}] * 4)
    O.run_case("A news story", "seattle", fc)
    assert {"type": "web_search"} in fc.payloads[0]["tools"] and fc.payloads[0]["include"][-1] == "web_search_call.results"
    assert "x_turns_left" not in fc.payloads[0]


def test_a_turn_aware_client_is_told_the_turns_left():
    fc = FakeClient([{"id": str(i), "output": [call("look", {}, f"c{i}")], "usage": usage()} for i in range(3)])
    fc.turn_aware = True
    look = Tool("look", "l", {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                lambda: {"ok": 1})
    run_agent(fc, "muse-spark-1.3", "i", "t", [look], 3, 1.0)
    assert [p["x_turns_left"] for p in fc.payloads] == [3, 2, 1]
    assert json.dumps(openclient.to_chat({**fc.payloads[-1], "tools": [{"name": "finish", "parameters": {}}]}, force_after=0)
                      ).count('"finish"') >= 2


def test_a_refused_key_is_a_setting_to_fix_not_an_abstention(free_env, monkeypatch):
    monkeypatch.setenv("NML_LLM_KEY", "wrong")
    _transport(monkeypatch, lambda req: httpx.Response(401, text='{"error": "Invalid API Key"}'))
    c = openclient.OpenWeightsClient.compat()
    with pytest.raises(openclient.ProviderRefused):
        c.create_response({"input": []})
    assert c.requests == 1 and "refused this server's settings" in plain_reason(openclient.ProviderRefused("x"))


def test_a_malformed_tool_call_is_sampled_again(free_env, monkeypatch):
    monkeypatch.setenv("NML_LLM_KEY", "k")
    answers = [httpx.Response(400, json={"error": {"code": "tool_use_failed", "message": "Failed to call a function"}}),
               httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})]
    _transport(monkeypatch, lambda req: answers.pop(0))
    c = openclient.OpenWeightsClient.compat()
    assert c.create_response({"input": []})["output"][0]["content"][0]["text"] == "ok" and c.requests == 2
