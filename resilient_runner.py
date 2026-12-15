"""
Resilient runner with retry logic and exponential backoff
"""
import time
import logging
from typing import Callable
from azclient import build_sse_client
from settings import DEFAULT_AUTODJ_NAME

logger = logging.getLogger(__name__)

# A connection only counts as healthy (resetting retry count and backoff) if
# it delivered at least one event AND lived this many seconds.
MIN_HEALTHY_CONNECTION = 30


class ResilientRunner:
    """
    Wraps the SSE client with automatic reconnection and exponential backoff.

    Backoff and the retry count are reset only when a connection ends having
    delivered at least one event and lived at least MIN_HEALTHY_CONNECTION
    seconds. A shorter connection, with or without events (e.g. a server that
    sends the initial payload and closes), counts as a failed attempt, so it
    cannot cause a tight reconnect loop.
    """

    def __init__(self, server, shortcode, callback, max_retries=None,
                 autodj_name=DEFAULT_AUTODJ_NAME, read_timeout=300.0,
                 on_event=None, on_connect=None):
        """
        Args:
            server: Azuracast server domain
            shortcode: Station shortcode
            callback: Function to call with each NowPlayingResponse
            max_retries: Maximum number of retries (None = infinite)
            autodj_name: DJ name shown when no live streamer is connected
            read_timeout: Seconds of silence before the connection is dropped
            on_event: Called for every received event
            on_connect: Called after each successful connection
        """
        self.server = server
        self.shortcode = shortcode
        self.callback = callback
        self.max_retries = max_retries
        self.autodj_name = autodj_name
        self.read_timeout = read_timeout
        self.on_event = on_event
        self.on_connect = on_connect
        self.retry_count = 0

        # Backoff configuration
        self.initial_backoff = 1  # seconds
        self.max_backoff = 300  # 5 minutes
        self.backoff_multiplier = 2
        self.current_backoff = self.initial_backoff

    def _calculate_backoff(self):
        """Calculate the next backoff delay using exponential backoff with jitter"""
        import random

        # Exponential backoff
        backoff = min(self.current_backoff, self.max_backoff)

        # Add jitter (±20%)
        jitter = backoff * 0.2 * (2 * random.random() - 1)
        backoff_with_jitter = backoff + jitter

        # Update for next time
        self.current_backoff = min(self.current_backoff * self.backoff_multiplier, self.max_backoff)

        return max(1, backoff_with_jitter)  # Never less than 1 second

    def _reset_backoff(self):
        """Reset backoff to initial value after successful connection"""
        self.current_backoff = self.initial_backoff
        self.retry_count = 0

    def _backoff_sleep(self, shutdown_check):
        """Sleep for the next backoff, checking for shutdown every 0.5 s.

        Returns True if shutdown was requested while waiting.
        """
        backoff = self._calculate_backoff()
        logger.info(f"Reconnecting in {backoff:.1f} seconds...")
        start_time = time.time()
        while time.time() - start_time < backoff:
            if shutdown_check():
                logger.info("Shutdown requested during backoff, exiting")
                return True
            time.sleep(0.5)
        return False

    def run(self, shutdown_check=None):
        """
        Run the client with automatic reconnection

        Args:
            shutdown_check: Optional callable that returns True if shutdown is requested

        Returns:
            Exit code (0 for graceful shutdown, 1 for max retries exceeded)
        """
        from azclient import run

        if shutdown_check is None:
            shutdown_check = lambda: False

        while True:
            # Check if shutdown was requested
            if shutdown_check():
                logger.info("Shutdown requested, exiting")
                return 0

            # Check retry limit
            if self.max_retries is not None and self.retry_count >= self.max_retries:
                logger.error(f"Max retries ({self.max_retries}) exceeded, giving up")
                return 1

            got_event = False
            started = None

            def handle_event():
                nonlocal got_event
                got_event = True
                if self.on_event is not None:
                    self.on_event()

            def healthy():
                return (got_event and started is not None and
                        time.time() - started >= MIN_HEALTHY_CONNECTION)

            try:
                logger.info(f"Connecting to {self.server}/{self.shortcode} (attempt {self.retry_count + 1})")

                client = build_sse_client(self.server, self.shortcode,
                                          read_timeout=self.read_timeout)
                if self.on_connect is not None:
                    try:
                        self.on_connect()
                    except Exception as e:
                        logger.error(f"on_connect hook failed: {type(e).__name__}")

                logger.info("Connection established, listening for events...")
                started = time.time()
                run(client, self.callback, self.shortcode,
                    autodj_name=self.autodj_name, on_event=handle_event)

                logger.warning("SSE connection closed")

            except KeyboardInterrupt:
                logger.info("Received keyboard interrupt")
                return 0

            except Exception as e:
                logger.error(f"Error during SSE connection: {e}", exc_info=True)
                if healthy():
                    self._reset_backoff()
                self.retry_count += 1
                if shutdown_check() or self._backoff_sleep(shutdown_check):
                    return 0
                continue

            if healthy():
                # A long, productive connection: reconnect straight away.
                if self.retry_count > 0 or self.current_backoff != self.initial_backoff:
                    logger.info("Connection was healthy, resetting retry counter")
                self._reset_backoff()
            else:
                # Too short-lived to trust: a failed attempt, not a reason to
                # reconnect immediately.
                self.retry_count += 1
                if shutdown_check() or self._backoff_sleep(shutdown_check):
                    return 0
