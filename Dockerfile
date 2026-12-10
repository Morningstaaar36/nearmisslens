# The live backend in one container (FREE_TIER.md): `nml app` in public mode on a free model and free web search.
# Built and run by Render from render.yaml; locally: docker build -t nearmisslens . && docker run -p 8770:8770 --env-file .env nearmisslens
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
WORKDIR /app

# dependencies first, so a code change does not reinstall them (no dev tools, no torch: only the "free" extra)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra free --no-install-project

COPY nearmisslens ./nearmisslens
COPY validation ./validation
COPY docs ./docs
RUN uv sync --frozen --no-dev --extra free

# the disk is ephemeral on a free host: caches, jobs and the day's counters are a cache, not a record
ENV NML_DATA=/tmp/nml/data NML_CACHE=/tmp/nml/cache NML_RUNS=/tmp/nml/runs \
    NML_HOST=0.0.0.0 NML_PUBLIC=1 PORT=8770 \
    NML_PROVIDER=openai-compat NML_LLM_PRESET=groq NML_SEARCH=tavily,ddgs \
    NML_DAILY_MODEL_CALLS=120 NML_DAILY_REQUESTS=300 NML_VISITOR_JOBS_PER_HOUR=5 \
    NML_PROGRAM_ITEMS=2 NML_REVIEW_CALLS=25 NML_ALLOWED_ORIGINS=https://morningstaaar36.github.io
EXPOSE 8770

# records are read as of the date pinned in validation/ASOF (the saved site's date), as on Modal
CMD ["sh", "-c", "NML_ASOF=${NML_ASOF:-$(cat validation/ASOF)} exec nml app"]
