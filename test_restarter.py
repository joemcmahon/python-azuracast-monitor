import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))

FAKE_DOCKER = """#!/bin/sh
echo "$@" >> "$FAKE_LOG"
if [ "$1" = "ps" ]; then
  case "$*" in
    *health=unhealthy*) printf '%s' "$FAKE_UNHEALTHY" ;;
    *) printf '%s' "$FAKE_ALL" ;;
  esac
fi
"""


class RestarterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = os.path.join(self.tmp.name, "docker")
        with open(self.fake, "w") as f:
            f.write(FAKE_DOCKER)
        os.chmod(self.fake, 0o755)
        self.log = os.path.join(self.tmp.name, "calls.log")
        self.state = os.path.join(self.tmp.name, "last")

    def run_pass(self, hm="12:00", day="2026-01-01", unhealthy="", all_ids="a1\nb2\n", **extra):
        env = dict(os.environ)
        env.update({
            "DOCKER": self.fake, "RUN_ONCE": "1", "NOW_HM": hm, "NOW_DAY": day,
            "RESTARTER_STATE": self.state, "FAKE_LOG": self.log,
            "FAKE_UNHEALTHY": unhealthy, "FAKE_ALL": all_ids,
        })
        env.update(extra)
        r = subprocess.run(["sh", os.path.join(HERE, "restarter.sh")], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [l.strip() for l in f if l.strip()]

    def restarts(self):
        return [c for c in self.calls() if c.startswith("restart")]

    def test_unhealthy_sweep_restarts_unhealthy_containers(self):
        # Before RESTART_AT, so only the sweep acts.
        self.run_pass(hm="01:00", unhealthy="u1\nu2\n")
        self.assertEqual(self.restarts(), ["restart u1", "restart u2"])

    def test_daily_restart_once_per_day(self):
        # Seed a record for an earlier day so the first-pass rule does not apply.
        with open(self.state, "w") as f:
            f.write("2025-12-31")
        self.run_pass(hm="05:00", day="2026-01-01")
        self.assertEqual(self.restarts(), ["restart a1", "restart b2"])
        with open(self.state) as f:
            self.assertEqual(f.read().strip(), "2026-01-01")
        os.remove(self.log)
        self.run_pass(hm="06:30", day="2026-01-01")
        self.assertEqual(self.restarts(), [])

    def test_before_restart_time_does_nothing_daily(self):
        self.run_pass(hm="04:59")
        self.assertEqual(self.restarts(), [])
        self.assertFalse(os.path.exists(self.state))

    def test_startup_after_restart_time_does_not_restart(self):
        self.run_pass(hm="13:00", day="2026-01-01")
        self.assertEqual(self.restarts(), [])
        with open(self.state) as f:
            self.assertEqual(f.read().strip(), "2026-01-01")

    def test_restarter_filters_by_stack(self):
        self.run_pass(hm="01:00", STACK="test", unhealthy="u1\n")
        with open(self.state, "w") as f:
            f.write("2025-12-31")
        self.run_pass(hm="05:30", STACK="test")
        ps = [c for c in self.calls() if c.startswith("ps")]
        self.assertTrue(len(ps) >= 3)
        for c in ps:
            self.assertIn("label=az-monitor.stack=test", c)
            self.assertNotIn("=prod", c)


if __name__ == "__main__":
    unittest.main()
