from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: _path("NML_DATA", ROOT.parent / "data"))
    cache_dir: Path = field(default_factory=lambda: _path("NML_CACHE", ROOT / "cache"))
    runs_dir: Path = field(default_factory=lambda: _path("NML_RUNS", ROOT / "runs"))
    budget_usd: float = field(default_factory=lambda: float(os.environ.get("NML_BUDGET_USD", "60")))
    replay: bool = field(default_factory=lambda: os.environ.get("NML_REPLAY", "") == "1")
    api_base: str = "https://api.meta.ai/v1"

    @property
    def ledger(self) -> Path:
        return self.runs_dir / "ledger.jsonl"

    @staticmethod
    def api_key() -> str:
        key = os.environ.get("MODEL_API_KEY", "")
        if not key:
            raise RuntimeError("MODEL_API_KEY is not set")
        return key


SETTINGS = Settings()


_TOKENS = (("$RUNS", lambda: SETTINGS.runs_dir), ("$DATA", lambda: SETTINGS.data_dir), ("$ROOT", lambda: ROOT))


def portable(text: str) -> str:
    """Written results hold no machine paths: the runs, data and repository folders become $RUNS, $DATA and $ROOT,
    and the home folder becomes ~."""
    for token, base in _TOKENS:
        text = text.replace(str(Path(base()).resolve()), token).replace(str(Path(base())), token)
    return text.replace(str(Path.home()), "~")


def resolve(p) -> Path:
    """The local path for a portable one (and plain paths unchanged)."""
    s = str(p)
    for token, base in _TOKENS:
        if s == token or s.startswith(token + "/"):
            return Path(base()) / s[len(token) + 1:]
    return Path(s).expanduser()


ASOF_FILE = ROOT / "validation" / "ASOF"


def asof():
    """The date the record is read as of: NML_ASOF, else (in replay) the pinned date in validation/ASOF, else today.
    Every query's window ends here, so a cached answer stays valid on any later day."""
    import datetime as dt
    text = os.environ.get("NML_ASOF") or (ASOF_FILE.read_text().strip() if SETTINGS.replay and ASOF_FILE.exists() else "")
    return dt.date.fromisoformat(text) if text else dt.date.today()


def since(years: int):
    """The first day of a window of `years` years ending at the as-of date."""
    a = asof()
    try:
        return a.replace(year=a.year - years)
    except ValueError:  # 29 February
        return a.replace(year=a.year - years, day=28)


# the Meta models each part uses, in one place (Muse Spark on the Meta Model API; Muse Spark Open on Baseten)
MODELS = {"orchestrator": "muse-spark-1.3", "reader": "muse-spark-1.3-contributor", "vision": "muse-spark-1.3-contributor",
          "open": "meta-models/muse-spark-open-1026", "open_label": "muse-spark-open", "sam": "sam-3.1",
          "image": "muse-image-1.0", "large": "muse-wonder-1.0", "voice": "muse-voice-transcribe-1.0",
          "glimmer": "muse-glimmer"}

PROVIDERS = ("meta", "openai-compat")


def provider() -> str:
    """Which model service the live backend uses (NML_PROVIDER): "meta" (default: Muse Spark on the Meta API, Muse
    Spark Open on Baseten) or "openai-compat" (any OpenAI-compatible chat endpoint, e.g. a free tier; FREE_TIER.md).
    Read on every call, so a test or a server can switch it through the environment."""
    p = os.environ.get("NML_PROVIDER", "meta").strip().lower() or "meta"
    if p not in PROVIDERS:
        raise RuntimeError(f"NML_PROVIDER must be one of {', '.join(PROVIDERS)}, not {p!r}")
    return p


# a photo or camera frame whose mean grey level is below this is too dark to read: the answer is "unsure" by rule
DARK_MEAN = 55.0
