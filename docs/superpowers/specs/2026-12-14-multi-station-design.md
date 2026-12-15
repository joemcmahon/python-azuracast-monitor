# Multi-Station Now-Playing: Design (discord-az-monitor)

**Date:** 2026-12-14
**Status:** Draft for Joe's review.
**Supersedes for this repo:** the discord-az-monitor and "Compose and containers" sections of
`greedy-shark/docs/superpowers/specs/2026-11-11-multi-station-monitoring-design.md`, and the plan
`greedy-shark/docs/superpowers/plans/2026-11-11-multi-station-monitoring-discord-az-monitor.md`.
That plan was never executed. This document keeps its substance and changes what has moved since.
**Baseline:** `main` at `9d56e5f` (station shortcode `one`, hardcoded).

## Intent

RadioSpiral will run several stations on one AzuraCast server (spiral.radio). Today this monitor
posts now-playing for the main station, ONE (shortcode `one`), to ONE's Discord channel. ONE keeps that
running list of every track. Listeners and staff should also be able to see at a glance what **every**
station is playing, ONE included, in one place, without flooding any channel with per-track posts.

## Goals

1. ONE's now-playing stays exactly as it is: a new message in ONE's channel for each track.
2. A new Discord channel, **#all-channels** (the "status board"), holds **one message per station,
   ONE included**. Each message is edited in place when the track changes. No new posts, no pings.
   *(Changed 2026-12-14: November kept ONE off the board. Joe now wants every station on it.)*
3. Each secondary station can be switched on independently. They will come online in AzuraCast one
   at a time, and none exists yet (AzuraCast today lists only `one` and `rstest`).
4. Adding a station is: create its AzuraCast station, add one small station file and one compose
   entry, and switch it on.

## Non-goals

- One process watching every station. (Decided in November: one container per station, one image.
  greedy-shark is built the same way.)
- A Discord notice when a monitor can't reconnect. (Decided in November: the music stopping is the
  louder signal. Revisit if a frozen board misleads people.)
- A `deploy.sh` like greedy-shark's. Possible follow-up; not in this round.
- Changes to greedy-shark.

## Anti-goals (would make this a failure even if it works)

- A secondary station posting into ONE's channel, or interleaving its history there.
- A test run posting to a production channel.
- The production container losing its webhook during the upgrade.
- A webhook URL ending up in the image, in git, or in a log line.

## Constraints

- **Webhook URLs live only in `.env`** on the host. Station files (`stations/<name>.env`) hold
  non-secret settings only and override `.env`. This is the convention greedy-shark already uses in
  production. (The November plan put each board webhook in its station file; this replaces that.)
- **The image never contains `.env`.** Today the `Dockerfile` does `COPY *.py .env .`, so ONE's
  webhook exists *only* inside the current image. The upgrade must give the container
  `env_file: [.env]` from the host before the first rebuild.
- With only today's `.env` (`NOW_PLAYING_WEBHOOK`, `LOG_LEVEL`, ...) the main container behaves as
  it does now: server `spiral.radio`, shortcode `one`, AutoDJ name `Spud the Ambient Robot`.
- Python 3.10, no new third-party dependencies (`sqlite3` is stdlib). Tests use `unittest`, which CI
  runs. Be polite to the server: one SSE connection per station, no polling.

## Approaches considered

- **A. Update the November plan and build all of it (chosen by Joe).** Station settings from env, board
  mode, no secrets in the image, Discord timeouts, the title-parsing fix, heartbeat and healthcheck,
  a generalised restarter. Bigger, but nothing in it is speculative: each piece answers a failure
  we've seen or a November decision. Chosen because no secondary station exists yet, so there's no
  deadline.
- **B. Ship the minimum for the first secondary station, the rest later.** Faster to a first board
  message. Not needed while there's no station to show.
- **C. One process for all stations.** Ruled out by the November decision and by greedy-shark's shape.

For ONE, which now feeds both its own channel and the board:

- **One container doing both (chosen by Joe).** One SSE connection; each track change goes to two
  senders. Each sender catches its own failures, so one channel's trouble can't stop the other.
- **Two containers for ONE, one per job.** Simpler per container, but doubles ONE's connections to
  AzuraCast and lets the two drift apart (one reconnecting while the other isn't).

## Design

### Settings (one place reads env)

| Variable | Default | Notes |
|---|---|---|
| `STATION_SERVER` | `spiral.radio` | |
| `STATION_SHORTCODE` | `one` | AzuraCast shortcode |
| `STATION_NAME` | the shortcode | display name, starts each board message |
| `AUTODJ_NAME` | `Spud the Ambient Robot` | shown when nobody is live; secondary stations may use another persona |
| `POST_TRACKS` | on for the main station, else off | new message per track to `NOW_PLAYING_WEBHOOK` |
| `STATUS_BOARD` | off | keep this station's message on the board up to date |
| `MAIN_STATION_SHORTCODE` | `one` | see "Which channel" below |
| `NOW_PLAYING_WEBHOOK` | none | ONE's channel; in `.env` |
| `STATUS_BOARD_WEBHOOK` | none | #all-channels; in `.env`, shared by every station |
| `STATE_DIR` | `.` | heartbeat and board state |
| `WEBHOOK_TIMEOUT` | 10 s | every Discord call |
| `SSE_READ_TIMEOUT` | 300 s | today's value, now configurable |
| `DRY_RUN` | off | log what would be posted; never build a webhook |

Error messages name the variable and never contain a webhook value.

### What each container does

A container has up to two jobs, each with its own sender, both fed from the one SSE connection:

| Station | `POST_TRACKS` | `STATUS_BOARD` |
|---|---|---|
| ONE (main) | on | on |
| each secondary | off | on |

Each track change is handed to every enabled sender in turn. Each sender catches and logs its own
failures, so a board failure never stops ONE's per-track posts, and vice versa. Each keeps its own
"last value sent" so neither skips a change because the other already handled it.

### Which channel a container posts to

Because every container loads `.env`, a secondary container *can see* `NOW_PLAYING_WEBHOOK`. Three
rules keep it out of ONE's channel:

1. **The board sender reads only `STATUS_BOARD_WEBHOOK`.** If board mode is on and that is empty or
   invalid, the container exits non-zero with a message naming the variable. It never falls back to
   `NOW_PLAYING_WEBHOOK`.
2. **Per-track posting is allowed only for the main station.** If `POST_TRACKS` is on and
   `STATION_SHORTCODE` is not `MAIN_STATION_SHORTCODE`, the container refuses to start. *(My call.
   It makes the anti-goal impossible rather than merely unlikely.)*
3. **A container with nothing to do refuses to start.** A secondary station whose file forgets
   `STATUS_BOARD=true` has both jobs off; it exits non-zero instead of running silently.

With only today's `.env`, ONE posts per track and, because `STATUS_BOARD` defaults off, stays off
the board until `STATUS_BOARD=true` and `STATUS_BOARD_WEBHOOK` are added. The upgrade is a no-op for
ONE until then.

### Board mode

- First run: post the station's message and save the returned message ID.
- Each track change: edit that message. A change in elapsed time alone is not a change; the same four
  fields the existing duplicate check compares are what count (DJ, artist, track, album).
- Message deleted (404 on edit): post a new one and save the new ID.
- Any other failure (other status, timeout, exception): log it without the URL, keep the saved ID,
  don't crash. The next track change tries again.
- Board messages appear in #all-channels in the order they were first posted: ONE first, then each
  station as it comes online. Reordering means deleting the messages and letting them repost.
- Message ID and last value are kept in a per-station SQLite file in that station's state volume,
  so a container recreate (every deploy) keeps editing the same message.
- Each message starts with the station name, so an orphaned one is recognisable. Otherwise it shows
  what ONE's per-track posts show (track, album and artist, DJ when live, cover art, start time).
  *(My call: one familiar format across both channels.)*
- `discord-webhook==1.3.1` supports this (`execute()` captures the ID, `edit()` PATCHes). This is
  confirmed in the library source but not yet against Discord; check it on the test stack.

### Robustness (applies to every container)

- **Title parsing.** `azclient.py:150` does `parts[:-2].join(' - ')`, which raises `AttributeError`
  for a title with three or more " - " parts and an empty album. Fix: last part is the album, the
  rest re-joined with " - " is the track. Add a regression test.
- **One bad event never drops the connection.** Invalid JSON, unexpected payloads, or a parse failure
  are logged and skipped (falling back to the raw title and artist where possible). Nothing escapes
  `run()` except exceptions from the callback.
- **Timeouts.** Every webhook `execute`/`edit` has `WEBHOOK_TIMEOUT`. The library's default is none,
  so today a Discord call that never answers would block the SSE loop.
- **One retry layer.** `ResilientRunner` stays the only reconnect logic (infinite retries, existing
  backoff). Two fixes to it: a non-200 reply from the SSE endpoint is a failed attempt, and a
  connection that closes before delivering any event is a failed attempt. Both back off instead of
  reconnecting immediately. The first event on a connection resets the backoff.
- **Heartbeat.** A file in `STATE_DIR`, touched when an SSE event arrives or a connection succeeds,
  never from a timer. A Docker healthcheck fails if it is older than `HEARTBEAT_MAX_AGE`
  (default 900 s = read timeout 300 + backoff cap 300 + margin).

### Compose

- `az-now-playing` (ONE: per-track posts plus its board message). It keeps
  `container_name: az-now-playing` for continuity. `env_file: [.env, stations/one.env]`,
  `STATE_DIR=/state`, volume `./state/one:/state`. `stations/one.env` sets `STATUS_BOARD=true` once
  #all-channels exists.
- One service per secondary station, from a shared `x-` template: `env_file: [.env,
  stations/<name>.env]` (station file wins), its own state volume, no `container_name`.
- **Each secondary service has its own profile** named after the station, so stations switch on
  individually: `COMPOSE_PROFILES=inner docker compose up -d`. *(Replaces November's single
  `secondary` profile, which would start every secondary station at once. greedy-shark has the same
  limitation; changing it there is out of scope here.)*
- Station names and shortcodes for the secondary stations are **unknown until they exist in
  AzuraCast.** The repo ships `stations/<name>.env.example` placeholders for `pulse`, `inner` and
  `outer`, each saying "confirm the shortcode in AzuraCast".
- Every monitor container carries the label `az-monitor.stack=<stack>` (`prod` by default, `test` in
  the test stack) and the healthcheck. The main container's name is overridable
  (`MAIN_CONTAINER_NAME`, default `az-now-playing`) so a test stack can't collide with production.
- **Restarter**, generalised: a small `restarter.sh` in `docker:cli`, selecting containers by its own
  stack's label, so the test stack's restarter never touches production and vice versa.
  Each minute it restarts any labelled container reported unhealthy. Once a day, at or after
  `RESTART_AT` (default `05:00`), it restarts all labelled containers, as today's restarter does for
  `az-now-playing` alone. If it starts after 05:00 with no record for today, it records today as done
  without restarting, so recreating the restarter mid-day doesn't bounce every monitor.
- `.gitignore`: `stations/*.env`, `state/`, `*.sqlite3`. `*.example` files stay tracked.
  `.dockerignore`: `.env`, `.venv`, `.git`, `__pycache__`, `state/`, `stations/*.env`, `*.log`.

### Testing and the test stack

- Unit tests as in the November plan (settings, status board, heartbeat, runner backoff, parsing,
  wiring, restarter script, compose file shape). CI runs `python -m unittest discover -v` and imports
  every module.
- **Test stack:** a separate compose project (`docker compose -p az-test ...`) on the same host, with
  its own state directory and test Discord webhooks, never production ones. It watches `rstest`
  (AzuraCast's test station) as a stand-in secondary station, and `one` with both jobs on.
  **Discord: greedy-shark's test channels** (Joe's decision), with new webhooks created there for
  this stack: one standing in for ONE's channel, one for #all-channels. If there is only one test
  channel, both webhooks can point at it. The November design assumed a separate test AzuraCast
  server; `rstest` on the production server is what's actually available.
- Verify on the test stack: ONE's test container posts per track *and* keeps its board message;
  board message edited in place across track changes; a container
  recreate keeps editing it; deleting the message makes it repost; the restarter against a real
  Docker daemon.

### Rollout

1. Land the code (one feature branch, reviewed).
2. Run the test stack against `rstest` until board mode behaves.
3. Production, ONE only: put `.env` on `env_file`, stop the old restarter, `docker compose up -d
   --build`. Confirm ONE still posts to its channel.
4. Create #all-channels and its webhook. Add `STATUS_BOARD_WEBHOOK` to `.env`, set
   `STATUS_BOARD=true` in `stations/one.env`, and recreate `az-now-playing`. ONE's board message
   appears.
5. As each secondary station appears in AzuraCast: confirm its shortcode, copy its station file from
   the example, and start it with its profile.

## Left to the builder

Module and file layout; test layout; exact board message wording (must start with the station name);
the restarter's internal state file; README wording. The November plan's task breakdown is a good
starting point, updated for the changes above (notably: a container runs a list of senders, not one).

## Verified vs not

- Verified against this repo (2026-12-14): `Dockerfile` copies `.env`; the title bug is at
  `azclient.py:150`; the SSE read timeout is hardcoded at 300 (`azclient.py:71`); AutoDJ name
  hardcoded (`azclient.py:120`); `discord-webhook==1.3.1` pinned; CI runs only `test_azclient`;
  AzuraCast lists stations `one` and `rstest` only; `rstest` is online and playing via AutoDJ
  (0 listeners), so it can stand in for a secondary station.
- Not verified: Discord's handling of webhook edits and of 404 on a deleted message; that SSE
  keepalives arrive as events (the heartbeat also updates on reconnect, which covers it if they
  don't); per-service Compose profiles and the restarter against a real daemon.
