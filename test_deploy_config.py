import os
import re
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))

SETTINGS_VARS = [
    "STATION_SERVER", "STATION_SHORTCODE", "STATION_NAME", "AUTODJ_NAME",
    "MAIN_STATION_SHORTCODE", "POST_TRACKS", "STATUS_BOARD",
    "NOW_PLAYING_WEBHOOK", "STATUS_BOARD_WEBHOOK", "STATE_DIR",
    "WEBHOOK_TIMEOUT", "SSE_READ_TIMEOUT", "DRY_RUN", "HEARTBEAT_MAX_AGE",
]


def _lines(name):
    with open(os.path.join(HERE, name)) as f:
        return [line.strip() for line in f]


def _compose():
    with open(os.path.join(HERE, "docker-compose.yml")) as f:
        return yaml.safe_load(f)["services"]


SECONDARY = ("pulse", "inner", "outer")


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

    def test_main_service_env_files(self):
        svc = _compose()["az-now-playing"]
        self.assertEqual(svc["env_file"], [".env", "stations/one.env"])
        self.assertNotIn("profiles", svc)

    def test_secondary_services_have_own_profile_and_files(self):
        services = _compose()
        for name in SECONDARY:
            svc = services["now-playing-" + name]
            self.assertEqual(svc["profiles"], [name])
            self.assertEqual(svc["env_file"], [".env", "stations/%s.env" % name])
            self.assertIn("./state/%s:/state" % name, svc["volumes"])

    def test_secondaries_can_never_post_per_track(self):
        services = _compose()
        for name in SECONDARY:
            env = services["now-playing-" + name]["environment"]
            self.assertEqual(env["POST_TRACKS"], "false")
            self.assertEqual(env["STATE_DIR"], "/state")
        self.assertNotIn("POST_TRACKS", services["az-now-playing"]["environment"])

    def test_secondary_examples_disable_post_tracks(self):
        for name in SECONDARY:
            self.assertIn("POST_TRACKS=false",
                          _lines("stations/%s.env.example" % name))

    def test_container_name_is_overridable(self):
        services = _compose()
        self.assertIn("${MAIN_CONTAINER_NAME", services["az-now-playing"]["container_name"])
        for name in SECONDARY:
            self.assertNotIn("container_name", services["now-playing-" + name])

    def test_every_monitor_labelled_and_healthchecked(self):
        services = _compose()
        names = ["az-now-playing"] + ["now-playing-" + n for n in SECONDARY]
        for name in names:
            svc = services[name]
            self.assertEqual(svc["labels"]["az-monitor.stack"], "${AZ_MONITOR_STACK:-prod}")
            self.assertEqual(svc["healthcheck"]["test"], ["CMD", "python", "healthcheck.py"])
            self.assertEqual(svc["environment"]["STATE_DIR"], "/state")
            self.assertIn("${AZ_MONITOR_IMAGE", svc["image"])

    def test_restarter_is_stack_scoped(self):
        svc = _compose()["restarter"]
        self.assertEqual(svc["environment"]["STACK"], "${AZ_MONITOR_STACK:-prod}")
        self.assertIn("./restarter.sh:/restarter.sh:ro", svc["volumes"])

    def test_station_examples_hold_no_webhooks(self):
        d = os.path.join(HERE, "stations")
        files = [f for f in os.listdir(d) if f.endswith(".env.example")]
        self.assertEqual(sorted(files), ["inner.env.example", "one.env.example",
                                         "outer.env.example", "pulse.env.example"])
        for f in files:
            with open(os.path.join(d, f)) as fh:
                text = fh.read()
            self.assertNotIn("WEBHOOK", text)
            self.assertIn("No secrets here", text)

    def test_ci_installs_dev_requirements(self):
        with open(os.path.join(HERE, ".github", "workflows", "test.yml")) as f:
            self.assertIn("pip install -r requirements-dev.txt", f.read())
