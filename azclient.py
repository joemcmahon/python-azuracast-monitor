import json
import pprint
import sseclient
import urllib.parse
import os
import time
import logging
from typing import Callable, NamedTuple, Optional

from datetime import datetime
from collections import namedtuple
from dataclasses import dataclass, field

from settings import DEFAULT_AUTODJ_NAME

# Configure logging
logger = logging.getLogger(__name__)

HISTORY_LENGTH = 5


class PlayedTrack(NamedTuple):
    """One past track from AzuraCast's song_history."""
    played_at: int
    artist: str
    title: str


@dataclass
class NowPlayingResponse:
    """The NowPlayingResponse encapsulates the usually-desired
       data from the SSE response. The SSE now-playing data
       contains much more than the data captured here; if you
       want things like the play history, etc., they are
       available; expanding this object and extract_metadata
       will be necessary to capture them.
    """
    dj: str
    live: bool
    duration: str
    elapsed: str
    start: datetime
    artist: str
    track: str
    album: str
    artURL: str
    # Raw track length in seconds; 0 when unknown (live sets, fallback data).
    duration_secs: int = 0
    # Most recent past tracks, newest first; not part of equality.
    history: list = field(default_factory=list)

    def __eq__(self, other) -> bool:
        if not isinstance(other, NowPlayingResponse):
            return False
        if other is None:
            return False
        return (self.dj == other.dj and
               self.artist == other.artist and
               self.track == other.track and
               self.album == other.album)

def convert(seconds):
    """Convert a duration in seconds to HH::M::SS"""
    hours = seconds // 3600
    seconds %= 3600
    minutes = seconds // 60
    seconds %= 60
    return f"{hours:02}:{minutes:02}:{seconds:02}"

class SSEConnectionError(Exception):
    """The SSE endpoint answered with an unusable status. Carries no URL."""


def with_urllib3(url, headers, timeout=30, read_timeout=300):
    """Get a streaming response for the given event feed using urllib3.

    Args:
        url: The SSE endpoint URL
        headers: HTTP headers for the request
        timeout: Connection timeout in seconds (default: 30)
        read_timeout: Seconds without data before the read fails (default: 300)

    Returns:
        urllib3 HTTPResponse object

    Raises:
        SSEConnectionError: On any status other than 200
        urllib3.exceptions.HTTPError: On HTTP errors
        urllib3.exceptions.TimeoutError: On timeout
    """
    import urllib3
    http = urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=timeout, read=read_timeout),
        retries=False  # We'll handle retries at a higher level
    )
    response = http.request('GET', url, preload_content=False, headers=headers)
    if response.status != 200:
        status = response.status
        response.release_conn()
        raise SSEConnectionError(f"SSE endpoint returned HTTP {status}")
    return response

def construct_sse_url(server, shortcode):
    """Builds out an Azuracast SSE URL.

       - server: the domain name of your Azuracast server
       - shortcode: the station's "shortcode" name, found in the station
                    profile on your Azuracast server
    """
    subs = {
        "subs": {
            f"station:{shortcode}": {"recover": True}
        }
     }
    json_subs = json.dumps(subs, separators=(',', ':'))
    json_subs = json_subs.replace("True", "true").replace("False", "false")
    encoded_query = urllib.parse.quote(json_subs)

    baseURL = f"https://{server}"
    return f"{baseURL}/api/live/nowplaying/sse?cf_connect={encoded_query}"

def build_sse_client(server, shortcode, read_timeout=300):
    """Constructs an SSE client for the given server and shortcode."""
    headers = {'Accept': 'text/event-stream'}
    response = with_urllib3(construct_sse_url(server, shortcode), headers,
                            read_timeout=read_timeout)
    return sseclient.SSEClient(response)

def formatted_result(result):
    """
    formatted _result returns a string version of the
    captured data. Useful for logging or debugging.
    """
    on_album = ""
    if result.album != "":
        on_album = f" on \"{result.album}\""
    return f"[{result.start}] \"{result.track}\", by {result.artist}{on_album} {result.elapsed}/{result.duration}\n" + f"DJ: {result.dj} {result.live}\n"

def _fix_quirks(streamer, artist, track, album):
    """Work around streamer quirks; returns (artist, track, album)."""
    if streamer == "Cypress Rosewood":
        # Tony's metadata has the track name in 'artist'
        # and the artist name in 'track'; 'album' is unset.
        return track, artist, album
    if album == "":
        parts = track.split(' - ')
        if len(parts) == 2:
            track = parts[0]
            album = parts[1]
        if len(parts) > 2:
            album = parts[-1]
            track = ' - '.join(parts[:-1])
    return artist, track, album


def _text(value):
    """A metadata field as a string; None becomes empty."""
    return "" if value is None else str(value)


def _extract_history(np):
    """The last HISTORY_LENGTH well-formed song_history entries, newest
    first. Malformed entries are skipped; a missing history is empty."""
    entries = np.get('song_history')
    if not isinstance(entries, list):
        return []
    history = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        played_at = entry.get('played_at')
        song = entry.get('song')
        if (not isinstance(played_at, int) or isinstance(played_at, bool)
                or not isinstance(song, dict)):
            continue
        artist, title, _ = _fix_quirks(_text(entry.get('streamer')),
                                       _text(song.get('artist')),
                                       _text(song.get('title')),
                                       _text(song.get('album')))
        history.append(PlayedTrack(played_at, artist, title))
        if len(history) == HISTORY_LENGTH:
            break
    return history


def extract_metadata(np, autodj_name=DEFAULT_AUTODJ_NAME):
    """
    This function takes a record from the SSE client and
    extracts the metadata from it into a NowPlayingResponse.
    """
    livestatus = np['live']

    now_playing = np['now_playing']
    song = now_playing['song']
    streamer = autodj_name
    live = ""
    if livestatus['is_live']:
        streamer = livestatus['streamer_name']
        live = '[LIVE]'
    duration_secs = now_playing['duration']
    elapsed = now_playing['elapsed']
    started_datestamp = now_playing['played_at']
    artist = song['artist']
    track = song['title']
    album = song['album']
    artwork_url = song['art']
    start_datetime = datetime.fromtimestamp(started_datestamp)
    formatted_runtime = convert(duration_secs)
    formatted_elapsed = convert(elapsed)
    artist, track, album = _fix_quirks(streamer, artist, track, album)

    return NowPlayingResponse(
                streamer, live, formatted_runtime, formatted_elapsed,
                start_datetime, artist, track, album, artwork_url,
                duration_secs, history=_extract_history(np))


def fallback_metadata(np, autodj_name=DEFAULT_AUTODJ_NAME):
    """
    Defensively builds a NowPlayingResponse from whatever title and
    artist the payload offers. Returns None if there is neither.
    """
    if not isinstance(np, dict):
        return None
    now_playing = np.get('now_playing')
    song = now_playing.get('song') if isinstance(now_playing, dict) else None
    if not isinstance(song, dict):
        return None
    title = song.get('title') or ""
    artist = song.get('artist') or ""
    if not title and not artist:
        return None
    return NowPlayingResponse(
        autodj_name, "", "00:00:00", "00:00:00", datetime.now(),
        artist, title, song.get('album') or "", song.get('art') or "")


def _has_station_data(payload, station_key):
    """True if a connect payload carries now-playing data for station_key.

    AzuraCast's push server accepts a subscription to any channel name, so
    a wrong shortcode still appears in 'subs'; it just has no publications.
    """
    try:
        return bool(payload['connect']['subs'][station_key]['publications'])
    except (KeyError, TypeError):
        return False


# Run the client, passing parsed messages to the callback
def run(client, callback, shortcode, autodj_name=DEFAULT_AUTODJ_NAME,
        on_event: Optional[Callable[[], None]] = None):
    """
    Runs the client created by build_sse_client and
    makes a callback to the function of your choice
    each time a new event occurs.

    Args:
        client: SSE client created by build_sse_client
        callback: Function to call with each NowPlayingResponse
        shortcode: Station shortcode (must match the one used in build_sse_client)
        autodj_name: DJ name shown when no live streamer is connected
        on_event: Optional function called for every event before parsing

    Example:
        client = build_sse_client("spiral.radio", "one")
        run(client, lambda result: print(formatted_result(result)), "one")

    The callback receives a NowPlayingResponse object for every event
    returned by the SSE server; you must monitor these events and
    decide which ones to process. Malformed events are skipped so that
    one bad event cannot end the connection; callback exceptions propagate.
    """
    station_key = f"station:{shortcode}"
    warned_missing_subscription = False
    for event in client.events():
        if on_event is not None:
            try:
                on_event()
            except Exception:
                logger.exception("on_event hook failed")

        try:
            payload = json.loads(event.data)
        except (ValueError, TypeError):
            logger.debug("Skipping event with invalid JSON")
            continue
        if not isinstance(payload, dict):
            logger.debug("Skipping non-object event")
            continue
        if ('connect' in payload and not warned_missing_subscription
                and not _has_station_data(payload, station_key)):
            warned_missing_subscription = True
            logger.warning("no now-playing data for %s on connect; check "
                           "STATION_SHORTCODE (or the station may be offline)",
                           station_key)

        if 'connect' in payload:
            try:
                np = payload['connect']['subs'][station_key]['publications'][0]['data']['np']
            except (KeyError, IndexError, TypeError):
                logger.debug("Skipping connect event without now-playing data")
                continue
        elif 'channel' in payload:
            try:
                np = payload['pub']['data']['np']
            except (KeyError, TypeError):
                logger.debug("Skipping channel event without now-playing data")
                continue
        else:
            logger.debug("Skipping event with neither connect nor channel")
            continue

        try:
            result = extract_metadata(np, autodj_name)
        except Exception:
            logger.exception("extract_metadata failed; trying fallback")
            result = fallback_metadata(np, autodj_name)
            if result is None:
                logger.debug("No usable fallback metadata; skipping event")
                continue

        if 'channel' in payload and os.getenv("AZ_CLIENT_DEBUG"):
            print(formatted_result(result))
        callback(result)
