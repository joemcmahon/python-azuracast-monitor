import unittest

from settings import (
    DEFAULT_AUTODJ_NAME,
    Settings,
    SettingsError,
    load_settings,
    parse_bool,
)

VALID = "https://discord.com/api/webhooks/1/abc"
VALID2 = "https://discord.com/api/webhooks/2/def"


class TestParseBool(unittest.TestCase):
    def test_parse_bool(self):
        cases = [
            ("1", False, True), ("true", False, True), ("yes", False, True),
            ("on", False, True), (" TRUE ", False, True),
            ("0", True, False), ("false", True, False), ("no", True, False),
            ("off", True, False), ("OFF", True, False),
            (None, False, False), (None, True, True),
            ("", False, False), ("", True, True),
            ("maybe", False, False), ("maybe", True, True),
        ]
        for value, default, expected in cases:
            with self.subTest(value=value, default=default):
                self.assertIs(parse_bool(value, default), expected)


class TestBooleanTypos(unittest.TestCase):
    def test_unknown_boolean_value_is_refused_naming_variable(self):
        for var in ("POST_TRACKS", "STATUS_BOARD", "DRY_RUN"):
            with self.subTest(var=var):
                env = {"NOW_PLAYING_WEBHOOK": VALID, "STATUS_BOARD_WEBHOOK": VALID2,
                       "STATUS_BOARD": "true", var: "ture"}
                with self.assertRaises(SettingsError) as cm:
                    load_settings(env)
                self.assertIn(var, str(cm.exception))
                self.assertIn("ture", str(cm.exception))

    def test_blank_and_valid_boolean_values_still_accepted(self):
        env = {"NOW_PLAYING_WEBHOOK": VALID, "POST_TRACKS": "  ", "DRY_RUN": " OFF ",
               "STATUS_BOARD": ""}
        s = load_settings(env)
        self.assertTrue(s.post_tracks)
        self.assertFalse(s.dry_run)


class TestLoadSettings(unittest.TestCase):
    def test_defaults_preserve_prod(self):
        s = load_settings({"NOW_PLAYING_WEBHOOK": VALID})
        self.assertIsInstance(s, Settings)
        self.assertEqual(s.station_server, "spiral.radio")
        self.assertEqual(s.station_shortcode, "one")
        self.assertEqual(s.station_name, "one")
        self.assertEqual(s.autodj_name, DEFAULT_AUTODJ_NAME)
        self.assertEqual(s.main_station_shortcode, "one")
        self.assertTrue(s.post_tracks)
        self.assertFalse(s.status_board)
        self.assertEqual(s.now_playing_webhook, VALID)
        self.assertIsNone(s.status_board_webhook)
        self.assertEqual(s.webhook_timeout, 10.0)
        self.assertEqual(s.sse_read_timeout, 300.0)
        self.assertEqual(s.state_dir, ".")
        self.assertFalse(s.dry_run)

    def test_main_station_both_jobs(self):
        s = load_settings({
            "NOW_PLAYING_WEBHOOK": VALID,
            "STATUS_BOARD": "true",
            "STATUS_BOARD_WEBHOOK": VALID2,
        })
        self.assertTrue(s.post_tracks)
        self.assertTrue(s.status_board)
        self.assertEqual(s.now_playing_webhook, VALID)
        self.assertEqual(s.status_board_webhook, VALID2)

    def _secondary(self, **extra):
        env = {
            "STATION_SHORTCODE": "inner",
            "STATUS_BOARD": "true",
            "STATUS_BOARD_WEBHOOK": VALID2,
            "NOW_PLAYING_WEBHOOK": VALID,
        }
        env.update(extra)
        return env

    def test_secondary_board_only(self):
        s = load_settings(self._secondary())
        self.assertFalse(s.post_tracks)
        self.assertIsNone(s.now_playing_webhook)
        self.assertEqual(s.status_board_webhook, VALID2)

    def test_post_tracks_refused_for_secondary(self):
        with self.assertRaises(SettingsError) as cm:
            load_settings(self._secondary(POST_TRACKS="true"))
        self.assertIn("POST_TRACKS", str(cm.exception))

    def test_no_jobs_refused(self):
        with self.assertRaises(SettingsError) as cm:
            load_settings({"STATION_SHORTCODE": "inner", "NOW_PLAYING_WEBHOOK": VALID})
        self.assertIn("STATUS_BOARD", str(cm.exception))

    def test_board_requires_its_own_webhook(self):
        with self.assertRaises(SettingsError) as cm:
            load_settings({"STATUS_BOARD": "true", "NOW_PLAYING_WEBHOOK": VALID})
        self.assertIn("STATUS_BOARD_WEBHOOK", str(cm.exception))
        self.assertNotIn(VALID, str(cm.exception))

    def test_invalid_webhooks_rejected(self):
        for bad in (None, "   ", "http://example.com/x"):
            with self.subTest(webhook=bad):
                env = {}
                if bad is not None:
                    env["NOW_PLAYING_WEBHOOK"] = bad
                with self.assertRaises(SettingsError) as cm:
                    load_settings(env)
                self.assertIn("NOW_PLAYING_WEBHOOK", str(cm.exception))
                if bad and bad.strip():
                    self.assertNotIn(bad.strip(), str(cm.exception))

    def test_dry_run_allows_missing_webhooks(self):
        s = load_settings({"DRY_RUN": "1", "STATUS_BOARD": "true"})
        self.assertTrue(s.dry_run)
        self.assertIsNone(s.now_playing_webhook)
        self.assertIsNone(s.status_board_webhook)

    def test_numeric_settings_validated(self):
        for var in ("WEBHOOK_TIMEOUT", "SSE_READ_TIMEOUT"):
            for bad in ("abc", "0", "-5"):
                with self.subTest(var=var, value=bad):
                    with self.assertRaises(SettingsError) as cm:
                        load_settings({"NOW_PLAYING_WEBHOOK": VALID, var: bad})
                    self.assertIn(var, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
