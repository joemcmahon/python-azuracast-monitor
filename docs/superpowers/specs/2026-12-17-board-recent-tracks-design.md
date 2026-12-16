# Status board: recently played tracks

## Why
Listeners ask "what was that last track?" or "what was playing ten minutes
ago?". Each station's status board message should answer that without
opening AzuraCast.

## What
Under the current track's lines, each station's board message gets a
"Recently played" list of the last five tracks, newest first:

```
Recently played
1:05 PM / 12 minutes ago: Jack Hertz - Artemis & Orion
12:56 PM / 21 minutes ago: Colin Rayment - The Slow Build of a Merging Season
...
```

- Each line is `<t:N:t> / <t:N:R>: Artist - Track`. Here N is the track's
  `played_at`. Discord shows the clock time in each reader's own timezone
  and locale (so "1:05 PM" or "13:05", not a literal "1:05pm"), and keeps
  the relative part current without any edits.
- No DJ names and no albums in the list.
- Artist and title are markdown-escaped, like the rest of the board.

## Non-goals
- No history on ONE's per-track post.
- No extra API calls. The data comes from `song_history` in the SSE
  now-playing payload we already receive. It excludes the current track and
  holds 15 entries today.
- No extra edits. The history changes only when the track changes, and the
  board already edits then. The rewrite at startup picks up the new layout.

## Approaches
- **A, chosen:** plain lines added to the embed description. It looks the
  same on phone and desktop, and it's the smallest change.
- B, rejected: one embed field per past track. Phones stack the fields, so
  four station cards would get tall in #all-channels.

## Design
- `NowPlayingResponse` gets a `history` list of (played_at epoch seconds,
  artist, title), default empty. `extract_metadata` fills it from the first
  five `song_history` entries. `fallback_metadata` leaves it empty. It is
  not part of `__eq__`, which stays as it is.
- `format_status` adds a blank line, then "Recently played", then one line
  per entry. If the history is empty, it leaves the whole section out.
- If the payload has no history, or an entry is malformed, that is skipped
  quietly and never breaks the board update.

## Left to the builder
- Exact names, and whether "Recently played" is bold.
- Tests: format with full, partial and empty history; extraction from a
  payload with and without `song_history`.
