import os
import tempfile
import unittest
from datetime import datetime

import requests

from azclient import NowPlayingResponse, PlayedTrack
from status_board import StatusBoardSender, StatusBoardStore, format_status

URL = "https://discord.com/api/webhooks/123/SECRET-TOKEN"


def np(track="Song", artist="Artist", album="Album", dj="DJ", elapsed="0:10",
       duration_secs=180, history=None):
    return NowPlayingResponse(
        dj=dj, live=False, duration="3:00", elapsed=elapsed,
        start=datetime(2026, 1, 1, 12, 0, 0), artist=artist, track=track,
        album=album, artURL="http://art/x.png", duration_secs=duration_secs,
        history=history or [],
    )


START = int(datetime(2026, 1, 1, 12, 0, 0).timestamp())


class FakeResp:
    def __init__(self, status_code, message_id=None):
        self.status_code = status_code
        self.message_id = message_id
        self.text = ""


class FakeWebhook:
    instances = []
    script = []  # list of ("execute"|"edit", FakeResp or Exception)
    counter = 0

    def __init__(self, url=None, id=None, timeout=None, **kw):
        self.url, self.id, self.timeout = url, id, timeout
        self.embeds = []
        self.calls = []
        FakeWebhook.instances.append(self)

    def add_embed(self, e):
        self.embeds.append(e)

    def _run(self, kind):
        self.calls.append(kind)
        if FakeWebhook.script:
            item = FakeWebhook.script.pop(0)
        else:
            item = FakeResp(200, None)
        if isinstance(item, Exception):
            raise item
        if kind == "execute" and item.status_code in (200, 204):
            FakeWebhook.counter += 1
            self.id = item.message_id or f"msg{FakeWebhook.counter}"
        return item

    def execute(self):
        return self._run("execute")

    def edit(self):
        return self._run("edit")


def calls():
    return [(w.calls[0], w.id) for w in FakeWebhook.instances]


class StatusBoardTests(unittest.TestCase):
    def setUp(self):
        FakeWebhook.instances = []
        FakeWebhook.script = []
        FakeWebhook.counter = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "sub", "board.db")
        self.sender = self.make()

    def make(self, timeout=10.0):
        return StatusBoardSender(URL, "Spiral", StatusBoardStore(self.path),
                                 timeout=timeout, webhook_factory=FakeWebhook)

    def stored(self):
        return StatusBoardStore(self.path).get("Spiral")

    def test_first_send_posts_and_saves_id(self):
        self.sender.send(np())
        self.assertEqual(calls(), [("execute", "msg1")])
        s = self.stored()
        self.assertEqual(s.message_id, "msg1")
        self.assertEqual(s.last_value, "DJ|Artist|Song|Album")

    def test_second_send_edits_same_message(self):
        self.sender.send(np())
        self.sender.send(np(track="Other"))
        self.assertEqual(calls(), [("execute", "msg1"), ("edit", "msg1")])
        self.assertEqual(self.stored().last_value, "DJ|Artist|Other|Album")

    def test_same_track_is_not_resent(self):
        self.sender.send(np())
        self.sender.send(np())
        self.assertEqual(len(FakeWebhook.instances), 1)

    def test_elapsed_only_change_is_not_resent(self):
        self.sender.send(np())
        self.sender.send(np(elapsed="1:30"))
        self.assertEqual(len(FakeWebhook.instances), 1)

    def test_recreate_keeps_editing_same_message(self):
        self.sender.send(np())
        again = self.make()
        again.send(np(track="Other"))
        self.assertEqual(calls(), [("execute", "msg1"), ("edit", "msg1")])

    def test_restart_rewrites_same_track_once(self):
        # A new sender (container restart) edits its message on the first
        # event even if the track is unchanged, so a new layout shows at once.
        self.sender.send(np())
        again = self.make()
        again.send(np())
        again.send(np())
        self.assertEqual(calls(), [("execute", "msg1"), ("edit", "msg1")])

    def test_failed_startup_rewrite_is_retried(self):
        self.sender.send(np())
        again = self.make()
        FakeWebhook.script = [FakeResp(500)]
        again.send(np())
        again.send(np())
        self.assertEqual(calls(), [("execute", "msg1"), ("edit", "msg1"),
                                   ("edit", "msg1")])

    def test_deleted_message_reposts(self):
        self.sender.send(np())
        FakeWebhook.script = [FakeResp(404)]
        with self.assertLogs("status_board", level="WARNING"):
            self.sender.send(np(track="B"))
        self.assertEqual(calls(), [("execute", "msg1"), ("edit", "msg1"),
                                   ("execute", "msg2")])
        self.assertEqual(self.stored().message_id, "msg2")
        self.sender.send(np(track="C"))
        self.assertEqual(calls()[-1], ("edit", "msg2"))

    def test_failures_keep_id_and_do_not_raise(self):
        self.sender.send(np())
        FakeWebhook.script = [FakeResp(500), requests.exceptions.Timeout("t")]
        with self.assertLogs("status_board", level="ERROR"):
            self.sender.send(np(track="B"))
            self.sender.send(np(track="B"))
        s = self.stored()
        self.assertEqual((s.message_id, s.last_value), ("msg1", "DJ|Artist|Song|Album"))
        self.sender.send(np(track="B"))
        self.assertEqual(calls()[-1], ("edit", "msg1"))
        self.assertEqual(self.stored().last_value, "DJ|Artist|B|Album")

    def test_failed_first_post_saves_nothing_and_retries(self):
        FakeWebhook.script = [FakeResp(500)]
        with self.assertLogs("status_board", level="ERROR"):
            self.sender.send(np())
        self.assertIsNone(self.stored())
        self.sender.send(np())
        self.assertEqual(calls()[-1][0], "execute")
        self.assertEqual(self.stored().message_id, "msg1")

    def test_timeout_is_passed_to_every_webhook(self):
        s = self.make(timeout=4.5)
        s.send(np())
        s.send(np(track="B"))
        self.assertEqual([w.timeout for w in FakeWebhook.instances], [4.5, 4.5])
        self.assertEqual(self.make().timeout, 10.0)

    def test_title_starts_with_station_name(self):
        d = format_status(np(), "Spiral")
        self.assertTrue(d["title"].startswith("Spiral"))
        self.assertIn("Song", d["title"])
        self.assertEqual(d["description"].split("\n")[0], "from _Album_ by Artist (3:00)")
        self.assertEqual(d["thumbnail_url"], "http://art/x.png")
        self.assertIsNotNone(d["timestamp"].tzinfo)
        self.assertEqual(format_status(np(album=""), "S")["description"].split("\n")[0],
                         "Artist (3:00)")

    def test_board_shows_discord_relative_start_and_end_times(self):
        d = format_status(np(), "S")
        self.assertEqual(d["description"].split("\n")[1],
                         f"started <t:{START}:R> · ends <t:{START + 180}:R>")

    def test_no_end_time_when_duration_unknown_but_live(self):
        live = np(dj="DJ Spud", duration_secs=0)
        live.live = True
        self.assertEqual(format_status(live, "S")["description"],
                         f"from _Album_ by Artist (3:00)\nstarted <t:{START}:R>"
                         "\n[LIVE] DJ Spud")

    def test_no_timing_line_for_fallback_data(self):
        # Fallback data has no real start time or duration.
        self.assertEqual(format_status(np(duration_secs=0), "S")["description"],
                         "from _Album_ by Artist (3:00)\nwith DJ")

    def test_station_text_is_escaped_but_album_italics_kept(self):
        d = format_status(np(track="_gestures_directions_", artist="No*oN",
                             album="Ambient_Italy"), "Outer Limits")
        self.assertEqual(d["title"], r"Outer Limits: \_gestures\_directions\_")
        self.assertTrue(d["description"].startswith(r"from _Ambient\_Italy_ by No\*oN"))

    def test_autodj_name_shown_when_not_live(self):
        d = format_status(np(dj="Igor"), "Outer Limits")
        self.assertTrue(d["description"].endswith("\nwith Igor"))
        self.assertNotIn("[LIVE]", d["description"])

    def test_autodj_name_is_escaped_and_omitted_when_blank(self):
        self.assertTrue(format_status(np(dj="Spud_Bot"), "S")["description"]
                        .endswith("\nwith " + r"Spud\_Bot"))
        self.assertNotIn("with", format_status(np(dj=""), "S")["description"])

    def test_live_dj_shown_on_board_only_when_live(self):
        live = np(dj="DJ Spud")
        live.live = True
        self.assertTrue(format_status(live, "S")["description"]
                        .endswith("\n[LIVE] DJ Spud"))
        self.assertNotIn("[LIVE]", format_status(np(), "S")["description"])

    def test_recently_played_section(self):
        h = [PlayedTrack(START - 600, "Jack Hertz", "Artemis & Orion"),
             PlayedTrack(START - 900, "Colin Rayment", "Slow Build")]
        d = format_status(np(dj="Roshi", history=h), "S")["description"]
        self.assertTrue(d.endswith(
            "\nwith Roshi\n\n**Recently played**\n"
            f"<t:{START - 600}:t> / <t:{START - 600}:R>: Jack Hertz - Artemis & Orion\n"
            f"<t:{START - 900}:t> / <t:{START - 900}:R>: Colin Rayment - Slow Build"))

    def test_no_recently_played_without_history(self):
        self.assertNotIn("Recently played", format_status(np(), "S")["description"])

    def test_recently_played_is_escaped(self):
        d = format_status(np(history=[PlayedTrack(START, "No*oN", "a_b")]), "S")
        self.assertIn(r"No\*oN - a\_b", d["description"])

    def test_logs_never_contain_the_webhook_url(self):
        FakeWebhook.script = [requests.exceptions.ConnectionError(f"boom {URL}")]
        with self.assertLogs("status_board", level="DEBUG") as cm:
            self.sender.send(np())
            self.sender.send(np())
        text = "\n".join(cm.output)
        self.assertNotIn("SECRET-TOKEN", text)
        self.assertNotIn("discord.com", text)


if __name__ == "__main__":
    unittest.main()
