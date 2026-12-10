"""Run the agents on Meta open weights: a client with the MetaClient interface (cached, create_response) that serves
Responses-API agent turns from Muse Spark Open on Baseten's OpenAI-compatible chat endpoint. Requests and answers are
translated both ways, so ask.answer, context.memo and office.run work unchanged. Spend is paid from the Baseten
partner credit and logged in runs/ledger_baseten.jsonl, apart from the Meta budget."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

from .cache import Cache, request_key
from .config import MODELS, SETTINGS
from .cost import TOKEN_USD_PER_M
from .meta_client import IncompleteResponse, output_text

BASE_URL = "https://inference.baseten.co/v1"
MODEL = MODELS["open"]
PRICE = dict(zip(("input", "output"), TOKEN_USD_PER_M[MODELS["open_label"]][:2]))  # one price table: cost.py
FORCE_FINISH_AFTER = 6


FROM_PAYLOAD = "from_payload"


def to_chat(payload: dict, model: str = MODEL, force_after: int | None = FORCE_FINISH_AFTER,
            tool_choice: str = "required", effort: str | None = FROM_PAYLOAD, schema_style: str | None = None) -> dict:
    """A Responses-API agent request as a chat-completions request. tool_choice is what the model is told on an
    ordinary turn ("required" or "auto"); effort is the reasoning_effort sent (the payload's by default, None to send
    none, for models that refuse the field); schema_style "simple" rewrites tool schemas for endpoints that accept
    only a subset of JSON Schema (Gemini)."""
    msgs = [{"role": "system", "content": payload["instructions"]}] if payload.get("instructions") else []
    pending_images: list[dict] = []
    for item in payload.get("input", []):
        kind = item.get("type")
        if kind == "message" and item.get("role") == "user":
            parts = []
            for c in item["content"]:
                if c["type"] == "input_text":
                    parts.append({"type": "text", "text": c["text"]})
                elif c["type"] == "input_image":
                    parts.append({"type": "image_url", "image_url": {"url": c["image_url"]}})
            # text alone is sent as a string: every OpenAI-compatible server takes it, not all take a list of parts
            text_only = all(x["type"] == "text" for x in parts)
            msgs.append({"role": "user", "content": "\n".join(x["text"] for x in parts) if text_only else parts})
        elif kind == "message" and item.get("role") == "assistant":
            text = "".join(c.get("text", "") for c in item.get("content", []))
            msgs.append({"role": "assistant", "content": text})
        elif kind == "function_call":
            call = {"id": item["call_id"], "type": "function",
                    "function": {"name": item["name"], "arguments": item.get("arguments") or "{}"}}
            if msgs and msgs[-1]["role"] == "assistant" and msgs[-1].get("tool_calls") is not None:
                msgs[-1]["tool_calls"].append(call)
            else:
                msgs.append({"role": "assistant", "content": None, "tool_calls": [call]})
        elif kind == "function_call_output":
            out = item["output"]
            if isinstance(out, list):  # tool results with images: text in the tool message, images in a user turn
                text = " ".join(p["text"] for p in out if p["type"] == "input_text")
                pending_images += [{"type": "image_url", "image_url": {"url": p["image_url"]}}
                                   for p in out if p["type"] == "input_image"]
                out = text
            msgs.append({"role": "tool", "tool_call_id": item["call_id"], "content": out})
    if pending_images:
        msgs.append({"role": "user", "content": [{"type": "text", "text": "Images returned by the tools above:"}]
                     + pending_images})
    tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                               "parameters": simple_schema(t["parameters"]) if schema_style == "simple"
                                               else t["parameters"]}}
             for t in payload.get("tools", []) if t.get("type", "function") == "function"]
    body = {"model": model, "messages": msgs, "max_tokens": payload.get("max_output_tokens", 4000)}
    e = (payload.get("reasoning") or {}).get("effort", "low") if effort == FROM_PAYLOAD else effort
    if e:
        body["reasoning_effort"] = e
    fmt = ((payload.get("text") or {}).get("format") or {})
    if fmt.get("type") == "json_schema":  # a structured answer (claimcheck): the chat API's response_format
        schema = simple_schema(fmt["schema"]) if schema_style == "simple" else fmt["schema"]
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": fmt.get("name", "answer"), "schema": schema, "strict": bool(fmt.get("strict"))}}
    if tools:
        calls = sum(1 for i in payload.get("input", []) if i.get("type") == "function_call")
        names = {t["function"]["name"] for t in tools}
        # Spark Open, required to call a tool every turn, keeps reading; after force_after calls it must finish, and
        # an agent with a commit step (the gated analyst) is made to commit before it can finish
        committed = any(i.get("type") == "function_call" and i.get("name") == "commit_design"
                        for i in payload.get("input", []))
        step = "commit_design" if "commit_design" in names and not committed else "finish"
        if payload.get("x_next_tool") in names:  # the governor's choice: the next missing required tool (adapter A1)
            step = payload["x_next_tool"]
        # a client that knows the turns left (x_turns_left) also forces the step on the last turn, so a run with a
        # high force_after still ends with its finish call rather than running out of turns
        force = (bool(force_after) and calls >= force_after) or payload.get("x_turns_left", 99) <= 1
        choice = ({"type": "function", "function": {"name": step}} if force and step in names else tool_choice)
        body |= {"tools": tools, "tool_choice": choice}
    return body


def simple_schema(schema):
    """A JSON schema in the subset every OpenAI-compatible endpoint accepts: no additionalProperties or strict, and
    a nullable type list (["string", "null"]) as its one non-null type."""
    if isinstance(schema, list):
        return [simple_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k in ("additionalProperties", "strict"):
            continue
        if k == "type" and isinstance(v, list):
            kinds = [t for t in v if t != "null"]
            out["type"] = kinds[0] if kinds else "string"
            if "null" in v:
                out["nullable"] = True
            continue
        out[k] = simple_schema(v) if isinstance(v, (dict, list)) else v
    return out


def from_chat(js: dict) -> dict:
    """A chat-completions answer as a Responses-API response (function calls, text, reasoning summary, usage)."""
    msg = js["choices"][0]["message"]
    output = []
    if msg.get("reasoning_content"):
        output.append({"type": "reasoning", "summary": [{"type": "summary_text", "text": msg["reasoning_content"][:1500]}]})
    for tc in msg.get("tool_calls") or []:
        output.append({"type": "function_call", "call_id": tc["id"], "name": tc["function"]["name"],
                       "arguments": tc["function"].get("arguments") or "{}"})
    if msg.get("content"):
        output.append({"type": "message", "role": "assistant",
                       "content": [{"type": "output_text", "text": msg["content"]}]})
    u = js.get("usage") or {}
    cut = js["choices"][0].get("finish_reason") == "length"  # stopped by the token limit: not a complete answer
    return {"status": "incomplete" if cut else "completed", **({"incomplete_details": {"reason": "max_output_tokens"}}
                                                                 if cut else {}), "output": output,
            "usage": {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0),
                      "input_tokens_details": {"cached_tokens": (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)}}}


# OpenAI-compatible services with a free tier (FREE_TIER.md). The model names are defaults that were offered free
# when this was written; free models come and go, so NML_LLM_MODEL overrides them. "schema": "simple" for endpoints
# that take only a subset of JSON Schema in tool definitions; "effort": the reasoning_effort sent (None: none).
PRESETS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b", "key_env": "GROQ_API_KEY",
             "effort": "low"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-oss-120b:free",
                   "key_env": "OPENROUTER_API_KEY", "effort": None},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash",
               "key_env": "GEMINI_API_KEY", "effort": "low", "schema": "simple"},
}
COMPAT_FORCE_AFTER = 12  # tool calls before a free model is made to finish (the desk needs more than Spark Open's 6)
BAD_GENERATION = re.compile(r"tool_use_failed|failed_generation|Failed to call a function|output_parse_failed|"
                            r"[Tt]ool call validation failed", re.I)
DAILY_WORDS = re.compile(r"per[ _-]?day|daily|\bRPD\b|\bTPD\b|free-models-per-day|PerDay", re.I)


class ProviderRefused(RuntimeError):
    """The free provider refused this server's key or model (401, 403, 404): a setting to fix, not a busy service."""


class FreeQuotaUsed(RuntimeError):
    """The free provider's daily allowance, or this server's own daily cap on model calls, is used up: no retry helps
    before tomorrow, so the job stops with a plain message (jobs.plain_reason) instead of waiting."""


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return float(r.headers.get("retry-after") or "")
    except ValueError:
        return None


class OpenWeightsClient:
    """Drop-in for MetaClient in the agent loop; every answer comes from a Meta open-weights model: Muse Spark Open
    on Baseten (default) or Muse Glimmer on Modal (glimmer()); or, with compat(), from any OpenAI-compatible endpoint
    (a free tier: Groq, OpenRouter, Gemini), set by environment variables."""

    tool_choice = "required"
    effort = FROM_PAYLOAD
    schema_style = None
    requests = 0
    on_call = None

    def __init__(self, ledger: Path | None = None, base_url: str = BASE_URL, model: str = MODEL,
                 key_env: str = "BASETEN_API_KEY", auth: str = "Api-Key", price: dict | None = PRICE,
                 force_finish_after: int = FORCE_FINISH_AFTER):
        self.cache = Cache(SETTINGS.cache_dir, replay=SETTINGS.replay)
        self.ledger = ledger or SETTINGS.runs_dir / "ledger_baseten.jsonl"
        self.base_url, self.model, self.key_env, self.auth, self.price = base_url, model, key_env, auth, price
        self.spent = 0.0
        self.force_finish_after = force_finish_after
        self.requests = 0  # HTTP requests made to the model server by this client (a free tier counts these)
        self.on_call = None  # compat(): called before each request; False means today's cap is used (FreeQuotaUsed)

    @classmethod
    def compat(cls, on_call=None) -> "OpenWeightsClient":
        """The OpenAI-compatible client the environment describes (NML_PROVIDER=openai-compat):
        NML_LLM_PRESET   groq, openrouter or gemini: fills in the three below (each may still be set to override);
        NML_LLM_BASE_URL the endpoint's base URL (…/v1), NML_LLM_MODEL the model id,
        NML_LLM_KEY      the API key (else the preset's own variable, e.g. GROQ_API_KEY);
        NML_LLM_TOOL_CHOICE (required | auto), NML_LLM_FORCE_AFTER (tool calls before it must finish; 0: never),
        NML_LLM_REASONING_EFFORT (low | medium | high | none). Prices are taken as 0: free tiers bill nothing, and a
        daily cap on calls (budget.DailyBudget) stands in for the dollar cap."""
        name = os.environ.get("NML_LLM_PRESET", "").strip().lower()
        if name and name not in PRESETS:
            raise RuntimeError(f"NML_LLM_PRESET must be one of {', '.join(PRESETS)}, not {name!r}")
        pre = PRESETS.get(name, {})
        base = (os.environ.get("NML_LLM_BASE_URL") or pre.get("base_url") or "").rstrip("/")
        model = os.environ.get("NML_LLM_MODEL") or pre.get("model")
        if not base or not model:
            raise RuntimeError("NML_PROVIDER=openai-compat needs NML_LLM_PRESET (groq, openrouter or gemini), or "
                               "NML_LLM_BASE_URL and NML_LLM_MODEL")
        key_env = "NML_LLM_KEY" if os.environ.get("NML_LLM_KEY") or not pre.get("key_env") else pre["key_env"]
        force = os.environ.get("NML_LLM_FORCE_AFTER")
        c = cls(ledger=SETTINGS.runs_dir / "ledger_free.jsonl", base_url=base, model=model, key_env=key_env,
                auth="Bearer", price=None, force_finish_after=int(force) if force else COMPAT_FORCE_AFTER)
        c.tool_choice = os.environ.get("NML_LLM_TOOL_CHOICE", "required").strip().lower() or "required"
        e = os.environ.get("NML_LLM_REASONING_EFFORT")
        c.effort = (None if e.strip().lower() in ("", "none", "off") else e.strip().lower()) if e is not None \
            else pre.get("effort")
        c.schema_style = pre.get("schema") or os.environ.get("NML_LLM_SCHEMA") or None
        c.server_tools = False  # no web_search or tool_search on the server: search.py stands in (client-side)
        c.turn_aware = True  # run_agent tells it the turns left, so the last turn is made to finish
        c.preset = name or "custom"
        c.on_call = on_call
        return c

    def label(self) -> str:
        """The model as a visitor should read it: "openai/gpt-oss-120b on api.groq.com"."""
        from urllib.parse import urlparse
        return f"{self.model} on {urlparse(self.base_url).hostname}"

    @classmethod
    def glimmer(cls) -> "OpenWeightsClient":
        """Muse Glimmer on the Modal endpoint (GLIMMER_URL); billed by GPU time, so token cost is logged as 0."""
        url = os.environ.get("GLIMMER_URL", "").rstrip("/")
        if not url:
            raise RuntimeError("GLIMMER_URL is not set: deploy nearmisslens/glimmer_modal.py and put its URL in .env")
        return cls(ledger=SETTINGS.runs_dir / "ledger_modal.jsonl", base_url=f"{url}/v1", model=MODELS["glimmer"],
                   key_env="GLIMMER_API_KEY", auth="Bearer", price=None)

    def create_response(self, payload: dict) -> dict:
        key = os.environ.get(self.key_env)
        if not key:
            raise RuntimeError(f"{self.key_env} is not set (put it in .env)")
        body = to_chat(payload, self.model, self.force_finish_after, self.tool_choice, self.effort, self.schema_style)
        for attempt in range(8):
            if self.on_call is not None and not self.on_call():
                raise FreeQuotaUsed("this server's daily limit on model calls is reached")
            self.requests += 1
            # Modal answers long requests with a 303 to a result URL; a cold start returns 503 while the model loads
            try:
                with httpx.Client(timeout=900, follow_redirects=True) as c:
                    r = c.post(f"{self.base_url}/chat/completions", json=body,
                               headers={"Authorization": f"{self.auth} {key}"})
            except httpx.TransportError:
                if attempt == 7:
                    raise
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            if r.status_code == 200:
                js = r.json()
                if not js.get("choices"):  # some gateways answer 200 with an error object
                    raise IncompleteResponse(f"{self.base_url}: no choices in the answer: {str(js)[:300]}")
                return from_chat(js)
            wait = _retry_after(r)
            if r.status_code == 429 and (DAILY_WORDS.search(r.text) or (wait or 0) > 120):
                # a free tier's daily allowance: waiting minutes will not help, so say so now
                raise FreeQuotaUsed(f"{self.base_url}: the free tier's daily allowance is used up: {r.text[:200]}")
            if getattr(self, "preset", None):
                print(f"{time.strftime('%H:%M:%S')} {self.base_url} HTTP {r.status_code}: {r.text[:160]}", flush=True)
                if r.status_code in (401, 403, 404):
                    raise ProviderRefused(f"{self.base_url} HTTP {r.status_code}: {r.text[:200]}")
                if r.status_code == 400 and BAD_GENERATION.search(r.text) and attempt < 3:
                    continue  # the model wrote a malformed tool call (Groq: tool_use_failed); a new sample usually works
            if r.status_code not in (303, 408, 429, 500, 502, 503, 504):
                break
            time.sleep(min(60, wait if wait is not None else 5 * 2 ** attempt))
        raise IncompleteResponse(f"{self.base_url} HTTP {r.status_code}: {r.text[:300]}")

    def cached(self, namespace: str, request: dict, run, cost_fn, estimate_usd: float, what: str,
               require_text: bool = False, complete=None) -> dict:
        served = "baseten" if self.base_url == BASE_URL else self.base_url  # keeps earlier Baseten cache keys valid
        req = {**request, "model": self.model, "served_by": served, "force_finish_after": self.force_finish_after}
        if getattr(self, "preset", None):  # a free endpoint's settings change its answers, so they are in its key
            req["compat"] = {"tool_choice": self.tool_choice, "effort": self.effort, "schema": self.schema_style}
        k = request_key(f"open_{namespace}", req)
        hit = self.cache.get(f"open_{namespace}", k)
        if hit is not None:
            return hit
        before = self.requests
        result = run()
        u = result.get("usage") or {}
        usd = self.usd(u)
        self.spent += usd
        Path(self.ledger).parent.mkdir(parents=True, exist_ok=True)  # a fresh copy has no runs folder yet
        with open(self.ledger, "a") as f:
            f.write(json.dumps({"t": time.time(), "model": self.model, "usd": round(usd, 6), "what": what,
                                "requests": self.requests - before, **u}) + "\n")
        done = complete(result) if complete else result.get("status") == "completed"
        if not done or (require_text and not output_text(result).strip()):  # never cache a cut or empty answer
            raise IncompleteResponse(f"{what}: status={result.get('status')!r}, details={result.get('incomplete_details')}")
        self.cache.put(f"open_{namespace}", k, result)
        return result

    def usd(self, usage: dict) -> float:
        """What a call costs at this server's token prices (0 for GPU-time billing, which is not measured here)."""
        if not self.price:
            return 0.0
        return (usage.get("input_tokens", 0) * self.price["input"]
                + usage.get("output_tokens", 0) * self.price["output"]) / 1e6

    def check_budget(self, estimate_usd: float, what: str) -> None:
        return None


_SHARED: dict = {}


def free_client(on_call=None) -> "OpenWeightsClient":
    """The process's one OpenAI-compatible client (NML_PROVIDER=openai-compat), so every role in a run counts its
    requests together; on_call, when given, is attached (the server's daily call cap)."""
    c = _SHARED.get("compat")
    if c is None:
        c = _SHARED["compat"] = OpenWeightsClient.compat()
    if on_call is not None:
        c.on_call = on_call
    return c


def desk_client():
    """The client for the tool-using agents (the desk, the finder, a review's main loop, intake, the model-read
    check): Muse Spark on the Meta API, or the free provider's model with NML_PROVIDER=openai-compat."""
    from .config import provider
    if provider() == "openai-compat":
        return free_client()
    from .meta_client import MetaClient
    return MetaClient(SETTINGS)


def chat_client():
    """The client for chat-only calls (letters, the red team, corner answers): Muse Spark Open on Baseten, or the
    free provider's model with NML_PROVIDER=openai-compat."""
    from .config import provider
    return free_client() if provider() == "openai-compat" else OpenWeightsClient()
