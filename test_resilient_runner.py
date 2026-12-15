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

    def test_failing_on_connect_does_not_stop_the_monitor(self):
        on_connect = MagicMock(side_effect=RuntimeError("disk full"))
        runner = self.make(on_connect=on_connect)
        done = {"v": False}

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            done["v"] = True
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: done["v"])
        on_connect.assert_called_once_with()
        self.assertEqual(self.run_mock.call_count, 1)
        self.assertIs(self.run_mock.call_args[0][0], self.build.return_value)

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
    def test_healthy_connection_then_failure_resets_backoff(self):
        runner = self.make()
        delays = self.backoffs(runner)
        outcomes = iter(["fail", "fail", "healthy_then_fail", "fail"])

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            o = next(outcomes)
            if o == "healthy_then_fail":
                on_event()
                self.clock.now += 40
            raise RuntimeError("boom")
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: len(delays) >= 4)
        self.assertEqual(delays, [1, 2, 1, 2])

    def test_short_lived_connection_with_event_backs_off(self):
        runner = self.make()
        delays = self.backoffs(runner)

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            on_event()  # initial connect payload, then the server closes
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: len(delays) >= 5)
        self.assertEqual(delays, [1, 2, 4, 8, 16])
        self.assertEqual(runner.retry_count, 5)

    def test_short_lived_connection_with_event_then_error_backs_off(self):
        runner = self.make()
        delays = self.backoffs(runner)

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            on_event()
            raise RuntimeError("boom")
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: len(delays) >= 4)
        self.assertEqual(delays, [1, 2, 4, 8])

    def test_long_lived_connection_resets_backoff(self):
        runner = self.make()
        delays = self.backoffs(runner)
        outcomes = iter(["short", "short", "long", "short"])

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            on_event()
            if next(outcomes) == "long":
                self.clock.now += resilient_runner.MIN_HEALTHY_CONNECTION
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: len(delays) >= 3)
        # short, short back off 1, 2; the long one resets and reconnects at
        # once; the next short one starts again from the initial delay.
        self.assertEqual(delays, [1, 2, 1])
        self.assertEqual(runner.retry_count, 1)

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

    def test_normal_return_after_healthy_connection_reconnects_with_reset(self):
        runner = self.make()
        delays = self.backoffs(runner)
        runner.retry_count = 3
        runner.current_backoff = 8

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            on_event()
            self.clock.now += 31
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: self.run_mock.call_count >= 3)
        self.assertEqual(delays, [])
        self.assertEqual(runner.retry_count, 0)
        self.assertEqual(self.clock.sleeps, [])

    def test_long_lived_connection_without_events_is_still_a_failure(self):
        runner = self.make()
        delays = self.backoffs(runner)

        def fake_run(client, cb, shortcode, autodj_name=None, on_event=None):
            self.clock.now += 100
        self.run_mock.side_effect = fake_run
        runner.run(shutdown_check=lambda: len(delays) >= 3)
        self.assertEqual(delays, [1, 2, 4])


if __name__ == "__main__":
    unittest.main()
