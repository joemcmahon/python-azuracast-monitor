import logging
import os
import signal
import sys
import traceback
from typing import Callable

from discord_webhook import DiscordWebhook, DiscordEmbed
from dotenv import load_dotenv
from tzlocal import get_localzone

from azclient import NowPlayingResponse
from discord_text import escape_markdown
from heartbeat import DEFAULT_MAX_AGE, Heartbeat, heartbeat_path
from logger_config import setup_logging
from resilient_runner import ResilientRunner
from settings import Settings, SettingsError, load_settings
from status_board import StatusBoardSender, StatusBoardStore

logger = logging.getLogger(__name__)


def send_webhook(embed_data: dict, webhook_url: str, timeout: float = 10.0) -> None:
    """Send data to the Discord webhook. Never logs the URL."""
    try:
        webhook = DiscordWebhook(url=webhook_url, timeout=timeout)
        embed = DiscordEmbed(
            title=embed_data['title'],
            description=embed_data['description'],
        )
        if embed_data['timestamp'] != 0:
            embed.set_timestamp(embed_data['timestamp'])
        embed.set_thumbnail(url=embed_data['thumbnail_url'])
        webhook.add_embed(embed)
        response = webhook.execute()
        if response.status_code == 200:
            logger.info(f"Successfully sent: {embed_data['title']}")
        else:
            logger.error(f"Webhook failed: HTTP {response.status_code}")
    except Exception as e:
        # Only the type: exception text and tracebacks can embed the URL.
        logger.error(f"Failed to send webhook: {type(e).__name__}")


class DiscordSender:
    """Stateful sender that tracks last response to avoid duplicates"""

    def __init__(self, webhook_url: str, timeout: float = 10.0):
        self.webhook_url = webhook_url
        self.timeout = timeout
        self.startup = True
        self.last_response = None

    def send(self, response: NowPlayingResponse):
        """Send a NowPlayingResponse to Discord webhook if it's changed"""
        if response == self.last_response:
            logger.debug("Skipping duplicate response")
            return

        logger.info(f"New track: {response.track} by {response.artist}")

        local_tz = get_localzone()
        start = response.start.replace(tzinfo=local_tz)
        album_part = ""
        if response.album != "":
            album_part = f"from _{escape_markdown(response.album)}_ by "
        embed_data = {
            "title": escape_markdown(response.track),
            "description": (f"{album_part}{escape_markdown(response.artist)}"
                            f" ({response.duration})"),
            "timestamp": start,
            "thumbnail_url": response.artURL,
        }

        send_webhook(embed_data, self.webhook_url, self.timeout)

        self.startup = False
        self.last_response = response


class DryRunSender:
    """Logs what would be posted; never touches Discord."""

    def __init__(self, label: str):
        self.label = label

    def send(self, response: NowPlayingResponse):
        logger.info(f"[dry run] would {self.label}: {response.track} by {response.artist}")


def build_senders(settings: Settings) -> list:
    senders = []
    if settings.post_tracks:
        if settings.dry_run:
            senders.append(DryRunSender("post"))
        else:
            senders.append(DiscordSender(settings.now_playing_webhook,
                                         settings.webhook_timeout))
    if settings.status_board:
        if settings.dry_run:
            senders.append(DryRunSender("board"))
        else:
            store = StatusBoardStore(
                os.path.join(settings.state_dir, "status_board.sqlite3"))
            senders.append(StatusBoardSender(
                settings.status_board_webhook, settings.station_name, store,
                settings.webhook_timeout))
    return senders


def fan_out(senders: list) -> Callable[[NowPlayingResponse], None]:
    def callback(response: NowPlayingResponse) -> None:
        for sender in senders:
            try:
                sender.send(response)
            except Exception as e:
                # Class names only: exception text can contain webhook URLs.
                logger.error(f"Sender {type(sender).__name__} failed: {type(e).__name__}")
    return callback


# Global flag for graceful shutdown
shutdown_requested = False


def signal_handler(signum, frame):
    """Handle shutdown signals gracefully"""
    global shutdown_requested
    signal_name = signal.Signals(signum).name
    logger.info(f"Received {signal_name}, initiating graceful shutdown...")
    shutdown_requested = True


def _warn_if_heartbeat_too_tight(environ, settings: Settings) -> None:
    try:
        max_age = float(environ.get("HEARTBEAT_MAX_AGE") or DEFAULT_MAX_AGE)
    except ValueError:
        return  # the healthcheck itself reports and ignores bad values
    if max_age <= settings.sse_read_timeout + 300:
        logger.warning(
            f"HEARTBEAT_MAX_AGE ({max_age:g}) should exceed SSE_READ_TIMEOUT "
            f"({settings.sse_read_timeout:g}) + 300 s, or a quiet station may be "
            f"marked unhealthy and restarted")


def main(environ=os.environ) -> int:
    load_dotenv()
    setup_logging()
    try:
        settings = load_settings(environ)
    except SettingsError as e:
        logger.error(f"Invalid configuration: {e}")
        return 1

    _warn_if_heartbeat_too_tight(environ, settings)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    logger.info("Starting Azuracast Discord Monitor")
    jobs = []
    if settings.post_tracks:
        jobs.append("post tracks")
    if settings.status_board:
        jobs.append("status board")
    logger.info(f"Station {settings.station_server}/{settings.station_shortcode} "
                f"({settings.station_name}); jobs: {', '.join(jobs)}"
                f"{' (dry run)' if settings.dry_run else ''}")

    try:
        hb = Heartbeat(heartbeat_path(settings.state_dir))
        runner = ResilientRunner(
            settings.station_server,
            settings.station_shortcode,
            fan_out(build_senders(settings)),
            max_retries=None,
            autodj_name=settings.autodj_name,
            read_timeout=settings.sse_read_timeout,
            on_event=hb.touch,
            on_connect=hb.touch,
        )
        return runner.run(shutdown_check=lambda: shutdown_requested)
    except KeyboardInterrupt:
        logger.info("Received keyboard interrupt")
        return 0
    except Exception as e:
        # Setup errors (sqlite/OS, with paths) are worth seeing, but the text
        # must never carry a webhook URL.
        text = str(e)
        for value, label in ((settings.now_playing_webhook, "<NOW_PLAYING_WEBHOOK>"),
                             (settings.status_board_webhook, "<STATUS_BOARD_WEBHOOK>")):
            if value:
                text = text.replace(value, label)
        logger.error(f"Fatal error: {type(e).__name__}: {text}")
        logger.error("Traceback (frames only):\n%s",
                     "".join(traceback.format_tb(e.__traceback__)))
        return 1
    finally:
        logger.info("Azuracast Discord Monitor stopped")


if __name__ == "__main__":
    sys.exit(main())
