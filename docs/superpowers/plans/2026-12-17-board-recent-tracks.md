# Board Recently Played Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each station's status board message lists the last five played tracks with clock time and live relative time.

**Architecture:** `extract_metadata` copies the first five `song_history` entries from the SSE payload into a new `history` field on `NowPlayingResponse`. `format_status` adds a "Recently played" section built from that field to the embed description. The sender and its edit logic are unchanged.

**Tech Stack:** Python 3, unittest/pytest, discord-webhook.

**Spec:** `docs/superpowers/specs/2026-12-17-board-recent-tracks-design.md`

## Global Constraints

- Line format: `<t:N:t> / <t:N:R>: Artist - Track`, where N is `played_at` as an int. Newest first, at most 5.
- Section header: `**Recently played**`, after a blank line, and only when the history is non-empty.
- No DJ names and no albums in history lines. Artist and title go through `escape_markdown`.
- No new API calls. `NowPlayingResponse.__eq__` stays unchanged.
- A missing or malformed history never raises.

## Review Focus

- Payload without `song_history` (older AzuraCast, rstest): no section and no error. Tested in Task 1.
- `song_history` entry missing `song` or `played_at`, or not a dict: that entry is skipped and the others kept. Tested in Task 1.
- Markdown characters in history artist or title (`_`, `*`): escaped, like the title. Tested in Task 2.
- Fewer than five entries (a fresh station): it shows what there is. Tested in Task 2.
- An entry with empty artist: it shows ` - Title`. That's acceptable, and it never crashes. Covered by Task 1's use of `.get(..., "")`.

---

### Task 1: Extract play history

**Files:**
- Modify: `azclient.py` (`NowPlayingResponse` at ~19-48, `extract_metadata` at ~127-171)
- Test: `test_azclient.py` (`TestExtractMetadata`)

**Interfaces:**
- Produces: `PlayedTrack(NamedTuple)` in `azclient.py` with fields `played_at: int`, `artist: str`, `title: str`. Also `NowPlayingResponse.history: list[PlayedTrack] = field(default_factory=list)` as the last field, after `duration_secs`. `fallback_metadata` leaves it empty.

- [ ] **Step 1: Write the failing tests** in `TestExtractMetadata`

```python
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

def test_history_does_not_affect_equality(self):
    a = extract_metadata(self.sample_data)
    self.sample_data["song_history"] = [
        {"played_at": 1, "song": {"artist": "A", "title": "T"}}]
    self.assertEqual(a, extract_metadata(self.sample_data))
```

Add `PlayedTrack` to the `from azclient import (...)` list.

- [ ] **Step 2: Run them and check they fail**

Run: `python3 -m pytest test_azclient.py -q -k history`
Expected: an ImportError on `PlayedTrack`, then the tests fail.

- [ ] **Step 3: Implement it**

Add the `PlayedTrack` NamedTuple and the `history` field. Add a helper `_extract_history(np) -> list[PlayedTrack]` that skips any entry that isn't a dict, has no int `played_at`, or has no dict `song`. It uses `song.get("artist") or ""` and `song.get("title") or ""` and stops after 5 entries. Pass its result as `history=` in `extract_metadata`'s return. Do not apply the Cypress Rosewood swap to history (the spec leaves DJs out).

- [ ] **Step 4: Run the whole suite and check it passes**

Run: `python3 -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add azclient.py test_azclient.py
git commit -m "feat: capture the last five tracks of play history"
```

### Task 2: Show history on the board

**Files:**
- Modify: `status_board.py` (`format_status` at ~77-95)
- Test: `test_status_board.py`

**Interfaces:**
- Consumes: `PlayedTrack` and `NowPlayingResponse.history` from Task 1.
- Produces: no new public names. `format_status` output gains the section.

- [ ] **Step 1: Write the failing tests**

Add a `history=None` parameter to the test helper `np()`. It passes `history=history or []` through.

```python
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
```

Import `PlayedTrack` from `azclient`.

- [ ] **Step 2: Run them and check they fail**

Run: `python3 -m pytest test_status_board.py -q -k recently`
Expected: `test_recently_played_section` and `test_recently_played_is_escaped` fail.

- [ ] **Step 3: Implement it**

In `format_status`, after the DJ lines, if `response.history` is non-empty, append `"\n\n**Recently played**"` and then one `"\n<t:N:t> / <t:N:R>: {artist} - {title}"` line per entry, with artist and title escaped.

- [ ] **Step 4: Run the whole suite and check it passes**

Run: `python3 -m pytest -q`
Expected: all pass, including the existing `endswith("\nwith Igor")` tests, because their `np()` has no history.

- [ ] **Step 5: Commit**

```bash
git add status_board.py test_status_board.py
git commit -m "feat: show recently played tracks on the status board"
```
