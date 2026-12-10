# Changelog

## Unreleased

**The live backend on free tiers ([FREE_TIER.md](FREE_TIER.md))**
- `NML_PROVIDER=openai-compat` runs every model role (the desk, the finder, a review, the red team, letters, corner
  answers, the model-read claim check) on one OpenAI-compatible endpoint: presets for Groq, OpenRouter and Gemini, or any
  base URL, model and key (`NML_LLM_PRESET`, `NML_LLM_BASE_URL`, `NML_LLM_MODEL`, `NML_LLM_KEY`). The default stays
  `meta`, and the Meta path's requests and cache keys are unchanged.
- Web search runs in this code for such a model (`nearmisslens/search.py`): Tavily first, DuckDuckGo (`ddgs`, the new
  `free` extra) as a fallback, cached like every fetch, at most 6 searches a case. The city's datasets, loaded by tool
  search on the Meta API, are plain tools there. A snippet is never a source: quotes are still checked on the page.
- A free model is made to finish on its last turn, and after 12 tool calls (`NML_LLM_FORCE_AFTER`); a free tier's
  daily allowance stops a job at once with "today's free reviews are used up; try the saved cases", and a refused key
  says the server's settings are wrong instead of reading as an abstention.
- A daily cap on model calls (`NML_DAILY_MODEL_CALLS`) beside the dollar cap; new jobs pause when fewer calls are left
  than one needs (`NML_REVIEW_CALLS`). The page shows the calls left, which model answers, that the provider may keep
  what is typed, and "Waking the live server" while a free host starts.
- `nml free-check` tests the setup (a plain answer, a tool call, a structured answer, a search); `nml free-measure
  reviews|checks` runs the published case sets on the free model and writes `validation/results/free/` and
  `validation/FREE_RESULTS.md`, apart from the Muse Spark results.
- `Dockerfile`, `.dockerignore` and `render.yaml` (Render's free plan); the server reads `PORT`. Measured in the
  container at 512 MB and 0.1 CPU: 140 MB idle, 163 MB at most while investigating a new corner (122 s at 0.1 CPU).
- Fixed: a failed letter or corner question on the live server raised a NameError instead of a plain message.
- First measurement on Groq's free `gpt-oss-120b` (FREE_TIER.md, section 10): 5 of the 7 published reviews run, 3 published, 13 to 26 requests a review; the free tier's 200,000 tokens a day are about 6 reviews. A malformed tool call from the model is sampled again; a case stopped by a public data server's outage is labelled as such.

**First-visit and trust fixes to the page**
- The start page shows what the tool does and an example verdict at once (and a notice when JavaScript is off), not "Loading…".
- A data bar under the task bar names the city, the crash dataset, the date range and when the records run to.
- Each task tab has a one-line description; the start page says where to begin.
- A plain-language "How we know it works" page (`#method`) is linked from the footer, the data bar and the start page.
- "Report a wrong verdict" (footer, every verdict card, method page) opens a prefilled issue on the project's tracker.
- Every verdict has its limits beside it (missed near-misses, small samples, the records' date), not only in the footer.
- Slow or failed loading: a seconds counter while the page loads, a timeout on every request, and a "Try again" button when the
  server is slow, unreachable or a job fails; a lost connection during a job resumes the same job.
- Results can be kept without an account: copy a link, save as PDF (print), download CSV, or download a file and open it later.
  A shared copy says when it was made, and what a link or file carries is neutralised before it is shown.
- Page title, description, canonical link, Open Graph and Twitter tags, and a preview image (`docs/img/social.png`).

## 1.0.1 (November 4, 2026)

Fixes from a fresh-clone walkthrough and a hardcoding and failure-path audit.

**What a visitor sees**
- The city plans' agency letters were all refused by the number checker ("number 100 is not in the dossier"): the letter
  said "within 100 m", which is no longer how a corner's crashes are counted. It now says the crashes the records place
  at the corners, and all 9 saved letters pass. Only the letters' text changed; every total is the same.
- A failed job is charged what the model ledgers recorded while it ran (at most its reservation), not its whole
  reservation: three failures could pause the live site's paid tasks for the day.
- A failed claim check is a failed job with a plain sentence, not a "finished" result showing Python's error text at
  $0 against the budget. A model outage says the model service did not answer, not that a data source failed.
- A refused or invalid request no longer uses one of the visitor's 10 jobs an hour.
- The working panel shows the time against the usual time and the steps in order; it no longer names a step as the
  current one from the clock, since the server reports only that the job is running.
- When the day's model budget is used, the task bar says so and when it resets; otherwise it shows the reset time.
- A review answered entirely from an earlier identical run says so (no new model call; code rebuilt the verdict).
- `HEAD /` answers 200 for uptime monitors.

**For people running it**
- The README's no-key command runs on a fresh clone: the public-data answers it reads ship in `replay/` (0.6 MB,
  `nml --replay pack-cache --starter`), and a test runs it with an empty cache on every push.
- `nml plan CITY` refuses plainly when no corner cases are saved, and writes to `runs/plans/` unless `--register`
  (it overwrote the registered result before); `--letters-only` redrafts a saved plan's letters.
- Plain messages instead of tracebacks for a replay miss, a taken port and `--example 0`.
- The no-hardcoding test reads every corner in every registered result and case study, and checks every product
  module for a branch on a city literal.
- The README says what each city publishes, explains its terms, and its memo screenshot shows the current page.

## 1.0.0 (November 4, 2026)

The first release meant for use by people outside the project: a public live site, a static copy on GitHub Pages,
and a command-line tool, each with its tests and its limits written down.

**For people using it**
- Four tasks: review a project, review a list (or an agency's web page), check a claim, look up a corner.
- **Find on the web:** pick a city and Muse Spark searches the web for the agency's own pages of planned intersection
  projects; code opens each page, keeps it only when the passage is on it word for word, and reads its projects into
  the form to tick and review. A corner can also search for what has been published about it. `nml find CITY`.
- Each task reads like a flow chart:
  - the start screen draws who does what (you, Muse Spark, code, Muse Spark Open);
  - each task shows three steps that advance as the job runs;
  - results lead with a road-sign verdict and charts, with the detail folded away.
- **Charts:**
  - a corner's numbers at a glance, and who was hurt;
  - its fixes on one scale, against the crashes each targets;
  - a review's parts against the best alternative;
  - a list ranked in its verdicts' sign colours;
  - a claim check as a tally.
- **Real cases run live** (Saved results): NYC DOT's Lafayette Street intervals, a Seattle signal and a Chicago
  all-way stop, each checked by hand against the city's own data.
- **Nothing blocks:**
  - map tiles come from Esri's street map, with OpenStreetMap's as the fallback;
  - a lookup falls back to Photon when Nominatim refuses;
  - Overpass falls back to its mirrors, then to the OSM API.

**For people running it**
- `GET /health`, a daily model budget shared by all visitors (the page shows what is left), and a limit of 10 paid
  jobs an hour per visitor (a salted hash in memory only).
- Security headers. CORS is allowed only for the Pages copy.
- Job status without races: atomic writes, and a job's liveness is read before its file.
- CI passes on a fresh clone with no keys, data or extras installed.

**Fixed after the live cases**
- Request letters were refused whenever they named a fix whose estimate needs a site check ("better street
  lighting" read as claiming the corner has none). Both the Seattle and Chicago letters failed this way.

**Counting**
- A corner's crashes are its own:
  - crashes the city places at another intersection, on another street or mid-block are left out;
  - a crash the data does not place at a named intersection counts only within 30 m of the junction (T32).
- New York's deaths include the dataset's total. A 2023 death recorded with every mode at zero was missing from the
  case and the letter.
- Saved reports in all four cities were rebuilt this way. The plans' totals fell sharply (New York's largest
  estimates add up to 136 crashes a year, not 338), because the 100 m circle had counted neighbouring corners'
  crashes.

**Registered tests in this release**
- T28 to T30c met.
- T31, T31b and T32 not met. T32: 7 of 10 corners agree with an independent count, up from 3; mean error 3.9 crashes
  against the circle's 40.5.

Every result, met or not, is in `validation/BENCH_PREREG.md` and `validation/BENCH.md`.

## 0.x (October 27 – November 3, 2026)

What this period built:
- the desk (T21 to T21e);
- the causal gate (T11 to T14b);
- the red team (T18 to T20b);
- "Before you commit" (T26 and T27);
- the drone-video pipeline that came before it (T1 to T10, not part of the product).

The full history is in git and in `EVIDENCE.md`.
