"""Tests for heartbeat.py"""
import os
import tempfile
import unittest

from heartbeat import Heartbeat, check_heartbeat, heartbeat_path, main


class TestHeartbeat(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_path(self):
        self.assertEqual(heartbeat_path("/x/y"), os.path.join("/x/y", "heartbeat"))

    def test_touch_creates_file_and_dirs(self):
        path = os.path.join(self.tmp.name, "a", "b", "heartbeat")
        Heartbeat(path).touch()
        self.assertTrue(os.path.exists(path))

    def test_touch_moves_mtime_forward(self):
        path = os.path.join(self.tmp.name, "heartbeat")
        hb = Heartbeat(path)
        hb.touch()
        os.utime(path, (1000, 1000))
        hb.touch()
        self.assertGreater(os.path.getmtime(path), 1000)

    def test_check_missing(self):
        self.assertFalse(check_heartbeat(os.path.join(self.tmp.name, "nope"), 900))

    def test_check_fresh_and_stale(self):
        path = os.path.join(self.tmp.name, "heartbeat")
        Heartbeat(path).touch()
        mtime = os.path.getmtime(path)
        self.assertTrue(check_heartbeat(path, 900, now=mtime + 10))
        self.assertFalse(check_heartbeat(path, 900, now=mtime + 901))

    def test_main_missing_fresh_stale(self):
        env = {"STATE_DIR": self.tmp.name}
        self.assertEqual(main(env), 1)
        path = heartbeat_path(self.tmp.name)
        Heartbeat(path).touch()
        self.assertEqual(main(env), 0)
        os.utime(path, (1000, 1000))
        self.assertEqual(main(env), 1)

    def test_main_default_max_age_is_900(self):
        env = {"STATE_DIR": self.tmp.name}
        path = heartbeat_path(self.tmp.name)
        Heartbeat(path).touch()
        import time
        os.utime(path, (time.time() - 800, time.time() - 800))
        self.assertEqual(main(env), 0)
        os.utime(path, (time.time() - 1000, time.time() - 1000))
        self.assertEqual(main(env), 1)
        env["HEARTBEAT_MAX_AGE"] = "2000"
        self.assertEqual(main(env), 0)

    def test_main_bad_max_age_falls_back_to_default_with_warning(self):
        import io
        import time
        from contextlib import redirect_stderr
        path = heartbeat_path(self.tmp.name)
        Heartbeat(path).touch()
        os.utime(path, (time.time() - 800, time.time() - 800))
        for bad in ("nan", "inf", "-5", "0", "abc"):
            with self.subTest(value=bad):
                err = io.StringIO()
                env = {"STATE_DIR": self.tmp.name, "HEARTBEAT_MAX_AGE": bad}
                with redirect_stderr(err):
                    self.assertEqual(main(env), 0)  # default 900 applied
                self.assertIn("HEARTBEAT_MAX_AGE", err.getvalue())


if __name__ == "__main__":
    unittest.main()
