import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))

SETTINGS_VARS = [
    "STATION_SERVER", "STATION_SHORTCODE", "STATION_NAME", "AUTODJ_NAME",
    "MAIN_STATION_SHORTCODE", "POST_TRACKS", "STATUS_BOARD",
    "NOW_PLAYING_WEBHOOK", "STATUS_BOARD_WEBHOOK", "STATE_DIR",
    "WEBHOOK_TIMEOUT", "SSE_READ_TIMEOUT", "DRY_RUN",
]


def _lines(name):
    with open(os.path.join(HERE, name)) as f:
        return [line.strip() for line in f]


class DeployConfigTests(unittest.TestCase):
    def test_dockerfile_does_not_copy_env(self):
        for line in _lines("Dockerfile"):
            if re.match(r"(COPY|ADD)\b", line, re.I):
                self.assertNotRegex(line, r"(^|\s)\.env(\s|$)", line)

    def test_dockerignore_excludes_secrets_and_state(self):
        entries = _lines(".dockerignore")
        for want in (".env", ".venv", ".git", "state/", "stations/*.env"):
            self.assertIn(want, entries)

    def test_env_example_documents_all_settings(self):
        with open(os.path.join(HERE, ".env.example")) as f:
            text = f.read()
        for name in SETTINGS_VARS:
            self.assertRegex(text, r"(?m)^#?\s*%s=" % name)

    def test_env_example_has_no_real_looking_webhook(self):
        with open(os.path.join(HERE, ".env.example")) as f:
            text = f.read()
        self.assertNotRegex(text, r"webhooks/\d+/")

    def test_gitignore_covers_station_env_and_state(self):
        entries = _lines(".gitignore")
        for want in ("stations/*.env", "state/", "*.sqlite3"):
            self.assertIn(want, entries)
        for e in entries:
            self.assertNotIn("example", e)
