"""Heartbeat file used by the Docker healthcheck.

The monitor touches the file on every received SSE event and every
successful (re)connect; the healthcheck fails if it goes stale.
"""
import os
import time


def heartbeat_path(state_dir: str) -> str:
    return os.path.join(state_dir, "heartbeat")


class Heartbeat:
    def __init__(self, path: str):
        self.path = path

    def touch(self) -> None:
        """Create the file (and parent dirs) and update its mtime."""
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a"):
            pass
        os.utime(self.path, None)


def check_heartbeat(path: str, max_age: float, now: "float | None" = None) -> bool:
    """True if the file exists and was modified within max_age seconds."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    if now is None:
        now = time.time()
    return (now - mtime) <= max_age


# Default max age 900 s = SSE read timeout (300) + reconnect backoff cap (300)
# + margin (300), so a healthy but quiet station that is silently reconnecting
# is not reported unhealthy.
DEFAULT_MAX_AGE = 900


def main(environ=os.environ) -> int:
    state_dir = environ.get("STATE_DIR", ".")
    try:
        max_age = float(environ.get("HEARTBEAT_MAX_AGE", DEFAULT_MAX_AGE))
    except ValueError:
        max_age = float(DEFAULT_MAX_AGE)
    return 0 if check_heartbeat(heartbeat_path(state_dir), max_age) else 1
