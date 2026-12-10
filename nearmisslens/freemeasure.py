"""The free path, checked and measured (FREE_TIER.md, steps 2 to 4).

    nml free-check                 is the free provider set up? one plain call, one tool call, one structured answer
                                   and one web search, each reported with what failed and what to change
    nml free-measure reviews       the published review set (T28's seven proposals) on the free model
    nml free-measure checks        the published check set (T25's twelve inputs) on the free model

A measurement runs the same entry points as the live page (review.review, check.check) with the free provider's
client in every role, and scores the results with the same rules as the Muse Spark runs (review.run_summary,
check_runs.summary). It adds what a free tier is limited by: model requests per case. Results go to
validation/results/free/, one file per model and set, and validation/FREE_RESULTS.md is written from them; the Muse
Spark results (validation/results/bench/, docs/data/) are read for comparison and never written. A run resumes from
the cases already saved, so a daily allowance that runs out part-way is picked up the next day."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from statistics import mean

from .config import ROOT, portable, provider
from .evaluate import RESULTS_DIR

FREE_DIR = RESULTS_DIR / "free"
REPORT = ROOT / "validation" / "FREE_RESULTS.md"
SETS = {"reviews": "T28", "checks": "T25"}
# a case stopped by a public data server (not the model): reported apart, so an outage is not read as the model's
OUTAGE = re.compile(r"RemoteProtocolError|ConnectError|ConnectTimeout|ReadTimeout|ReadError|could not be reached|"
                    r"did not answer|HTTP 5\d\d", re.I)


def outage(case: dict) -> bool:
    return case.get("status") != "published" and bool(OUTAGE.search(str(case.get("reason") or "")))


def _client():
    if provider() != "openai-compat":
        raise RuntimeError("set NML_PROVIDER=openai-compat (and NML_LLM_PRESET, NML_LLM_KEY): see FREE_TIER.md")
    from .openclient import free_client
    return free_client()


def doctor() -> list[tuple[str, bool, str]]:
    """(step, passed, detail) for each part of the free setup; nothing is cached, so every call is a real one."""
    from . import opendata, search
    out: list[tuple[str, bool, str]] = []
    city = next(iter(opendata.load_cities()), {}).get("name") or "the city"  # any registry city: no place is named here
    try:
        c = _client()
    except RuntimeError as e:
        return [("settings", False, str(e))]
    key = os.environ.get(c.key_env)
    out.append(("settings", bool(key), f"{c.label()}; key in {c.key_env}" + ("" if key else " is NOT set")))
    if not key:
        return out

    def ask(payload: dict) -> dict:
        return c.create_response({"model": c.model, "max_output_tokens": 400, "reasoning": {"effort": "low"},
                                  **payload})
    user = lambda text: [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}]
    from .meta_client import output_text
    try:
        r = ask({"instructions": "Answer in one word.", "input": user("Say ok.")})
        out.append(("plain answer", bool(output_text(r).strip()), repr(output_text(r).strip()[:60])))
    except Exception as e:  # each step reports its own failure and the next still runs
        out.append(("plain answer", False, f"{type(e).__name__}: {str(e)[:300]}"))
        return out
    tool = {"type": "function", "name": "finish", "description": "Report the city.",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"],
                           "additionalProperties": False}}
    try:
        r = ask({"instructions": "Call finish.", "tools": [tool], "input": user(f"The city is {city}. Call finish.")})
        calls = [o for o in r["output"] if o["type"] == "function_call"]
        ok = bool(calls) and city.lower() in (calls[0].get("arguments") or "").lower()
        out.append(("tool call", ok, calls[0]["arguments"] if calls else "the model answered without calling the "
                    "tool: try NML_LLM_TOOL_CHOICE=required, or another model"))
    except Exception as e:
        out.append(("tool call", False, f"{type(e).__name__}: {str(e)[:300]} (try NML_LLM_TOOL_CHOICE=auto, or "
                    "NML_LLM_REASONING_EFFORT=none)"))
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"], "additionalProperties": False}
    try:
        r = ask({"instructions": "Return JSON.", "input": user("How many wheels has a bicycle?"),
                 "text": {"format": {"type": "json_schema", "name": "answer", "schema": schema, "strict": True}}})
        n = json.loads(output_text(r)).get("n")
        out.append(("structured answer", n == 2, f"n = {n!r}"))
    except Exception as e:
        out.append(("structured answer", False, f"{type(e).__name__}: {str(e)[:200]} (only the model-read claim "
                    "check needs this; it then says 'check unavailable' and nothing else changes)"))
    names = [s.name for s in search.sources()]
    if not names:
        out.append(("web search", False, "no source: set TAVILY_API_KEY, or run uv sync --extra free for ddgs"))
    else:
        got = search.search(f"{city} transportation department street safety projects", n=3)
        out.append(("web search", bool(got.get("results")), got.get("error") or
                    f"{got['source']}: {len(got['results'])} results (sources in order: {', '.join(names)})"))
    out.append(("requests made", True, f"{c.requests} to {c.base_url}"))
    return out


def _slug(c) -> str:
    return re.sub(r"[^a-z0-9]+", "_", f"{getattr(c, 'preset', 'custom')}_{c.model}".lower()).strip("_")


def results_path(which: str, c=None) -> Path:
    return FREE_DIR / f"{_slug(c or _client())}_{which}.json"


def _spec(which: str) -> dict:
    return json.loads((ROOT / "validation" / "experiments" / f"{SETS[which]}.json").read_text())


def _inputs(which: str, sp: dict) -> list[dict]:
    if which == "reviews":
        from . import review
        return review.registered_inputs(sp)
    return sp["inputs"]


def _run_one(which: str, inp: dict, sp: dict, c) -> dict:
    if which == "reviews":
        from . import review
        r = review.review(inp["proposal"], inp["city"], c, c, c, budget_usd=sp["budget_usd"])
        return {"id": inp["id"], "city_id": inp["city"], "source": inp.get("source"), **r}
    from . import check
    r = check.check(inp["input"], inp["city"], kind=inp["kind"], budget_usd=sp["budget_usd"], client=c,
                    letter_client=c, model_check_client=c)
    return {"id": inp["id"], "control": inp.get("control"), **r}


def run(which: str, limit: int | None = None, rerun: tuple[str, ...] = ()) -> dict:
    """Run the set's cases not yet saved (at most `limit` this time), saving after each; stops cleanly when the free
    tier's daily allowance runs out."""
    from . import orchestrator
    from .openclient import FreeQuotaUsed, ProviderRefused
    if which not in SETS:
        raise ValueError(f"the set is one of {', '.join(SETS)}")
    c, sp = _client(), _spec(which)
    os.environ["NML_ASOF"] = sp["asof"]  # the records' date the Muse Spark run read, so both read the same record
    path = results_path(which, c)
    saved = json.loads(path.read_text()) if path.exists() else {}
    # a crash is run again, and so is a case named in rerun (e.g. one a public data server's outage stopped)
    done = {r["id"]: r for r in saved.get("cases", []) if r.get("status") != "error" and r["id"] not in rerun}
    cases, ran, stopped = [], 0, None
    for inp in _inputs(which, sp):
        if inp["id"] in done:
            cases.append(done[inp["id"]])
            continue
        if stopped or (limit is not None and ran >= limit):
            continue
        before, t0 = c.requests, time.time()
        try:
            r = _run_one(which, inp, sp, c)
        except FreeQuotaUsed as e:
            stopped = f"the daily allowance ran out at {inp['id']}: {e}"
            continue
        except ProviderRefused:  # a wrong key or model name: every case would fail the same way
            raise
        except Exception as e:  # a failure is a result of the free path, and the run goes on
            r = {"id": inp["id"], "status": "error", "reason": f"{type(e).__name__}: {e}"[:300],
                 "seconds": round(time.time() - t0, 1)}
        if str(r.get("reason") or "").startswith("ProviderRefused"):
            raise ProviderRefused(r["reason"])
        if str(r.get("reason") or "").startswith("FreeQuotaUsed"):  # check.check reports it as an error result
            stopped = f"the daily allowance ran out at {inp['id']}"
            continue
        r["model_requests"] = c.requests - before
        cases.append(r)
        ran += 1
        print(inp["id"], r.get("status"), r.get("verdict") or "", f"{r['model_requests']} requests",
              f"{r.get('seconds')} s", flush=True)
        _write(path, which, c, sp, cases)
    out = {"set": which, "spec": SETS[which], "model": c.label(), "cases": cases, "stopped": stopped}
    if cases:
        _write(path, which, c, sp, cases)
    report()
    return out


def _write(path: Path, which: str, c, sp: dict, cases: list[dict]) -> None:
    from . import orchestrator
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"set": which, "spec": SETS[which], "model": c.label(), "preset": getattr(c, "preset", None),
            "base_url": c.base_url, "asof": sp["asof"], "updated": time.strftime("%Y-%m-%d"), "cases": cases}
    path.write_text(orchestrator.redact(portable(json.dumps(body, indent=1, default=str))))


def summary(res: dict) -> dict:
    """The Muse Spark run's own rule and metrics, measured on the free run's cases, plus requests per case."""
    from . import check_runs, review
    which, cases = res["set"], res["cases"]
    sp = _spec(which)
    base = {"id": SETS[which], "cases": [c for c in cases if c.get("status") != "error"]}
    s = review.run_summary(base, sp) if which == "reviews" else check_runs.summary(base, SETS[which])
    s.pop("met", None), s.pop("rule_met", None)  # a dollar rule means nothing at $0; the counts are compared instead
    for k in ("mean_usd", "total_usd"):
        s.pop(k, None)
    req = [int(c.get("model_requests") or 0) for c in cases if c.get("model_requests")]
    s.update(errors=sum(c.get("status") == "error" for c in cases), data_outages=sum(outage(c) for c in cases),
             cases_run=len(cases),
             cases_in_set=len(_inputs(which, sp)),
             requests_mean=round(mean(req), 1) if req else None, requests_max=max(req) if req else None,
             requests_total=sum(req))
    return s


def muse_spark(which: str) -> dict:
    """The saved Muse Spark run's summary, for the comparison column (read only)."""
    from . import check_runs, review
    p = RESULTS_DIR / "bench" / f"experiment_{SETS[which]}.json"
    if not p.exists():
        return {}
    res = json.loads(p.read_text())
    return review.run_summary(res, _spec(which)) if which == "reviews" else check_runs.summary(res, SETS[which])


ROWS = {"reviews": [("published", "Memos published"), ("on_proposed_corner", "On the proposed corner"),
                    ("red_team_ran", "Red team ran"), ("objections_kept", "Objections kept (facts checked)"),
                    ("memos_with_3_objections", "Memos with 3 or more objections"), ("mean_seconds", "Mean seconds")],
        "checks": [("published_real", "Real inputs published"), ("quotes_published", "Quotes published"),
                   ("quotes_verified", "Quotes verified on their page"), ("plates_published", "Plates published"),
                   ("offtopic_published", "Off-topic control published"),
                   ("false_claim_consistent", "False claim passed as consistent"), ("mean_seconds", "Mean seconds")]}


def report() -> Path | None:
    """validation/FREE_RESULTS.md from every saved free run, beside the Muse Spark numbers they are compared with."""
    files = sorted(FREE_DIR.glob("*.json")) if FREE_DIR.exists() else []
    if not files:
        return None
    L = ["# Free-tier results (generated by `nml free-measure`; do not edit)", "",
         "The published case sets run on a free model through `NML_PROVIDER=openai-compat` (FREE_TIER.md, step 4), "
         "scored by the same code as the Muse Spark runs. The Muse Spark column is the saved registered run, read "
         "only. These numbers describe the free model; none of the README's or EVIDENCE.md's numbers change.", ""]
    for f in files:
        res = json.loads(f.read_text())
        which, s, ms = res["set"], summary(res), muse_spark(res["set"])
        L += [f"## {which.capitalize()} ({res['spec']}) on {res['model']}", "",
              f"Records as of {res['asof']}; {s['cases_run']} of {s['cases_in_set']} cases run "
              f"({s['errors']} errors, {s['data_outages']} stopped by a public data server's outage, not by the "
              f"model); last updated {res.get('updated')}. File: `{portable(str(f))}`", "",
              "| | Free model | Muse Spark |", "|---|---|---|"]
        for k, label in ROWS[which]:
            L.append(f"| {label} | {s.get(k)} | {ms.get(k)} |")
        L += [f"| Model requests per case (mean / max) | {s['requests_mean']} / {s['requests_max']} | n/a |",
              f"| Model requests in all | {s['requests_total']} | n/a |", ""]
        if which == "reviews":
            v = {c["id"]: c.get("verdict") for c in json.loads((RESULTS_DIR / "bench" / f"experiment_{SETS[which]}.json")
                                                                  .read_text())["cases"]} if ms else {}
            same = [c for c in res["cases"] if c.get("status") == "published" and v.get(c["id"]) == c.get("verdict")]
            L += [f"Same verdict as Muse Spark on {len(same)} of "
                  f"{sum(c.get('status') == 'published' for c in res['cases'])} published memos "
                  "(the verdict is set by code from the record, so a difference means the model registered the "
                  "proposal or the corner differently).", ""]
        L += ["| Case | Status | Requests | Why not published |", "|---|---|---|---|"]
        for c in res["cases"]:
            why = ("**data server outage, not the model:** " if outage(c) else "") + \
                str(c.get("reason") or "").replace("|", "/")[:160]
            L.append(f"| {c['id']} | {c.get('status')}{' (' + c['verdict'] + ')' if c.get('verdict') else ''} | "
                     f"{c.get('model_requests', '')} | {why} |")
        L.append("")
    REPORT.write_text("\n".join(L))
    return REPORT
