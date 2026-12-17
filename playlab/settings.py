"""Paths and configuration loading."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("PLAYLAB_HOME", Path(__file__).resolve().parent.parent))
CONFIG_DIR = ROOT / "config"
GAMES_DIR = CONFIG_DIR / "games"
SESSIONS_DIR = ROOT / "sessions"
CACHE_DIR = ROOT / "cache"
TEMPLATES_DIR = ROOT / "templates"


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env", override=True)  # the project's key wins over any older one in the environment


def load_config() -> dict[str, Any]:
    path = CONFIG_DIR / "playlab.yaml"
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def game_path(game: str) -> Path:
    safe = "".join(c for c in game.lower() if c.isalnum() or c in "_-") or "default"
    return GAMES_DIR / f"{safe}.yaml"


def load_game(game: str) -> dict[str, Any]:
    path = game_path(game)
    data: dict[str, Any] = {"name": game, "regions": {}, "screens": {}, "safe_clicks": [], "loop": {}}
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            data = _merge(data, yaml.safe_load(fh) or {})
    return data


def save_game(game: str, data: dict[str, Any]) -> Path:
    path = game_path(game)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)
    return path


def effective_config(game: str | None = None) -> dict[str, Any]:
    cfg = load_config()
    if game:
        overrides = load_game(game).get("overrides") or {}
        cfg = _merge(cfg, overrides)
    return cfg
