"""Environment settings: decides which jobs and webhooks each container has."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

DEFAULT_AUTODJ_NAME = "Spud the Ambient Robot"
WEBHOOK_PREFIX = "https://discord.com/api/webhooks/"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class SettingsError(ValueError):
    """Invalid configuration. Messages name variables, never webhook values."""


def parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    v = value.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


def _strict_bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    """Like parse_bool, but a non-blank unrecognised value is an error."""
    raw = environ.get(name)
    if raw is not None and raw.strip():
        if raw.strip().lower() not in _TRUE | _FALSE:
            raise SettingsError(
                f"{name} must be one of 1/true/yes/on/0/false/no/off, got {raw.strip()!r}")
    return parse_bool(raw, default)


@dataclass(frozen=True)
class Settings:
    station_server: str
    station_shortcode: str
    station_name: str
    autodj_name: str
    main_station_shortcode: str
    post_tracks: bool
    status_board: bool
    now_playing_webhook: str | None
    status_board_webhook: str | None
    state_dir: str
    webhook_timeout: float
    sse_read_timeout: float
    dry_run: bool


def _text(environ: Mapping[str, str], name: str, default: str) -> str:
    value = environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _positive_float(environ: Mapping[str, str], name: str, default: float) -> float:
    raw = environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a positive number") from None
    if not math.isfinite(value) or value <= 0:
        raise SettingsError(f"{name} must be a positive number")
    return value


def _webhook(environ: Mapping[str, str], name: str, enabled: bool, dry_run: bool) -> str | None:
    if not enabled:
        return None
    value = (environ.get(name) or "").strip()
    if dry_run:
        return value or None
    if not value:
        raise SettingsError(f"{name} is required")
    if not value.startswith(WEBHOOK_PREFIX):
        raise SettingsError(f"{name} must start with {WEBHOOK_PREFIX}")
    return value


def load_settings(environ: Mapping[str, str]) -> Settings:
    shortcode = _text(environ, "STATION_SHORTCODE", "one")
    main = _text(environ, "MAIN_STATION_SHORTCODE", "one")
    post_tracks = _strict_bool(environ, "POST_TRACKS", shortcode == main)
    status_board = _strict_bool(environ, "STATUS_BOARD", False)
    dry_run = _strict_bool(environ, "DRY_RUN", False)

    if post_tracks and shortcode != main:
        raise SettingsError(
            "POST_TRACKS is only allowed when STATION_SHORTCODE equals MAIN_STATION_SHORTCODE"
        )
    if not post_tracks and not status_board:
        raise SettingsError(
            "Nothing to do: enable POST_TRACKS (main station only) or STATUS_BOARD"
        )

    webhook_timeout = _positive_float(environ, "WEBHOOK_TIMEOUT", 10.0)
    sse_read_timeout = _positive_float(environ, "SSE_READ_TIMEOUT", 300.0)

    now_playing = _webhook(environ, "NOW_PLAYING_WEBHOOK", post_tracks, dry_run)
    board = _webhook(environ, "STATUS_BOARD_WEBHOOK", status_board, dry_run)

    return Settings(
        station_server=_text(environ, "STATION_SERVER", "spiral.radio"),
        station_shortcode=shortcode,
        station_name=_text(environ, "STATION_NAME", shortcode),
        autodj_name=_text(environ, "AUTODJ_NAME", DEFAULT_AUTODJ_NAME),
        main_station_shortcode=main,
        post_tracks=post_tracks,
        status_board=status_board,
        now_playing_webhook=now_playing,
        status_board_webhook=board,
        state_dir=_text(environ, "STATE_DIR", "."),
        webhook_timeout=webhook_timeout,
        sse_read_timeout=sse_read_timeout,
        dry_run=dry_run,
    )
