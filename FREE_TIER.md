# Running NearMissLens on free tiers

**Status: design proposal. Nothing in this file is implemented yet.** It describes how the live backend could run at zero cost, what that costs in capacity and quality, and the order in which to build it. The default deployment (Meta Muse Spark on Modal) is unchanged.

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

Each step is shippable on its own and leaves the Meta path intact.

1. **Provider setting.** Add `NML_PROVIDER` (`meta` default, `openai-compat`). Add `NML_LLM_BASE_URL`, `NML_LLM_MODEL` and `NML_LLM_KEY` as inputs to `OpenWeightsClient`. No behaviour change by default.
2. **Chat-only calls on the free provider.** Memo, red team, letter, corner answers. Compare against the saved cases.
3. **Client-side search tool.** Implement `SearchTool`, wire it into the desk, finder and check loops, and drop the encrypted-reasoning replay for the open path.
4. **Measure.** Run the published case set on the free model. Record how many cases publish, how many quotes verify, and requests per review. Publish these as a separate results file. Do not edit the Muse Spark numbers.
5. **Hosting files.** `Dockerfile`, `render.yaml`, `PORT` support, and a note on cold starts in the page's status text.
6. **Rate-limit guardrails.** A daily request counter beside the existing dollar budget (`NML_DAILY_USD`), with a plain "today's free reviews are used up, try the saved cases" message.
7. **Docs.** Update `PRIVACY.md` (providers, free-tier training caveat), the README's model statement, and `CHANGELOG.md`.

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
