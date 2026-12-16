"""
Test suite for azclient.py

Run with: python -m pytest test_azclient.py -v
or: python test_azclient.py
"""
import unittest
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime
import json
import os

from azclient import (
    NowPlayingResponse,
    PlayedTrack,
    convert,
    construct_sse_url,
    extract_metadata,
    fallback_metadata,
    formatted_result,
    run,
    SSEConnectionError,
    with_urllib3,
)


class TestNowPlayingResponse(unittest.TestCase):
    """Test NowPlayingResponse dataclass"""

    def test_equality_same_metadata(self):
        """Test that two responses with same metadata are equal"""
        resp1 = NowPlayingResponse(
            dj="DJ Test",
            live="[LIVE]",
            duration="00:03:45",
            elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist Name",
            track="Track Title",
            album="Album Name",
            artURL="http://example.com/art.jpg"
        )
        resp2 = NowPlayingResponse(
            dj="DJ Test",
            live="[LIVE]",
            duration="00:03:45",
            elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist Name",
            track="Track Title",
            album="Album Name",
            artURL="http://example.com/art.jpg"
        )
        self.assertEqual(resp1, resp2)

    def test_equality_different_metadata(self):
        """Test that responses with different metadata are not equal"""
        resp1 = NowPlayingResponse(
            dj="DJ Test", live="", duration="00:03:45", elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist 1", track="Track 1", album="Album 1", artURL=""
        )
        resp2 = NowPlayingResponse(
            dj="DJ Test", live="", duration="00:03:45", elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist 2", track="Track 1", album="Album 1", artURL=""
        )
        self.assertNotEqual(resp1, resp2)

    def test_equality_ignores_timing_fields(self):
        """Test that equality ignores duration, elapsed, start, live, artURL"""
        resp1 = NowPlayingResponse(
            dj="DJ Test", live="", duration="00:03:45", elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist", track="Track", album="Album", artURL="url1"
        )
        resp2 = NowPlayingResponse(
            dj="DJ Test", live="[LIVE]", duration="00:05:00", elapsed="00:02:30",
            start=datetime(2025, 1, 1, 13, 0, 0),
            artist="Artist", track="Track", album="Album", artURL="url2"
        )
        self.assertEqual(resp1, resp2)


class TestConvert(unittest.TestCase):
    """Test time conversion function"""

    def test_convert_zero_seconds(self):
        self.assertEqual(convert(0), "00:00:00")

    def test_convert_seconds_only(self):
        self.assertEqual(convert(45), "00:00:45")

    def test_convert_minutes_and_seconds(self):
        self.assertEqual(convert(125), "00:02:05")

    def test_convert_hours_minutes_seconds(self):
        self.assertEqual(convert(3665), "01:01:05")

    def test_convert_large_value(self):
        self.assertEqual(convert(7265), "02:01:05")


class TestConstructSSEUrl(unittest.TestCase):
    """Test SSE URL construction"""

    def test_construct_sse_url(self):
        """Test that SSE URL is correctly formatted"""
        url = construct_sse_url("spiral.radio", "one")
        self.assertIn("https://spiral.radio", url)
        self.assertIn("/api/live/nowplaying/sse", url)
        self.assertIn("cf_connect=", url)
        self.assertIn("station%3Aone", url)

    def test_construct_sse_url_different_station(self):
        """Test with different server and shortcode"""
        url = construct_sse_url("test.server.com", "teststation")
        self.assertIn("https://test.server.com", url)
        self.assertIn("teststation", url)


class TestExtractMetadata(unittest.TestCase):
    """Test metadata extraction from SSE events"""

    def setUp(self):
        """Create sample SSE data"""
        self.sample_data = {
            "live": {
                "is_live": False,
                "streamer_name": ""
            },
            "now_playing": {
                "duration": 225,
                "elapsed": 80,
                "played_at": 1704110400,
                "song": {
                    "artist": "Test Artist",
                    "title": "Test Track",
                    "album": "Test Album",
                    "art": "https://example.com/art.jpg"
                }
            }
        }

    def test_extract_metadata_basic(self):
        """Test basic metadata extraction"""
        result = extract_metadata(self.sample_data)
        self.assertIsInstance(result, NowPlayingResponse)
        self.assertEqual(result.artist, "Test Artist")
        self.assertEqual(result.track, "Test Track")
        self.assertEqual(result.album, "Test Album")
        self.assertEqual(result.artURL, "https://example.com/art.jpg")

    def test_extract_metadata_keeps_raw_timing(self):
        """The board needs the real start time and length in seconds"""
        result = extract_metadata(self.sample_data)
        self.assertEqual(result.duration_secs, 225)
        self.assertEqual(int(result.start.timestamp()), 1704110400)

    def test_extract_metadata_live_stream(self):
        """Test extraction when stream is live"""
        self.sample_data["live"]["is_live"] = True
        self.sample_data["live"]["streamer_name"] = "Live DJ"
        result = extract_metadata(self.sample_data)
        self.assertEqual(result.dj, "Live DJ")
        self.assertEqual(result.live, "[LIVE]")

    def test_extract_metadata_cypress_rosewood_quirk(self):
        """Test the Cypress Rosewood metadata swap"""
        self.sample_data["live"]["is_live"] = True
        self.sample_data["live"]["streamer_name"] = "Cypress Rosewood"
        self.sample_data["now_playing"]["song"]["artist"] = "Track Name"
        self.sample_data["now_playing"]["song"]["title"] = "Artist Name"
        self.sample_data["now_playing"]["song"]["album"] = ""

        result = extract_metadata(self.sample_data)
        self.assertEqual(result.artist, "Artist Name")
        self.assertEqual(result.track, "Track Name")

    def test_extract_metadata_track_with_dash_separator(self):
        """Test parsing track - album from title"""
        self.sample_data["now_playing"]["song"]["title"] = "Track Name - Album Name"
        self.sample_data["now_playing"]["song"]["album"] = ""

        result = extract_metadata(self.sample_data)
        self.assertEqual(result.track, "Track Name")
        self.assertEqual(result.album, "Album Name")

    def test_extract_metadata_empty_album(self):
        """Test handling of empty album field"""
        self.sample_data["now_playing"]["song"]["album"] = ""
        result = extract_metadata(self.sample_data)
        self.assertEqual(result.album, "")

    def test_extract_metadata_history_first_five_newest_first(self):
        self.sample_data["song_history"] = [
            {"played_at": 1704110000 - i * 300,
             "song": {"artist": f"A{i}", "title": f"T{i}"}} for i in range(7)]
        h = extract_metadata(self.sample_data).history
        self.assertEqual(len(h), 5)
        self.assertEqual(h[0], PlayedTrack(1704110000, "A0", "T0"))
        self.assertEqual(h[4].title, "T4")

    def test_extract_metadata_history_missing_is_empty(self):
        self.assertEqual(extract_metadata(self.sample_data).history, [])

    def test_extract_metadata_history_skips_malformed_entries(self):
        self.sample_data["song_history"] = [
            "junk", {"played_at": 1}, {"song": {"artist": "X", "title": "Y"}},
            {"played_at": 1704110000, "song": {"artist": "A", "title": "T"}}]
        self.assertEqual(extract_metadata(self.sample_data).history,
                         [PlayedTrack(1704110000, "A", "T")])

    def test_history_splits_album_out_of_title(self):
        self.sample_data["song_history"] = [
            {"played_at": 1, "streamer": "",
             "song": {"artist": "A", "title": "Track - Album", "album": ""}}]
        self.assertEqual(extract_metadata(self.sample_data).history,
                         [PlayedTrack(1, "A", "Track")])

    def test_history_applies_cypress_rosewood_swap(self):
        self.sample_data["song_history"] = [
            {"played_at": 1, "streamer": "Cypress Rosewood",
             "song": {"artist": "The Title", "title": "The Artist", "album": ""}}]
        self.assertEqual(extract_metadata(self.sample_data).history,
                         [PlayedTrack(1, "The Artist", "The Title")])

    def test_history_non_string_fields_never_break_extraction(self):
        self.sample_data["song_history"] = [
            {"played_at": 1, "song": {"artist": 42, "title": None}}]
        self.assertEqual(extract_metadata(self.sample_data).history,
                         [PlayedTrack(1, "42", "")])

    def test_history_does_not_affect_equality(self):
        a = extract_metadata(self.sample_data)
        self.sample_data["song_history"] = [
            {"played_at": 1, "song": {"artist": "A", "title": "T"}}]
        self.assertEqual(a, extract_metadata(self.sample_data))


class TestFormattedResult(unittest.TestCase):
    """Test formatted result output"""

    def test_formatted_result_with_album(self):
        """Test formatting with album information"""
        resp = NowPlayingResponse(
            dj="Test DJ", live="", duration="00:03:45", elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist", track="Track", album="Album", artURL=""
        )
        result = formatted_result(resp)
        self.assertIn("Track", result)
        self.assertIn("Artist", result)
        self.assertIn("Album", result)

    def test_formatted_result_without_album(self):
        """Test formatting without album information"""
        resp = NowPlayingResponse(
            dj="Test DJ", live="", duration="00:03:45", elapsed="00:01:20",
            start=datetime(2025, 1, 1, 12, 0, 0),
            artist="Artist", track="Track", album="", artURL=""
        )
        result = formatted_result(resp)
        self.assertIn("Track", result)
        self.assertIn("Artist", result)
        self.assertNotIn('on ""', result)


def _np(title="Test Track", artist="Test Artist", album="Test Album"):
    return {
        "live": {"is_live": False, "streamer_name": ""},
        "now_playing": {
            "duration": 225, "elapsed": 80, "played_at": 1704110400,
            "song": {"artist": artist, "title": title, "album": album,
                     "art": "https://example.com/art.jpg"},
        },
    }


class TestParsingHardening(unittest.TestCase):
    def test_three_part_title_with_empty_album(self):
        result = extract_metadata(_np(title="Artist - Track - Remix", album=""))
        self.assertEqual(result.track, "Artist - Track")
        self.assertEqual(result.album, "Remix")

    def test_autodj_name_is_configurable(self):
        np = _np()
        self.assertEqual(extract_metadata(np, autodj_name="Robot X").dj, "Robot X")
        self.assertEqual(extract_metadata(np).dj, "Spud the Ambient Robot")

    def test_fallback_metadata_uses_raw_fields(self):
        np = {"now_playing": {"song": {"title": "T", "artist": "A"}}}
        result = fallback_metadata(np, autodj_name="Bot")
        self.assertEqual(result.track, "T")
        self.assertEqual(result.artist, "A")
        self.assertEqual(result.album, "")
        self.assertEqual(result.artURL, "")
        self.assertEqual(result.duration, "00:00:00")
        self.assertEqual(result.duration_secs, 0)
        self.assertEqual(result.dj, "Bot")

    def test_fallback_metadata_none_without_title_or_artist(self):
        self.assertIsNone(fallback_metadata({"now_playing": {"song": {}}}))
        self.assertIsNone(fallback_metadata({}))
        self.assertIsNone(fallback_metadata("nope"))


class FakeEvent:
    def __init__(self, data):
        self.data = data


class FakeClient:
    def __init__(self, datas):
        self._events = [FakeEvent(d) for d in datas]

    def events(self):
        return iter(self._events)


class TestRun(unittest.TestCase):
    def _valid_channel(self):
        return json.dumps({"channel": "station:one", "pub": {"data": {"np": _np()}}})

    def test_run_survives_bad_events(self):
        datas = [
            "not json",
            "{}",
            json.dumps({"connect": {"client": "x"}}),
            json.dumps({"channel": "station:one",
                        "pub": {"data": {"np": {"live": {"is_live": False},
                                                "now_playing": {"song": {}}}}}}),
            self._valid_channel(),
        ]
        got = []
        with self.assertLogs("azclient", level="ERROR"):
            run(FakeClient(datas), got.append, "one")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].track, "Test Track")

    def test_run_falls_back_when_extract_fails(self):
        np = {"now_playing": {"song": {"title": "T", "artist": "A"}}}
        data = json.dumps({"channel": "station:one", "pub": {"data": {"np": np}}})
        got = []
        with self.assertLogs("azclient", level="ERROR"):
            run(FakeClient([data]), got.append, "one")
        self.assertEqual([g.track for g in got], ["T"])

    def test_run_calls_on_event_for_every_event(self):
        calls = []

        def on_event():
            calls.append(1)
            raise RuntimeError("boom")

        with self.assertLogs("azclient", level="ERROR"):
            run(FakeClient(["x", "{}", self._valid_channel()]),
                lambda r: None, "one", on_event=on_event)
        self.assertEqual(len(calls), 3)

    def test_callback_exceptions_propagate(self):
        def cb(r):
            raise ValueError("cb")
        with self.assertRaises(ValueError):
            run(FakeClient([self._valid_channel()]), cb, "one")

    def test_debug_print_only_when_env_set(self):
        env = {k: v for k, v in os.environ.items() if k != "AZ_CLIENT_DEBUG"}
        with patch.dict(os.environ, env, clear=True), \
                patch("builtins.print") as mock_print:
            run(FakeClient([self._valid_channel()]), lambda r: None, "one")
        mock_print.assert_not_called()
        with patch.dict(os.environ, {"AZ_CLIENT_DEBUG": "1"}), \
                patch("builtins.print") as mock_print:
            run(FakeClient([self._valid_channel()]), lambda r: None, "one")
        mock_print.assert_called_once()



class TestWithUrllib3(unittest.TestCase):
    URL = "https://secret.example.com/api/live/nowplaying/sse?x=1"

    def _pool(self, status):
        pool = MagicMock()
        pool.request.return_value = MagicMock(status=status)
        return pool

    def test_non_200_raises_sse_connection_error(self):
        for status in (503, 404):
            with patch("urllib3.PoolManager", return_value=self._pool(status)):
                with self.assertRaises(SSEConnectionError) as cm:
                    with_urllib3(self.URL, {})
            self.assertIn(str(status), str(cm.exception))
            self.assertNotIn("secret.example.com", str(cm.exception))
        resp = MagicMock(status=200)
        pool = MagicMock()
        pool.request.return_value = resp
        with patch("urllib3.PoolManager", return_value=pool):
            self.assertIs(with_urllib3(self.URL, {}), resp)

    def test_read_timeout_reaches_urllib3(self):
        with patch("urllib3.PoolManager", return_value=self._pool(200)) as pm:
            with_urllib3(self.URL, {}, read_timeout=77)
        self.assertEqual(pm.call_args.kwargs["timeout"].read_timeout, 77)

class TestWrongShortcodeWarning(unittest.TestCase):
    def _connect(self, key):
        np = {"live": {"is_live": False, "streamer_name": ""},
              "now_playing": {"duration": 1, "elapsed": 0, "played_at": 1,
                              "song": {"artist": "a", "title": "t",
                                       "album": "b", "art": ""}}}
        return json.dumps({"connect": {"subs": {key: {"publications": [
            {"data": {"np": np}}]}}}})

    def _warnings(self, cm):
        return [r for r in cm.records if r.levelname == "WARNING"]

    def test_wrong_shortcode_warns_once_per_run(self):
        datas = [self._connect("station:other"), self._connect("station:other")]
        with patch.dict("os.environ", {"AZ_CLIENT_DEBUG": ""}):
            with self.assertLogs("azclient", level="DEBUG") as cm:
                run(FakeClient(datas), Mock(), "mine")
        warnings = self._warnings(cm)
        self.assertEqual(len(warnings), 1)
        msg = warnings[0].getMessage()
        self.assertIn("station:mine", msg)
        self.assertIn("STATION_SHORTCODE", msg)
        self.assertNotIn("http", msg)

    def test_unknown_station_subscribed_without_data_warns(self):
        # What spiral.radio really sends for a shortcode that does not exist:
        # the subscription is accepted but carries no publications.
        real = json.dumps({"connect": {
            "client": "c", "version": "6.2.4 OSS", "ping": 25, "session": "s",
            "subs": {"station:nosuchstation": {
                "recoverable": True, "epoch": "1797376107",
                "positioned": True, "was_recovering": True}}}})
        with patch.dict("os.environ", {"AZ_CLIENT_DEBUG": ""}):
            with self.assertLogs("azclient", level="DEBUG") as cm:
                run(FakeClient([real]), Mock(), "nosuchstation")
        warnings = self._warnings(cm)
        self.assertEqual(len(warnings), 1)
        self.assertIn("station:nosuchstation", warnings[0].getMessage())

    def test_correct_shortcode_does_not_warn(self):
        got = []
        with patch.dict("os.environ", {"AZ_CLIENT_DEBUG": ""}):
            with self.assertNoLogs("azclient", level="WARNING"):
                run(FakeClient([self._connect("station:mine")]), got.append, "mine")
        self.assertEqual(len(got), 1)

    def test_second_run_can_warn_again(self):
        for _ in range(2):
            with patch.dict("os.environ", {"AZ_CLIENT_DEBUG": ""}):
                with self.assertLogs("azclient", level="DEBUG") as cm:
                    run(FakeClient([self._connect("station:other")]), Mock(), "mine")
            self.assertEqual(len(self._warnings(cm)), 1)


if __name__ == '__main__':
    unittest.main()
