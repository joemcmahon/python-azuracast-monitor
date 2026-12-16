"""Status board: one Discord message per station, edited in place."""
import logging
import os
import sqlite3
import time
from typing import NamedTuple, Optional

from discord_webhook import DiscordEmbed, DiscordWebhook
from tzlocal import get_localzone

from azclient import NowPlayingResponse
from discord_text import escape_markdown

logger = logging.getLogger(__name__)


class StoredStatus(NamedTuple):
    message_id: str
    last_value: str
    updated_at: float


class StatusBoardStore:
    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            with conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS status ("
                    "station TEXT PRIMARY KEY, message_id TEXT, "
                    "last_value TEXT, updated_at REAL)"
                )
        finally:
            conn.close()

    def get(self, station: str) -> Optional[StoredStatus]:
        conn = sqlite3.connect(self.path)
        try:
            row = conn.execute(
                "SELECT message_id, last_value, updated_at FROM status "
                "WHERE station = ?", (station,)).fetchone()
        finally:
            conn.close()
        return StoredStatus(*row) if row else None

    def save(self, station: str, message_id: str, last_value: str) -> None:
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO status "
                    "(station, message_id, last_value, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (station, message_id, last_value, time.time()))
        finally:
            conn.close()


def _timing_line(response: NowPlayingResponse) -> str:
    """Discord timestamp markup: each viewer's client renders and refreshes
    "started 3 minutes ago · ends in 2 minutes" itself, so no edits are
    needed. Live sets report no duration, so they get only a start time;
    fallback data has neither a real start nor a duration, so it gets none."""
    if response.duration_secs <= 0 and not response.live:
        return ""
    start = int(response.start.timestamp())
    line = f"started <t:{start}:R>"
    if response.duration_secs > 0:
        line += f" · ends <t:{start + response.duration_secs}:R>"
    return line


def format_status(response: NowPlayingResponse, station_name: str) -> dict:
    album_part = (f"from _{escape_markdown(response.album)}_ by "
                  if response.album else "")
    description = (f"{album_part}{escape_markdown(response.artist)}"
                   f" ({response.duration})")
    timing = _timing_line(response)
    if timing:
        description += f"\n{timing}"
    if response.live:
        description += f"\n[LIVE] {escape_markdown(response.dj)}"
    elif response.dj:
        # The AutoDJ persona (AUTODJ_NAME) gives each station a visible host.
        description += f"\nwith {escape_markdown(response.dj)}"
    if response.history:
        # Each reader's client shows its own clock time and keeps the
        # relative part current, so no edits are needed between tracks.
        description += "\n\n**Recently played**"
        for played in response.history:
            description += (f"\n<t:{played.played_at}:t> / "
                            f"<t:{played.played_at}:R>: "
                            f"{escape_markdown(played.artist)} - "
                            f"{escape_markdown(played.title)}")
    return {
        "title": f"{station_name}: {escape_markdown(response.track)}",
        "description": description,
        "timestamp": response.start.replace(tzinfo=get_localzone()),
        "thumbnail_url": response.artURL,
    }


class StatusBoardSender:
    def __init__(self, webhook_url, station_name, store, timeout=10.0,
                 webhook_factory=DiscordWebhook):
        self._url = webhook_url
        self.station_name = station_name
        # Rewrite the stored message once per process, even for an unchanged
        # track, so a layout change shows right after a restart or deploy.
        self._refreshed = False
        self.store = store
        self.timeout = timeout
        self._factory = webhook_factory

    def _build(self, response, message_id=None):
        data = format_status(response, self.station_name)
        webhook = self._factory(url=self._url, id=message_id,
                                timeout=self.timeout)
        embed = DiscordEmbed(title=data["title"],
                             description=data["description"])
        if data["timestamp"]:
            embed.set_timestamp(data["timestamp"])
        if data["thumbnail_url"]:
            embed.set_thumbnail(url=data["thumbnail_url"])
        webhook.add_embed(embed)
        return webhook

    def _post(self, response, value) -> None:
        webhook = self._build(response)
        result = webhook.execute()
        if result.status_code in (200, 204) and webhook.id:
            self.store.save(self.station_name, str(webhook.id), value)
            self._refreshed = True
            logger.info("Status board posted for %s", self.station_name)
        else:
            logger.error("Status board post failed for %s: HTTP %s",
                         self.station_name, result.status_code)

    def send(self, response: NowPlayingResponse) -> None:
        value = (f"{response.dj}|{response.artist}|{response.track}"
                 f"|{response.album}")
        try:
            stored = self.store.get(self.station_name)
            if stored and stored.last_value == value and self._refreshed:
                return
            if not stored or not stored.message_id:
                self._post(response, value)
                return
            result = self._build(response, stored.message_id).edit()
            if result.status_code in (200, 204):
                self.store.save(self.station_name, stored.message_id, value)
                self._refreshed = True
            elif result.status_code == 404:
                logger.warning("Status message for %s is gone; reposting",
                               self.station_name)
                self._post(response, value)
            else:
                logger.error("Status board edit failed for %s: HTTP %s",
                             self.station_name, result.status_code)
        except Exception as e:
            # Log only the type: exception text may embed the webhook URL.
            logger.error("Status board update failed for %s: %s",
                         self.station_name, type(e).__name__)
