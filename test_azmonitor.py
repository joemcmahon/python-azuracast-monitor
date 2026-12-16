import os
import tempfile
import unittest
from datetime import datetime
from unittest import mock

import azmonitor
from azclient import NowPlayingResponse
from settings import load_settings
from status_board import StatusBoardSender

MAIN_URL = "https://discord.com/api/webhooks/1/MAINSECRET"
BOARD_URL = "https://discord.com/api/webhooks/2/BOARDSECRET"


def np(track="Song"):
    return NowPlayingResponse(
        dj="DJ", live=False, duration="3:00", elapsed="0:10",
        start=datetime(2026, 1, 1, 12, 0, 0), artist="Artist", track=track,
        album="Album", artURL="http://art/x.png")


class FakeResp:
    status_code = 200
    text = ""
    id = "m1"


class FakeWebhook:
    instances = []

    def __init__(self, url=None, **kwargs):
        self.url = url
        self.kwargs = kwargs
        self.id = "m1"
        self.executed = 0
        FakeWebhook.instances.append(self)

    def add_embed(self, embed):
        pass

    def execute(self):
        self.executed += 1
        return FakeResp()

    def edit(self):
        return FakeResp()


class Base(unittest.TestCase):
    def setUp(self):
        FakeWebhook.instances = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch("azmonitor.DiscordWebhook", FakeWebhook)
        p.start()
        self.addCleanup(p.stop)

    def env(self, **kw):
        base = {"STATE_DIR": self.tmp.name}
        base.update(kw)
        return base


class BuildSendersTest(Base):
    def test_build_senders_by_jobs(self):
        cases = [
            ("main only", {"NOW_PLAYING_WEBHOOK": MAIN_URL},
             [azmonitor.DiscordSender]),
            ("main plus board", {"NOW_PLAYING_WEBHOOK": MAIN_URL,
                                 "STATUS_BOARD": "1",
                                 "STATUS_BOARD_WEBHOOK": BOARD_URL},
             [azmonitor.DiscordSender, StatusBoardSender]),
            ("secondary", {"STATION_SHORTCODE": "two", "STATUS_BOARD": "1",
                           "STATUS_BOARD_WEBHOOK": BOARD_URL},
             [StatusBoardSender]),
            ("dry run", {"NOW_PLAYING_WEBHOOK": MAIN_URL, "STATUS_BOARD": "1",
                         "STATUS_BOARD_WEBHOOK": BOARD_URL, "DRY_RUN": "1"},
             [azmonitor.DryRunSender, azmonitor.DryRunSender]),
        ]
        for name, env, expected in cases:
            with self.subTest(name):
                s = load_settings(self.env(**env))
                got = azmonitor.build_senders(s)
                self.assertEqual([type(x) for x in got], expected)

    def test_board_sender_gets_board_webhook_only(self):
        s = load_settings(self.env(
            STATION_SHORTCODE="two", STATUS_BOARD="1",
            STATUS_BOARD_WEBHOOK=BOARD_URL, NOW_PLAYING_WEBHOOK=MAIN_URL))
        with mock.patch("status_board.DiscordWebhook", FakeWebhook):
            for sender in azmonitor.build_senders(s):
                sender._factory = FakeWebhook
                sender.send(np())
        self.assertTrue(FakeWebhook.instances)
        for w in FakeWebhook.instances:
            self.assertEqual(w.url, BOARD_URL)

    def test_dry_run_never_constructs_a_webhook(self):
        s = load_settings(self.env(NOW_PLAYING_WEBHOOK=MAIN_URL,
                                   STATUS_BOARD="1", DRY_RUN="1"))
        for sender in azmonitor.build_senders(s):
            sender.send(np())
        self.assertEqual(FakeWebhook.instances, [])


class FanOutTest(Base):
    def test_one_sender_failure_does_not_stop_the_other(self):
        class Boom:
            def send(self, r):
                raise RuntimeError(MAIN_URL)

        class Rec:
            got = None

            def send(self, r):
                self.got = r

        for order in ("boom first", "boom last"):
            with self.subTest(order):
                rec = Rec()
                senders = [Boom(), rec] if order == "boom first" else [rec, Boom()]
                with self.assertLogs("azmonitor", "ERROR") as cm:
                    azmonitor.fan_out(senders)(np())
                self.assertIsNotNone(rec.got)
                self.assertNotIn("MAINSECRET", "\n".join(cm.output))
                self.assertIn("RuntimeError", "\n".join(cm.output))


class DiscordSenderTest(Base):
    def test_discord_sender_passes_timeout(self):
        azmonitor.DiscordSender(MAIN_URL, timeout=3.5).send(np())
        self.assertEqual(FakeWebhook.instances[0].kwargs["timeout"], 3.5)
        self.assertEqual(FakeWebhook.instances[0].url, MAIN_URL)

    def test_per_track_post_escapes_station_text(self):
        r = np(track="_gestures_directions_")
        r.artist, r.album = "No*oN", "Ambient_Italy"
        with mock.patch("azmonitor.send_webhook") as sw:
            azmonitor.DiscordSender(MAIN_URL).send(r)
        data = sw.call_args[0][0]
        self.assertEqual(data["title"], r"\_gestures\_directions\_")
        self.assertEqual(data["description"],
                         r"from _Ambient\_Italy_ by No\*oN (3:00)")

    def test_plain_post_still_dedups(self):
        sender = azmonitor.DiscordSender(MAIN_URL)
        sender.send(np())
        sender.send(np())
        self.assertEqual(len(FakeWebhook.instances), 1)
        self.assertEqual(FakeWebhook.instances[0].executed, 1)

    def test_send_webhook_errors_do_not_leak_url(self):
        class Bad(FakeWebhook):
            def execute(self):
                raise RuntimeError(self.url)
        with mock.patch("azmonitor.DiscordWebhook", Bad):
            with self.assertLogs("azmonitor", "ERROR") as cm:
                azmonitor.send_webhook(
                    {"title": "t", "description": "d", "timestamp": 0,
                     "thumbnail_url": "x"}, MAIN_URL)
        self.assertNotIn("MAINSECRET", "\n".join(cm.output))


class MainTest(Base):
    def run_main(self, env):
        with mock.patch("azmonitor.load_dotenv"), \
                mock.patch("azmonitor.setup_logging"), \
                mock.patch("azmonitor.ResilientRunner") as rr, \
                mock.patch("azmonitor.signal.signal"):
            rr.return_value.run.return_value = 7
            code = azmonitor.main(env)
        return code, rr

    def test_main_exits_1_without_connecting_on_bad_settings(self):
        with self.assertLogs("azmonitor", "ERROR"):
            code, rr = self.run_main(self.env(
                STATION_SHORTCODE="inner", NOW_PLAYING_WEBHOOK=MAIN_URL))
        self.assertEqual(code, 1)
        rr.assert_not_called()

    def test_main_wires_heartbeat_and_settings(self):
        code, rr = self.run_main(self.env(
            NOW_PLAYING_WEBHOOK=MAIN_URL, STATION_SERVER="example.org",
            STATION_SHORTCODE="one", AUTODJ_NAME="Bot", SSE_READ_TIMEOUT="42"))
        self.assertEqual(code, 7)
        args, kw = rr.call_args
        self.assertEqual(args[:2], ("example.org", "one"))
        self.assertEqual(kw["autodj_name"], "Bot")
        self.assertEqual(kw["read_timeout"], 42.0)
        self.assertIsNone(kw["max_retries"])
        hb = os.path.join(self.tmp.name, "heartbeat")
        for key in ("on_event", "on_connect"):
            if os.path.exists(hb):
                os.remove(hb)
            kw[key]()
            self.assertTrue(os.path.exists(hb), key)

    def test_fatal_error_logs_message_with_path(self):
        import sqlite3
        with mock.patch("azmonitor.load_dotenv"), \
                mock.patch("azmonitor.setup_logging"), \
                mock.patch("azmonitor.build_senders",
                           side_effect=sqlite3.OperationalError(
                               "unable to open database file /state/x.sqlite3")), \
                mock.patch("azmonitor.signal.signal"):
            with self.assertLogs("azmonitor", "ERROR") as cm:
                code = azmonitor.main(self.env(NOW_PLAYING_WEBHOOK=MAIN_URL))
        self.assertEqual(code, 1)
        text = "\n".join(cm.output)
        self.assertIn("Fatal error: OperationalError: unable to open database file "
                      "/state/x.sqlite3", text)
        self.assertIn("Traceback", text)

    def test_fatal_error_redacts_webhook_urls(self):
        with mock.patch("azmonitor.load_dotenv"), \
                mock.patch("azmonitor.setup_logging"), \
                mock.patch("azmonitor.build_senders",
                           side_effect=RuntimeError(
                               f"bad {MAIN_URL} and {BOARD_URL}")), \
                mock.patch("azmonitor.signal.signal"):
            with self.assertLogs("azmonitor", "ERROR") as cm:
                azmonitor.main(self.env(
                    NOW_PLAYING_WEBHOOK=MAIN_URL, STATUS_BOARD="true",
                    STATUS_BOARD_WEBHOOK=BOARD_URL))
        text = "\n".join(cm.output)
        self.assertIn("<NOW_PLAYING_WEBHOOK>", text)
        self.assertIn("<STATUS_BOARD_WEBHOOK>", text)
        self.assertNotIn(MAIN_URL, text)
        self.assertNotIn(BOARD_URL, text)
        self.assertNotIn("discord.com", text)

    def test_warns_when_heartbeat_max_age_too_small_for_read_timeout(self):
        with self.assertLogs("azmonitor", "WARNING") as cm:
            self.run_main(self.env(NOW_PLAYING_WEBHOOK=MAIN_URL,
                                   SSE_READ_TIMEOUT="600", HEARTBEAT_MAX_AGE="900"))
        text = "\n".join(cm.output)
        self.assertIn("HEARTBEAT_MAX_AGE", text)
        self.assertIn("SSE_READ_TIMEOUT", text)

    def test_no_heartbeat_warning_with_defaults(self):
        with self.assertNoLogs("azmonitor", "WARNING"):
            self.run_main(self.env(NOW_PLAYING_WEBHOOK=MAIN_URL))


if __name__ == "__main__":
    unittest.main()
