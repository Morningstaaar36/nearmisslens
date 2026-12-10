# Running NearMissLens on free tiers

**Status: built (steps 1 to 7 below); the measurement (step 4) is part-way: 5 of 7 reviews run on Groq, the checks not yet ([section 10](#10-first-measurements-groq-december-2026)).** This file describes how the live backend runs at zero cost, what that costs in capacity and quality, and how to set it up ([section 9](#9-set-it-up)). The default deployment (Meta Muse Spark on Modal) is unchanged: `NML_PROVIDER` defaults to `meta`, and the Meta path's requests and cache keys are the same as before.

Free-tier limits below come from third-party summaries and change often. Check each provider's own page before relying on a number.

## 1. Goal and honest scope

- **Goal:** a public demo whose backend costs nothing to host or run.
- **What "free" means here:** a few live reviews per day, not production traffic. The saved cases on the static site are already free and stay that way.
- **What does not carry over:** every published number in the README and `EVIDENCE.md` (cases published, quotes verified, and so on) was measured with Muse Spark. A different model needs a re-run before any of those claims can be repeated for it.

## 2. What is free already

| Part | Cost | Notes |
|---|---|---|
| Static site (`docs/`) on GitHub Pages | Free | Saved cases, methodology, export and share links all work with no backend. |
| Verification gates (numbers and quotes checked in code) | Free | Model-agnostic. They run on whatever the model returns. |
| Portable results (link, PDF, CSV, JSON) | Free | Client-side only. |

Only the live backend (new reviews, claim checks, project search) costs money.

## 3. How the code is coupled to the model

| Path | Used for | Coupling |
|---|---|---|
| `openclient.py` (`OpenWeightsClient`) | Memo, red-team objections, letters, corner answers | Already translates the agent's Responses-style turns into OpenAI-compatible `/chat/completions`. Base URL, model, key variable, auth scheme and price table are constructor arguments. |
| `meta_client.py` | Desk, finder, orchestrator, check | Uses Meta's server-side `web_search` and `tool_search` tools and encrypted reasoning items. |

So the swap has two very different parts:

1. **Chat-only calls:** configuration. A new provider entry in `openclient.py` plus its key variable.
2. **Tool-using calls:** engineering. A client-side search tool must replace Meta's, and the loops in `agent.py`, `orchestrator.py` and `finder.py` must run without the encrypted reasoning replay.

## 4. Proposed architecture

```
 GitHub Pages (static, free)
        │  fetch, CORS-restricted
        ▼
 Free host: Render free web service (Docker)  ──►  Free LLM endpoint (OpenAI-compatible)
        │                                          Gemini / Groq / OpenRouter :free
        ├──► Free search API (Tavily free, or ddgs as a fallback)
        └──► Ephemeral disk (state is a cache, not a record)
```

### 4.1 Hosting

- **Recommended for a demo: Render free web service.** Run `nml app` in a Docker container.
- Third-party reports: roughly 0.1 CPU, 512 MB RAM, spin-down after about 15 minutes idle, about one minute to wake, and an ephemeral disk.
- Measured here: the server idles at about 22 MB and peaks near 142 MB after importing numpy, pandas, scipy and opencv. Memory during a real job is **not measured yet**.
- **Alternatives:** Google Cloud Run (free allowance, needs a card, and CPU must stay allocated for background jobs), Oracle Always Free (generous, but capacity is hard to get and idle instances can be reclaimed), running locally with `uv run nml app`.

Required code changes for hosting (small):

- Read `PORT` from the environment in `serve()`.
- Add a `Dockerfile` and a `render.yaml`.
- Treat disk as ephemeral: job state and caches may vanish after a restart, so the page must already handle "job not found" with a retry (it does, since the retry work).

### 4.2 Model

Order of preference, all through the OpenAI-compatible translator:

| Provider | Free tier | Caveat |
|---|---|---|
| Groq | Hosted open models, no card (per most sources) | Daily request and token caps. Reports on exact numbers conflict. |
| OpenRouter `:free` models | About 50 requests a day, about 1,000 with a one-time $10 credit purchase | Free models come and go. |
| Google Gemini API | Free tier with no card | Free-tier prompts may be used to improve Google's products. Fine for public data, but `PRIVACY.md` must say so. |

A single review is an agent loop with many model turns. At 50 requests a day, that is a handful of reviews a day at best. **Measure the requests per review before choosing a provider.**

### 4.3 Web search for the desk

| Option | Free allowance | Caveat |
|---|---|---|
| Tavily | About 1,000 credits a month, no card (per most sources) | Hard monthly ceiling. |
| `ddgs` (DuckDuckGo) | Unlimited in practice | Unofficial scraper. Can break or be blocked without notice. |
| Brave Search API | About $5 of credit a month | Needs a card on file. |

Design: a `SearchTool` interface with a Tavily implementation first and `ddgs` as the fallback, so the desk can swap sources without touching the verification gates.

## 5. Build order

Each step is shippable on its own and leaves the Meta path intact. What was built is noted under each step.

1. **Provider setting.** Add `NML_PROVIDER` (`meta` default, `openai-compat`). Add `NML_LLM_BASE_URL`, `NML_LLM_MODEL` and `NML_LLM_KEY` as inputs to `OpenWeightsClient`. No behaviour change by default.
   - *Done.* `config.provider()`; `OpenWeightsClient.compat()` reads the variables, plus `NML_LLM_PRESET` (`groq`, `openrouter`, `gemini`), `NML_LLM_TOOL_CHOICE`, `NML_LLM_FORCE_AFTER` and `NML_LLM_REASONING_EFFORT`. `openclient.desk_client()` and `chat_client()` pick the client by provider for the server and the CLI.
2. **Chat-only calls on the free provider.** Memo, red team, letter, corner answers. Compare against the saved cases.
   - *Done, comparison pending.* Every role uses the one free client (so a run's requests count together). The translator now sends text as plain strings, drops an empty system message, maps structured answers to `response_format`, can leave out `reasoning_effort`, and can simplify tool schemas (Gemini). The comparison is step 4.
3. **Client-side search tool.** Implement `SearchTool`, wire it into the desk, finder and check loops, and drop the encrypted-reasoning replay for the open path.
   - *Done.* `nearmisslens/search.py`: Tavily, then `ddgs`, cached, at most 6 searches a case. The desk, the finder and the T24 baseline get a `web_search` function (same name as Meta's, so their instructions hold); the city's datasets become plain tools (`<city>_open_data__<dataset>`). Encrypted reasoning was already absent on this path (`from_chat` makes none, so `replay_items` replays none). A free model is told the turns left and made to finish on its last turn.
4. **Measure.** Run the published case set on the free model. Record how many cases publish, how many quotes verify, and requests per review. Publish these as a separate results file. Do not edit the Muse Spark numbers.
   - *Tooling done; the run needs a key.* `nml free-check` tests the setup; `nml free-measure reviews` (T28's 7 proposals) and `nml free-measure checks` (T25's 12 inputs) score the free model with the Muse Spark runs' own summaries and add requests per case. Results: `validation/results/free/<model>_<set>.json` and `validation/FREE_RESULTS.md`. A run resumes, so a daily allowance that runs out part-way continues the next day.
5. **Hosting files.** `Dockerfile`, `render.yaml`, `PORT` support, and a note on cold starts in the page's status text.
   - *Done.* Built and run locally at Render's free size (512 MB, 0.1 CPU, emulated amd64): 140 MB idle, **163 MB at most while investigating a new corner** (no model; 122 s at 0.1 CPU), so memory is not the limit. Start-up took about 90 s at 0.1 CPU under emulation. The page says "Waking the live server" after 6 s. A review's memory with a real model is still to be measured.
6. **Rate-limit guardrails.** A daily request counter beside the existing dollar budget (`NML_DAILY_USD`), with a plain "today's free reviews are used up, try the saved cases" message.
   - *Done.* `NML_DAILY_MODEL_CALLS` counts every request to the model; a job does not start with fewer than `NML_REVIEW_CALLS` (default 25) left. A provider's own daily-limit answer (429 naming a daily limit, or a long `Retry-After`) stops the job at once with the same message; a per-minute limit is waited out. A refused key or model (401, 403, 404) says the server's settings are wrong.
7. **Docs.** Update `PRIVACY.md` (providers, free-tier training caveat), the README's model statement, and `CHANGELOG.md`.
   - *Done.* The page also shows which model answers and the training caveat under the task bar when the server runs a free model.

## 6. Risks

- **Quality drop.** Smaller free models will likely produce more refused or unpublishable cases. The gates keep wrong output from shipping, so the likely failure is "refuse more", not "state more wrong things". That is a hypothesis until step 4 measures it.
- **Free tiers move.** Limits and eligibility change without notice. Keep provider settings in environment variables, not code.
- **Privacy.** Some free tiers train on prompts. Inputs here are public data and news pages, but a visitor could type anything into a free-text box. Say so in the page.
- **Cold starts.** The first request after idle can take about a minute on a free host. The loading and retry states already cover this.
- **Search scraping.** `ddgs` is unofficial and can stop working. Treat it as a fallback only.

## 7. Cheapest honest alternatives

If the full free path is too thin:

- **Hybrid:** free hosting, Meta key kept, a low daily cap. At the default of roughly 8 cents a review, $1 a day is about a dozen reviews.
- **Bring your own key:** saved cases free for everyone, and live reviews use the visitor's own key, held in the browser only.

## 8. Decision checklist

- [ ] Is the live backend for a demo or for the long term?
- [ ] Which free provider (Groq, OpenRouter or Gemini) after measuring requests per review?
- [ ] Is a lower publish rate acceptable, with the new numbers shown separately?
- [ ] Who owns the hosting account and the API keys?

## 9. Set it up

### Locally (about 10 minutes)

1. Get a free model key. Groq: sign in at console.groq.com, open **API Keys**, create one. (OpenRouter: openrouter.ai/keys. Gemini: aistudio.google.com/apikey.)
2. Optional but better: a Tavily key at app.tavily.com (free, no card). Without it, search uses DuckDuckGo (`uv sync --extra free`).
3. Put them in `.env` (never committed; `.env.example` lists every variable):
   ```bash
   NML_PROVIDER=openai-compat
   NML_LLM_PRESET=groq
   NML_LLM_KEY=gsk_...
   TAVILY_API_KEY=tvly-...
   ```
4. Check the setup, then try one review and measure:
   ```bash
   uv sync --extra free && set -a && . ./.env && set +a
   uv run nml free-check
   uv run nml review "Leading pedestrian intervals at Broadway & E Pine St" --city seattle
   uv run nml free-measure reviews        # then: uv run nml free-measure checks
   uv run nml app                         # the page on http://127.0.0.1:8770, on the free model
   ```
   If `free-check` fails at the tool call, try `NML_LLM_TOOL_CHOICE=auto` or `NML_LLM_REASONING_EFFORT=none`, or another model with `NML_LLM_MODEL`. Free model names change: the preset's default model is a starting point, not a promise.

### On Render's free plan

1. The repository with these files must be on GitHub (Render builds from it).
2. Sign in at render.com with GitHub. **New > Blueprint**, pick the repository; Render reads `render.yaml`.
3. When asked, paste `NML_LLM_KEY` (and `TAVILY_API_KEY`, or leave it empty). `NML_DAILY_MODEL_CALLS` defaults to 120, about what Groq's daily token allowance pays for (section 10).
4. Wait for the first deploy, then open `https://<service>.onrender.com/health`: it shows the model and the calls left.
5. To send the GitHub Pages copy's live tasks there, set its endpoint: `uv run nml pages --live https://<service>.onrender.com --live-only` (it rewrites `docs/index.html` only), then push. `NML_ALLOWED_ORIGINS` must hold the Pages origin (it does by default).

The server's disk is ephemeral: jobs, caches and the day's counters reset when Render restarts or redeploys it, and the page already handles "job not found" with a retry. A restart also resets the daily call counter, which is why the provider's own daily limit is the real backstop.

## 10. First measurements (Groq, December 2026)

Model `openai/gpt-oss-120b` on Groq's free tier, Tavily search; full table in
[validation/FREE_RESULTS.md](validation/FREE_RESULTS.md) (generated, with each case's reason).

- **Reviews (T28's 7 proposals): 5 run, 3 published**, against Muse Spark's 7 of 7. Two of the three published memos
  have Muse Spark's verdict. One case (NYC) was stopped by New York State's road-data server refusing connections all
  day, not by the model; it is labelled so and should be run again (`--rerun nyc_15a89c`). One (Seattle) was refused by
  the memo gate (a verdict code in the prose, a wrong death count) and could not correct itself: Groq checks a tool
  call's arguments against the schema on its own server and rejects a call that does not fit, so the model never
  sees the gate's own message about it. The gates kept the wrong text out; that is the expected failure ("refuse more").
- **Cost in requests:** 13 to 26 model requests a review (mean 18), about 30,000 tokens.
- **The binding limit is tokens, not requests:** Groq's free `gpt-oss-120b` allows **200,000 tokens a day** (and a
  per-minute token limit, which the client waits out). That is about **6 reviews a day**. The day's allowance ran out
  during the sixth review; the run stopped with the plain message and resumes the next day.
- **Groq-specific errors handled:** `tool_use_failed` (a malformed tool call, or no tool call when one is required) and
  "Tool call validation failed" are sampled again up to three times.
- **Still to run:** the last two reviews (`uv run nml free-measure reviews --rerun nyc_15a89c`) and the 12 checks
  (`uv run nml free-measure checks`; a check reads pages and takes more turns, so expect 2 to 4 a day).
