"""Tests for resilient_runner.py (fake clock, no real sleeping)."""
import logging
import unittest
from unittest.mock import MagicMock, patch

import resilient_runner
from resilient_runner import ResilientRunner


class FakeTime:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


class RunnerTestBase(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.clock = FakeTime()
        for target, new in (
            ("resilient_runner.time", self.clock),
            ("random.random", lambda: 0.5),  # zero jitter
        ):
            p = patch(target, new)
            p.start()
            self.addCleanup(p.stop)
        p = patch("resilient_runner.build_sse_client")
        self.build = p.start()
        self.addCleanup(p.stop)
        p = patch("azclient.run")
        self.run_mock = p.start()
        self.addCleanup(p.stop)

    def make(self, **kw):
        return ResilientRunner("srv", "stn", lambda np: None, **kw)

    def backoffs(self, runner):
        """Wrap _calculate_backoff to record returned delays."""
        real = runner._calculate_backoff
        out = []

        def wrapped():
            v = real()
            out.append(v)
            return v
        runner._calculate_backoff = wrapped
        return out


class TestConnectHook(RunnerTestBase):
    def test_on_connect_called_per_successful_connect(self):
        on_connect = MagicMock()
        runner = self.make(on_connect=on_connect)
        n = {"i": 0}

        def stop():
            n["i"] += 1
            return n["i"] > 3
        self.run_mock.side_effect = RuntimeError("x")
        runner.run(shutdown_check=stop)
        self.assertEqual(on_connect.call_count, self.build.call_count)
        self.assertGreaterEqual(on_connect.call_count, 1)

    def test_on_connect_not_called_when_build_fails(self):
        on_connect = MagicMock()
        runner = self.make(on_connect=on_connect)
        self.build.side_effect = OSError("down")
        calls = {"i": 0}

        def stop():
            calls["i"] += 1
            return calls["i"] > 3
        runner.run(shutdown_check=stop)
        on_connect.assert_not_called()

    def test_settings_forwarded(self):
        user_cb = MagicMock()
        runner = self.make(autodj_name="Robo", read_timeout=42.0, on_event=user_cb)
        done = {"v": False}

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            self.assertEqual(autodj_name, "Robo")
            on_event()
            done["v"] = True
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: done["v"])
        self.build.assert_called_once_with("srv", "stn", read_timeout=42.0)
        user_cb.assert_called_once_with()


class TestBackoff(RunnerTestBase):
    def test_event_resets_backoff(self):
        runner = self.make()
        delays = self.backoffs(runner)
        outcomes = iter(["fail", "fail", "event_then_fail", "fail"])

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            o = next(outcomes)
            if o == "event_then_fail":
                on_event()
            raise RuntimeError("boom")
        self.run_mock.side_effect = fake_run
        stop = lambda: len(delays) >= 4
        runner.run(shutdown_check=stop)
        self.assertEqual(delays, [1, 2, 1, 2])

    def test_backoff_doubles_without_events(self):
        runner = self.make()
        delays = self.backoffs(runner)
        self.run_mock.side_effect = RuntimeError("boom")
        runner.run(shutdown_check=lambda: len(delays) >= 12)
        self.assertEqual(delays[:9], [1, 2, 4, 8, 16, 32, 64, 128, 256])
        self.assertTrue(all(d == 300 for d in delays[9:]))

    def test_event_less_close_backs_off_instead_of_spinning(self):
        runner = self.make()
        delays = self.backoffs(runner)
        self.run_mock.return_value = None  # returns normally, no events
        runner.run(shutdown_check=lambda: len(delays) >= 5)
        self.assertEqual(self.run_mock.call_count, 5)
        self.assertTrue(all(s > 0 for s in self.clock.sleeps))
        self.assertEqual(delays, sorted(delays))
        self.assertEqual(delays, [1, 2, 4, 8, 16])
        self.assertEqual(runner.retry_count, 5)

    def test_normal_return_after_event_reconnects_with_reset(self):
        runner = self.make()
        delays = self.backoffs(runner)

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            on_event()
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: self.run_mock.call_count >= 3)
        self.assertEqual(delays, [])
        self.assertEqual(runner.retry_count, 0)
        self.assertEqual(self.clock.sleeps, [])


if __name__ == "__main__":
    unittest.main()
