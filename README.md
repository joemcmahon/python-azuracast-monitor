# python-azuracast-monitor
An SSE-driven Azuracast metadata monitor

# Why this app
Azuracast's Icecast server doesn't seem to provide the stream metadata we were
used to having with our old broadcast software; it definitely does not when
accessed via https. Fortunately Azuracast provides a number of high-frequency
metadata update APIs, including an SSE (server-sent events) one.

This allowed me to write an SSE client to extract data from the extremely
detailed JSON provided by the Azuracast SSE API and then call a callback for
each event received.

The associated monitor program takes these events, checks to see if the
metadata has changed, and sends a message to our discord with nicely-formatted
messages, including the album cover.

The monitor app uses webhooks, as they are very easy to use, but there's no
reason that you couldn't write a channel-based one.

# Configuration
Settings live in two kinds of file, both loaded by `docker compose`:

 - `.env`: shared settings and **all webhook URLs**. This is the only place
   secrets go. Copy `.env.example` to start.
 - `stations/<name>.env`: non-secret, per-station settings, loaded after `.env`
   (so they override it). Copy the matching `stations/<name>.env.example`.

Neither file is baked into the Docker image. Compose also reads `.env` in the
project directory for `${...}` interpolation, so `AZ_MONITOR_STACK`,
`MAIN_CONTAINER_NAME` and `AZ_MONITOR_IMAGE` set there take effect.

| Variable | Where | Default | Meaning |
|---|---|---|---|
| `NOW_PLAYING_WEBHOOK` | `.env` | none (required when `POST_TRACKS` is on) | Webhook for the main station's per-track posts |
| `STATUS_BOARD_WEBHOOK` | `.env` | none (required when `STATUS_BOARD` is on) | Webhook for the #all-channels board |
| `MAIN_STATION_SHORTCODE` | `.env` | `one` | Shortcode of the main station |
| `WEBHOOK_TIMEOUT` | `.env` | `10` | Seconds to wait on a Discord request |
| `SSE_READ_TIMEOUT` | `.env` | `300` | Seconds of SSE silence before reconnecting |
| `HEARTBEAT_MAX_AGE` | `.env` | `900` | Seconds without a heartbeat before the healthcheck fails (SSE read timeout 300 + backoff cap 300 + margin). Keep it above `SSE_READ_TIMEOUT` + 300; the monitor logs a warning at startup if not. A non-positive or non-numeric value is ignored (with a message) and 900 is used |
| `DRY_RUN` | `.env` | `false` | Log instead of posting to Discord |
| `LOG_LEVEL` | `.env` | `INFO` | DEBUG, INFO, WARNING, ERROR or CRITICAL |
| `AZ_CLIENT_DEBUG` | `.env` | empty | Any non-empty value logs extracted SSE metadata |
| `BOT_TOKEN` | `.env` | none | Reserved for future use |
| `STATION_SERVER` | station file | `spiral.radio` | AzuraCast host |
| `STATION_SHORTCODE` | station file | `one` | AzuraCast station shortcode |
| `STATION_NAME` | station file | the shortcode | Display name |
| `AUTODJ_NAME` | station file | `Spud the Ambient Robot` | Name of the station's AutoDJ host, shown on the board as "with <name>" when nobody is live. Secondary stations inherit ONE's persona unless they set this |
| `POST_TRACKS` | station file | true for the main station only | Post per-track messages. Compose forces it to `false` for the secondary services, so a secondary can never post into ONE's channel |
| `STATUS_BOARD` | station file | `false` | Maintain this station's board message |
| `STATE_DIR` | compose | `.` (compose sets `/state`) | Set by compose; do not set it yourself |
| `AZ_MONITOR_STACK` | `.env` (compose) | `prod` | Stack label used by the restarter |
| `MAIN_CONTAINER_NAME` | `.env` (compose) | `az-now-playing` | Main container's name |
| `AZ_MONITOR_IMAGE` | `.env` (compose) | `az-now-playing:latest` | Image tag |

Boolean settings (`POST_TRACKS`, `STATUS_BOARD`, `DRY_RUN`) accept
`1/true/yes/on` and `0/false/no/off` (any case). Any other non-blank value,
such as `ture`, is refused at startup with an error naming the variable;
blank or unset means the default.


# Running it
To run the monitor directly, install `requirements.txt`, set the variables
above in your environment (or a `.env`), and run `python azmonitor.py`. To run
the tests, install `requirements-dev.txt` (adds PyYAML for the compose tests)
and run `python -m unittest discover -v`.

With Docker, `docker compose up -d --build` starts the main station and the
restarter. Each monitor has a healthcheck fed by a heartbeat file in its state
directory. The `restarter` service restarts any container of its stack that is
unhealthy, and restarts the whole stack once a day at `RESTART_AT` (default
05:00 UTC: the `docker:cli` container has no `TZ`, same as the old restarter), because Python's memory use in the SSE monitor creeps up over time. It
only touches containers labelled with its own `AZ_MONITOR_STACK`.

# Multiple stations
Each station runs in its own container and does up to two jobs:

 1. **Per-track posts** (`POST_TRACKS`): the nicely-formatted now-playing
    message with album art. On by default for the main station (ONE) only.
 2. **Status board** (`STATUS_BOARD`): one message per station in the
    #all-channels channel, edited in place as tracks change, posted through
    `STATUS_BOARD_WEBHOOK`. It shows when the track started and when it
    ends using Discord's relative timestamps, which each reader's Discord
    app keeps current, so the message is edited only when the track changes,
    plus once when the container starts so layout changes show right away.

ONE is the main station (shortcode `one`) and starts by default. The
secondary stations are Pulse (`pulse`), Inner Sanctum (`inner_sanctum`) and
Outer Limits (`outer_limits`); their example files already carry these
shortcodes. Each has its own compose profile (`pulse`, `inner`, `outer`), so it
starts only when asked:

    cp stations/inner.env.example stations/inner.env
    COMPOSE_PROFILES=inner docker compose up -d

To make the active secondaries permanent, put `COMPOSE_PROFILES=inner,...` in
`.env`. Then a plain `docker compose up -d --build` also rebuilds and
recreates those stations, instead of leaving them on the old image.

# Test stack
Run a second stack beside production from a separate checkout so it cannot
disturb it:

    git worktree add ../discord-az-monitor-test
    cd ../discord-az-monitor-test

In that checkout's `.env`, put webhooks for test channels, plus

    AZ_MONITOR_STACK=test
    MAIN_CONTAINER_NAME=az-test-now-playing
    AZ_MONITOR_IMAGE=az-now-playing:test

create `stations/one.env` with `STATUS_BOARD=true` (the main service has no
profile, so it always starts), and point `stations/inner.env` at the `rstest`
station. Then run

    COMPOSE_PROFILES=inner docker compose -p az-test up -d --build

`AZ_MONITOR_IMAGE` keeps the build from retagging production's image, and the
stack label keeps the test restarter away from production containers.
Check with `docker ps --filter label=az-monitor.stack=test`.

# Upgrading production
The old image had `.env` baked in; the new one does not. In order:

 1. Run `git pull` on `main` in the production checkout.
 2. Keep `.env` on the host next to `docker-compose.yml`; compose's `env_file`
    loads it.
 3. Create `stations/one.env` from `stations/one.env.example`
    (`STATUS_BOARD=false` until #all-channels exists) **before** `docker
    compose up`, because a missing `env_file` makes compose fail.
 4. Check the running container belongs to this compose project:
    `docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' az-now-playing`
    should print this directory's project name. If it does not (the old
    container was started some other way), run `docker rm -f az-now-playing`
    right before `up`; expect a brief gap in posts. Also check the host `.env`
    parses under compose: plain `KEY=value` lines only (`docker compose config
    --no-interpolate` reports problems, but it prints secrets, so eyeball the
    file instead if anyone is watching).
 5. Run `docker compose up -d --build`. This recreates `az-now-playing` and
    the restarter.
 6. Verify: `docker logs az-now-playing` should show `Connecting to
    spiral.radio/one`, and `docker run --rm az-now-playing:latest ls -a`
    should show no `.env`.
 7. To turn on ONE's board message later, add `STATUS_BOARD_WEBHOOK` to
    `.env`, set `STATUS_BOARD=true` in `stations/one.env`, then run
    `docker compose up -d`.
