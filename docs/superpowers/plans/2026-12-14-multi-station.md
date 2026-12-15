# Multi-Station Now-Playing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run `discord-az-monitor` once per station from one image. ONE keeps posting every track to its own channel and also keeps a message on the #all-channels status board. Each secondary station keeps only its board message. No secrets go in the image, and a heartbeat provides the health signal.

**Architecture:** A new `settings.py` is the only place env is read and validated. It decides which jobs a container runs (per-track posts, board message, or both). `azmonitor.py` builds one sender per job and fans each track change out to all of them through one SSE connection. Each sender guards its own failures and keeps its own "last sent" state. A new `status_board.py` holds the SQLite store and the edit-in-place sender. Compose runs one service per station, each with its own profile, plus one restarter that selects containers by label.

**Tech Stack:** Python 3.10, `discord-webhook==1.3.1`, `sseclient-py==1.8.0`, `urllib3==2.8.0`, stdlib `sqlite3`/`unittest`, Docker Compose v5, POSIX `sh` in `docker:cli`.

**Spec:** `docs/superpowers/specs/2026-12-14-multi-station-design.md` (on this branch).

**Repo and baseline:** `/home/joemcmahon/discord-az-monitor`, branch `feat/multi-station` (from `main` 9d56e5f plus the design commit). Never commit to `main`. Test command: `.venv/bin/python -m unittest discover -v` (baseline: 17 tests pass, all in `test_azclient.py`). Docker is installed on this host, which is also **production**: do not run `docker compose up`, `down`, `restart` or `build` from this directory during these tasks. `docker compose config` is read-only and allowed.

## Global Constraints

- With only today's `.env` (`NOW_PLAYING_WEBHOOK`, `LOG_LEVEL`, ...), the main container behaves as it does now: server `spiral.radio`, shortcode `one`, AutoDJ name `"Spud the Ambient Robot"`, a new message per track to `NOW_PLAYING_WEBHOOK`, and no board message.
- Webhook URLs live only in `.env`. `stations/<name>.env` holds non-secret settings and is loaded after `.env`, so it overrides it.
- The board sender reads only `STATUS_BOARD_WEBHOOK` and never falls back to `NOW_PLAYING_WEBHOOK`.
- Per-track posting is allowed only when `STATION_SHORTCODE == MAIN_STATION_SHORTCODE`. A container with both jobs off refuses to start.
- Never log or echo a webhook URL or token. Error messages name the variable, never the value.
- Every webhook `execute`/`edit` carries an explicit timeout (default 10 s). The SSE read timeout defaults to 300 s and is configurable.
- `ResilientRunner` stays the only retry layer: infinite retries, existing backoff, no second watchdog, no exit-after-retries.
- The heartbeat is touched only on a received SSE event or a successful (re)connect, never from a timer.
- The image never contains `.env`. `.gitignore` covers `stations/*.env`, `state/` and `*.sqlite3`; `*.example` files stay tracked.
- Python 3.10, no new runtime dependencies. One dev-only dependency, `pyyaml`, in `requirements-dev.txt` for compose-file tests (Task 7). CI runs `python -m unittest discover -v`.

## Review Focus

1. A secondary station whose file forgets `STATUS_BOARD=true`, or sets `POST_TRACKS=true`, must refuse to start and never post to ONE's channel (Task 1: `test_post_tracks_refused_for_secondary`, `test_no_jobs_refused`).
2. When the board edit fails (timeout, 500, exception), ONE's per-track post must still go out, and the other way round (Task 6: `test_one_sender_failure_does_not_stop_the_other`).
3. A container recreate must keep editing the same board message instead of posting a new one (Task 5: `test_recreate_keeps_editing_same_message`).
4. One malformed SSE event, or a title with three or more " - " parts, must not drop the connection (Task 2: `test_run_survives_bad_events`, `test_three_part_title_with_empty_album`).
5. A test stack started from another checkout must not collide with, or be restarted by, production (Task 7: `test_restarter_filters_by_stack`, `test_container_name_is_overridable`).

## File Structure

- Create: `settings.py`, `heartbeat.py`, `healthcheck.py`, `status_board.py`, `restarter.sh`, `.dockerignore`, `stations/one.env.example`, `stations/pulse.env.example`, `stations/inner.env.example`, `stations/outer.env.example`.
- Create tests: `test_settings.py`, `test_heartbeat.py`, `test_resilient_runner.py`, `test_status_board.py`, `test_azmonitor.py`, `test_deploy_config.py`, `test_restarter.py`.
- Modify: `azclient.py`, `resilient_runner.py`, `azmonitor.py`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `.gitignore`, `README.md`, `.github/workflows/test.yml`, `test_azclient.py`.

---

### Task 1: Settings (`settings.py`)

**Files:** Create `settings.py`, `test_settings.py`. Modify `.github/workflows/test.yml`.

**Interfaces:**
- Produces:
  - Constants `DEFAULT_AUTODJ_NAME = "Spud the Ambient Robot"`, `WEBHOOK_PREFIX = "https://discord.com/api/webhooks/"`.
  - `class SettingsError(ValueError)`.
  - `parse_bool(value: str | None, default: bool = False) -> bool`: true for `1/true/yes/on`, false for `0/false/no/off` (case-insensitive, stripped); anything else, `None` or `""` returns `default`.
  - `@dataclass(frozen=True) class Settings` with fields `station_server: str`, `station_shortcode: str`, `station_name: str`, `autodj_name: str`, `main_station_shortcode: str`, `post_tracks: bool`, `status_board: bool`, `now_playing_webhook: str | None`, `status_board_webhook: str | None`, `state_dir: str`, `webhook_timeout: float`, `sse_read_timeout: float`, `dry_run: bool`.
  - `load_settings(environ: Mapping[str, str]) -> Settings`, with these defaults: `STATION_SERVER` `spiral.radio`, `STATION_SHORTCODE` `one`, `STATION_NAME` = the shortcode, `AUTODJ_NAME` = `DEFAULT_AUTODJ_NAME`, `MAIN_STATION_SHORTCODE` `one`, `POST_TRACKS` = (shortcode == main shortcode), `STATUS_BOARD` false, `STATE_DIR` `.`, `WEBHOOK_TIMEOUT` 10, `SSE_READ_TIMEOUT` 300, `DRY_RUN` false.
    The rules, in order, each raising `SettingsError`:
    1. `post_tracks` with shortcode ≠ main shortcode is refused; the message names `POST_TRACKS`.
    2. Both jobs off is refused; the message names `STATUS_BOARD`.
    3. Timeouts must be positive numbers; the message names the variable.
    4. Unless `dry_run`, each enabled job's webhook must be non-blank and start with `WEBHOOK_PREFIX`; the message names the variable.

    A disabled job's webhook field is `None` even if the variable is set. So a board-only container never holds `NOW_PLAYING_WEBHOOK`.

- [ ] **Step 1: Write failing tests** (`unittest`, `test_settings.py`; `VALID = "https://discord.com/api/webhooks/1/abc"`, `VALID2 = ".../2/def"`):
  - `test_defaults_preserve_prod`: `{NOW_PLAYING_WEBHOOK: VALID}` → server `spiral.radio`, shortcode `one`, station_name `one`, AutoDJ default, `post_tracks True`, `status_board False`, `status_board_webhook None`, timeouts `10.0`/`300.0`, `state_dir "."`.
  - `test_main_station_both_jobs`: `{NOW_PLAYING_WEBHOOK: VALID, STATUS_BOARD: "true", STATUS_BOARD_WEBHOOK: VALID2}` → both jobs on, each webhook in its own field.
  - `test_secondary_board_only`: `{STATION_SHORTCODE: "inner", STATUS_BOARD: "true", STATUS_BOARD_WEBHOOK: VALID2, NOW_PLAYING_WEBHOOK: VALID}` → `post_tracks False`, `now_playing_webhook None`, `status_board_webhook == VALID2`.
  - `test_post_tracks_refused_for_secondary`: as above plus `POST_TRACKS: "true"` → `SettingsError` mentioning `POST_TRACKS`.
  - `test_no_jobs_refused`: `{STATION_SHORTCODE: "inner", NOW_PLAYING_WEBHOOK: VALID}` → `SettingsError` mentioning `STATUS_BOARD`.
  - `test_board_requires_its_own_webhook`: `{STATUS_BOARD: "true", NOW_PLAYING_WEBHOOK: VALID}` → `SettingsError` mentioning `STATUS_BOARD_WEBHOOK`, and `VALID` not in its text.
  - `test_invalid_webhooks_rejected` (subTest each): missing, `"   "`, `"http://example.com/x"`.
  - `test_dry_run_allows_missing_webhooks`.
  - `test_numeric_settings_validated` (subTest `"abc"`, `"0"`, `"-5"` for `WEBHOOK_TIMEOUT` and `SSE_READ_TIMEOUT`).
  - `test_parse_bool` table, including `None`, `""`, `" TRUE "`, `"off"`, `"maybe"`.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_settings -v`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `settings.py` to the interface (stdlib only).
- [ ] **Step 4: Update CI** in `.github/workflows/test.yml`: the test step runs `python -m unittest discover -v`, and the import check adds `settings`. Do this now so every later test runs in CI.
- [ ] **Step 5: Run** the full suite. Expected: all pass.
- [ ] **Step 6: Commit** `feat: settings module deciding each container's jobs and webhooks`

---

### Task 2: Parsing fix, per-event guard, AutoDJ name

**Files:** Modify `azclient.py` (`extract_metadata` lines 111-156, `run` lines 158-192), `test_azclient.py`.

**Interfaces:**
- Consumes: `DEFAULT_AUTODJ_NAME` (Task 1).
- Produces:
  - `extract_metadata(np: dict, autodj_name: str = DEFAULT_AUTODJ_NAME) -> NowPlayingResponse`. The AutoDJ name replaces the hardcoded string at line 120. Title split: with exactly two ` - ` parts, behaviour is unchanged; with more, `track = ' - '.join(parts[:-1])` and `album = parts[-1]`.
  - `fallback_metadata(np, autodj_name: str = DEFAULT_AUTODJ_NAME) -> NowPlayingResponse | None`. It builds a response defensively with `.get` from `now_playing.song` title and artist: album and art empty if missing, duration `"00:00:00"`, `start = datetime.now()`. It returns `None` if `np` is not a dict or has neither a title nor an artist.
  - `run(client, callback, shortcode, autodj_name: str = DEFAULT_AUTODJ_NAME, on_event: Callable[[], None] | None = None)`:
    - `on_event()` is called first for every event, before any parsing; an exception from it is logged and ignored.
    - Invalid JSON, a payload with neither `connect` nor `channel`, or missing keys: logged at debug, event skipped.
    - An `extract_metadata` exception is logged with its traceback and replaced by `fallback_metadata`; if that returns `None`, the event is skipped.
    - Exceptions from `callback` propagate.
    - The `formatted_result` debug print happens only when `AZ_CLIENT_DEBUG` is set and non-empty. Today `os.getenv(...) != ""` is true when the variable is unset.

- [ ] **Step 1: Write failing tests** in `test_azclient.py`:
  - `test_three_part_title_with_empty_album`: title `"Artist - Track - Remix"` with empty album gives track `"Artist - Track"` and album `"Remix"`, with no exception.
  - `test_autodj_name_is_configurable`: with `is_live` false, `extract_metadata(np, autodj_name="Robot X").dj == "Robot X"`; the default is still `"Spud the Ambient Robot"`.
  - `test_fallback_metadata_uses_raw_fields`, `test_fallback_metadata_none_without_title_or_artist`.
  - `test_run_survives_bad_events`: a fake client whose `events()` yields objects with `.data` of non-JSON, `"{}"`, a `connect` payload without `subs`, a `channel` payload whose song lacks keys, and one valid `channel` event. `run` returns normally; the callback receives the valid event.
  - `test_run_calls_on_event_for_every_event`: 3 events give 3 calls, and an `on_event` that raises does not stop `run`.
  - `test_debug_print_only_when_env_set`: with `AZ_CLIENT_DEBUG` unset, `print` (patched) is never called.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_azclient -v`. Expected: new tests FAIL; the three-part case raises `AttributeError`.
- [ ] **Step 3: Implement** to the interface.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `fix: 3+ part titles; guard each SSE event; configurable AutoDJ name`

---

### Task 3: No secrets in the image

**Files:** Modify `Dockerfile`, `.env.example`, `.gitignore`. Create `.dockerignore`, `test_deploy_config.py`.

**Interfaces:**
- Produces:
  - A `Dockerfile` whose `COPY`/`ADD` lines never name `.env`. It copies `*.py` only; `restarter.sh` is mounted later, not copied.
  - `.dockerignore` listing `.env`, `.venv`, `.git`, `__pycache__`, `*.log`, `state/`, `stations/*.env`.
  - `.env.example` documenting every Task 1 variable, marking which belong in `.env` (webhooks, shared settings) and which in `stations/<name>.env`.
  - `.gitignore` gaining `stations/*.env`, `state/`, `*.sqlite3`.

- [ ] **Step 1: Write failing tests** (`test_deploy_config.py`, plain file reads):
  - `test_dockerfile_does_not_copy_env`.
  - `test_dockerignore_excludes_secrets_and_state`: `.env`, `.venv`, `.git`, `state/`, `stations/*.env` present.
  - `test_env_example_documents_all_settings`: every Task 1 variable name appears.
  - `test_gitignore_covers_station_env_and_state`: entries present, and no line matching `*.example`.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_deploy_config -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the four files.
- [ ] **Step 4: Run** the full suite. Expected: pass.
- [ ] **Step 5: Commit** `fix: stop baking .env into the image; document settings`

---

### Task 4: Connection health (read timeout, backoff fixes, heartbeat, healthcheck)

**Files:** Modify `azclient.py` (`with_urllib3`, `build_sse_client`), `resilient_runner.py`. Create `heartbeat.py`, `healthcheck.py`, `test_heartbeat.py`, `test_resilient_runner.py`. Extend `test_azclient.py`.

**Interfaces:**
- Consumes: `run(..., autodj_name, on_event)` (Task 2).
- Produces:
  - `class SSEConnectionError(Exception)` in `azclient.py`. Its message carries the status code and no URL.
  - `with_urllib3(url, headers, timeout=30, read_timeout=300)`: `read_timeout` reaches `urllib3.Timeout(read=...)`, and any status other than 200 raises `SSEConnectionError`.
  - `build_sse_client(server, shortcode, read_timeout=300)`.
  - `ResilientRunner(server, shortcode, callback, max_retries=None, autodj_name=DEFAULT_AUTODJ_NAME, read_timeout=300.0, on_event=None, on_connect=None)`:
    - Forwards `read_timeout` to `build_sse_client` and `autodj_name`/`on_event` to `run`.
    - Calls `on_connect()` after each successful `build_sse_client`.
    - The first event on a connection resets the retry count and the backoff. It does this by wrapping `on_event`, then calling the caller's.
    - A `run()` that returns with no event delivered on that connection counts as a failed attempt: it increments the retry count and does a shutdown-aware `_calculate_backoff()` sleep. It never reconnects immediately.
    - All other retry behaviour is unchanged.
  - `heartbeat.py`:
    - `heartbeat_path(state_dir: str) -> str`, giving `<state_dir>/heartbeat`.
    - `class Heartbeat(path)` with `touch() -> None`, which creates parent dirs and updates the mtime.
    - `check_heartbeat(path: str, max_age: float, now: float | None = None) -> bool`.
    - `main(environ=os.environ) -> int`, reading `STATE_DIR` (default `.`) and `HEARTBEAT_MAX_AGE` (default `900`) and returning 0 or 1.
  - `healthcheck.py`: `sys.exit(main())` under `__main__`.

- [ ] **Step 1: Write failing tests:**
  - `test_heartbeat.py`:
    - `touch` creates the file and missing dirs.
    - After `os.utime` sets the mtime into the past, a second `touch` moves it forward.
    - `check_heartbeat` is False when the file is missing, True when fresh, and False when stale (pass `now`).
    - `main` returns 0 or 1 for a missing, fresh or stale file in a tmp `STATE_DIR`; the default max age is 900.
  - `test_azclient.py` (patch `urllib3.PoolManager`):
    - `test_non_200_raises_sse_connection_error`: 503 and 404 raise, 200 returns, and the message doesn't contain the URL.
    - `test_read_timeout_reaches_urllib3`.
  - `test_resilient_runner.py`. Patch `resilient_runner.build_sse_client` and `azclient.run`, and use a fake clock: patch `resilient_runner.time` so `sleep` advances `time()`.
    - `test_on_connect_called_per_successful_connect`.
    - `test_on_connect_not_called_when_build_fails`.
    - `test_settings_forwarded`.
    - `test_event_resets_backoff`.
    - `test_backoff_doubles_without_events`: doubles up to the cap of 300.
    - `test_event_less_close_backs_off_instead_of_spinning`: every sleep is positive and non-decreasing, and the shutdown check ends the loop.
- [ ] **Step 2: Run** the three test modules. Expected: FAIL.
- [ ] **Step 3: Implement** to the interfaces.
- [ ] **Step 4: Run** the full suite. Expected: pass.
- [ ] **Step 5: Commit** `feat: configurable SSE read timeout, backoff fixes, heartbeat and healthcheck`

---

### Task 5: Status board store and sender (`status_board.py`)

**Files:** Create `status_board.py`, `test_status_board.py`.

**Interfaces:**
- Consumes: `NowPlayingResponse` (azclient); from `discord_webhook==1.3.1`: `DiscordWebhook(url=..., id=..., timeout=...)`, `execute()` (sets `.id` from the response), `edit()` (PATCHes message `.id`).
- Produces:
  - `class StoredStatus(NamedTuple)`: `message_id: str`, `last_value: str`, `updated_at: float`.
  - `class StatusBoardStore(path: str)`: creates the parent dirs, the SQLite file and the table `status(station TEXT PRIMARY KEY, message_id TEXT, last_value TEXT, updated_at REAL)`. Methods: `get(station) -> StoredStatus | None` and `save(station, message_id, last_value) -> None`. Opening a connection per operation is fine.
  - `format_status(response: NowPlayingResponse, station_name: str) -> dict`, with keys `title`, `description`, `timestamp`, `thumbnail_url`. The title starts with `station_name`. The rest carries the same content as `DiscordSender`'s embed: track, album/artist and duration, start time, art.
  - `class StatusBoardSender(webhook_url, station_name, store, timeout=10.0, webhook_factory=DiscordWebhook)` with `send(response) -> None`:
    1. The value is `f"{dj}|{artist}|{track}|{album}"`. If it equals the stored `last_value`, do nothing.
    2. If there is no stored message ID: post, then save the ID and value. A failed post saves nothing.
    3. Otherwise edit the stored message, and on success update `last_value`. A 404 means the message is gone: post a new one and save the new ID. Any other status, or any exception: log it without the URL, leave the store unchanged, and never raise.

- [ ] **Step 1: Write failing tests.** Use a `FakeWebhook` that records `url`, `id`, `timeout`, embeds and calls, with scripted `execute()`/`edit()` results that set `.id` the way the library does. Put the store in a `tempfile.TemporaryDirectory`.
  - `test_first_send_posts_and_saves_id`.
  - `test_second_send_edits_same_message`.
  - `test_same_track_is_not_resent`.
  - `test_elapsed_only_change_is_not_resent`.
  - `test_recreate_keeps_editing_same_message`: a new store and sender on the same file edit the original ID and don't post.
  - `test_deleted_message_reposts`: a 404 leads to one post, and the new ID is used for the next edit.
  - `test_failures_keep_id_and_do_not_raise`: a 500, then `requests.exceptions.Timeout`, both leave the ID unchanged; a later send edits normally.
  - `test_failed_first_post_saves_nothing_and_retries`.
  - `test_timeout_is_passed_to_every_webhook`.
  - `test_title_starts_with_station_name`.
  - `test_logs_never_contain_the_webhook_url`.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_status_board -v`. Expected: FAIL.
- [ ] **Step 3: Implement** to the interfaces.
- [ ] **Step 4: Run** the full suite. Expected: pass.
- [ ] **Step 5: Commit** `feat: status-board sender that edits one message per station`

---

### Task 6: Wire it together (`azmonitor.py`)

**Files:** Modify `azmonitor.py`. Create `test_azmonitor.py`. Add `heartbeat`, `status_board` to the CI import check.

**Interfaces:**
- Consumes: Tasks 1, 2, 4 and 5.
- Produces. The module-level `NOW_PLAYING_WEBHOOK`, `STATION_SERVER`, `STATION_SHORTCODE` and `validate_environment` are removed, and importing `azmonitor` must not read env or set up handlers.
  - `send_webhook(embed_data: dict, webhook_url: str, timeout: float = 10.0) -> None`: builds `DiscordWebhook(url=webhook_url, timeout=timeout)` and still catches its own errors.
  - `DiscordSender(webhook_url: str, timeout: float = 10.0)`, with the existing `send(response)` (same dedup and embed).
  - `DryRunSender(label: str)` whose `send(response)` logs what would be posted and never touches Discord.
  - `build_senders(settings: Settings) -> list`:
    - `[DiscordSender]` when `post_tracks` is on.
    - Plus `StatusBoardSender(settings.status_board_webhook, settings.station_name, StatusBoardStore(os.path.join(state_dir, "status_board.sqlite3")), settings.webhook_timeout)` when `status_board` is on.
    - Under `dry_run`, each job becomes a `DryRunSender("post")` or `DryRunSender("board")` instead.
  - `fan_out(senders: list) -> Callable[[NowPlayingResponse], None]`: calls every sender's `send` in order. An exception from one is logged (class name only, no URL) and the rest still run.
  - `main(environ=os.environ) -> int`:
    - `load_dotenv()`, then `setup_logging()`, then `load_settings(environ)`. On `SettingsError`, log the message and return 1 without connecting.
    - Log the station and which jobs are on.
    - Build `hb = Heartbeat(heartbeat_path(settings.state_dir))` and `ResilientRunner(settings.station_server, settings.station_shortcode, fan_out(build_senders(settings)), max_retries=None, autodj_name=..., read_timeout=settings.sse_read_timeout, on_event=hb.touch, on_connect=hb.touch)`.
    - Keep the SIGINT/SIGTERM handling and return `runner.run(...)`.
  - `if __name__ == "__main__": sys.exit(main())`.

- [ ] **Step 1: Write failing tests.** Patch `azmonitor.DiscordWebhook`, `azmonitor.ResilientRunner` and `azmonitor.load_dotenv`.
  - `test_build_senders_by_jobs` (subTests): main only gives `[DiscordSender]`; main plus board gives `[DiscordSender, StatusBoardSender]`; secondary gives `[StatusBoardSender]`; dry run gives `DryRunSender`s only.
  - `test_board_sender_gets_board_webhook_only`: for a secondary, `NOW_PLAYING_WEBHOOK` is set in env, yet no constructed webhook ever has that URL.
  - `test_one_sender_failure_does_not_stop_the_other`: the first sender raises and the second still receives the response. Then the reverse order.
  - `test_dry_run_never_constructs_a_webhook`.
  - `test_discord_sender_passes_timeout`.
  - `test_main_exits_1_without_connecting_on_bad_settings`: `{STATION_SHORTCODE: "inner", NOW_PLAYING_WEBHOOK: VALID}` returns 1, and `ResilientRunner` is never constructed.
  - `test_main_wires_heartbeat_and_settings`: `on_event`/`on_connect` touch `<STATE_DIR>/heartbeat`; `read_timeout`, `autodj_name`, server and shortcode reach the runner; and `main` returns the runner's code.
  - `test_plain_post_still_dedups`: two identical responses give one post.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_azmonitor -v`. Expected: FAIL.
- [ ] **Step 3: Implement** to the interfaces and update the CI import check.
- [ ] **Step 4: Run** the full suite and `.venv/bin/python -c "import azmonitor, azclient, resilient_runner, logger_config, settings, heartbeat, status_board"`. Expected: pass.
- [ ] **Step 5: Commit** `feat: per-job senders fanned out from one connection; dry run; heartbeat wiring`

---

### Task 7: Compose, restarter, station files, README

**Files:** Modify `docker-compose.yml`, `README.md`. Create `restarter.sh`, `stations/{one,pulse,inner,outer}.env.example`, `test_restarter.py`. Extend `test_deploy_config.py`.

**Interfaces:**
- Consumes: env names (Task 1), `healthcheck.py` (Task 4).
- Produces:
  - `restarter.sh` (POSIX `sh`) loops with a 60 s sleep. Its env: `STACK` (default `prod`), `RESTART_AT` (default `05:00`), `RESTARTER_STATE` (default `/tmp/restarter.last`), and the test hooks `DOCKER` (default `docker`), `RUN_ONCE=1`, `NOW_HM`, `NOW_DAY`. Each pass:
    - (a) `docker restart` every ID from `docker ps -q --filter label=az-monitor.stack=$STACK --filter health=unhealthy`.
    - (b) Once per calendar day, at or after `RESTART_AT`, it restarts every ID from `docker ps -q --filter label=az-monitor.stack=$STACK` and records the day.
    - On the first pass, if it is already past `RESTART_AT` and no record exists, it records today without restarting.
    - Compare zero-padded `HH:MM` strings.
  - `docker-compose.yml`:
    - **`x-monitor` template:** `build: .`, `image: az-now-playing:latest`, `restart: unless-stopped`, `labels: {az-monitor.stack: "${AZ_MONITOR_STACK:-prod}"}`, healthcheck `["CMD", "python", "healthcheck.py"]` (interval 60s, timeout 10s, retries 3, start_period 60s), `environment: {STATE_DIR: /state}`.
    - **`az-now-playing`:** the template, plus `container_name: ${MAIN_CONTAINER_NAME:-az-now-playing}`, `env_file: [.env, stations/one.env]`, volume `./state/one:/state`, no profile.
    - **`now-playing-pulse`, `now-playing-inner`, `now-playing-outer`:** the template, each with `profiles: [<name>]`, `env_file: [.env, stations/<name>.env]`, volume `./state/<name>:/state`, and no `container_name`.
    - **`restarter`:** `docker:cli`, docker socket mounted, `./restarter.sh:/restarter.sh:ro`, `entrypoint: ["/bin/sh", "/restarter.sh"]`, `environment: {STACK: "${AZ_MONITOR_STACK:-prod}"}`, `restart: unless-stopped`.
    - Comments explain that `env_file` is listed per service (anchors replace lists, they don't merge) and that each secondary station has its own profile.
  - `stations/one.env.example`: `STATION_SHORTCODE=one`, `STATION_NAME=ONE`, and `STATUS_BOARD=false`, commented "set true once `STATUS_BOARD_WEBHOOK` for #all-channels is in .env". The others have `STATION_SHORTCODE=<name>` and `STATION_NAME=<name>`, both marked "PLACEHOLDER: confirm in AzuraCast", plus `STATUS_BOARD=true` and a commented `AUTODJ_NAME`. Every station file includes "No secrets here: webhook URLs belong only in .env."
  - README:
    - a settings table
    - "Multiple stations": the two jobs, the #all-channels board, station files, profiles (`COMPOSE_PROFILES=inner docker compose up -d`)
    - "Test stack": a separate checkout (`git worktree add ../discord-az-monitor-test`) with its own `.env` holding greedy-shark's test-channel webhooks, `AZ_MONITOR_STACK=test`, `MAIN_CONTAINER_NAME=az-test-now-playing`, `stations/inner.env` pointing at `rstest`, run with `COMPOSE_PROFILES=inner docker compose -p az-test up -d --build`
    - "Upgrading production" (see Deployment below)

- [ ] **Step 1: Write failing tests.**
  - `test_restarter.py` runs `sh restarter.sh` via `subprocess`. It uses a fake `DOCKER` script in a temp dir that logs its arguments and prints scripted IDs for `ps`.
    - `test_unhealthy_sweep_restarts_unhealthy_containers`.
    - `test_daily_restart_once_per_day`.
    - `test_before_restart_time_does_nothing_daily`.
    - `test_startup_after_restart_time_does_not_restart`.
    - `test_restarter_filters_by_stack`: with `STACK=test`, every `ps` call contains `label=az-monitor.stack=test` and none contains `=prod`.
  - Extend `test_deploy_config.py`. Parse `docker-compose.yml` with PyYAML: create `requirements-dev.txt` (`-r requirements.txt` plus `pyyaml`), install it into `.venv`, and mention it in the README.
    - `test_main_service_env_files`: `[".env", "stations/one.env"]`.
    - `test_secondary_services_have_own_profile_and_files`.
    - `test_container_name_is_overridable`: the main service's `container_name` contains `${MAIN_CONTAINER_NAME`; the secondary services have none.
    - `test_every_monitor_labelled_and_healthchecked`.
    - `test_station_examples_hold_no_webhooks`: no `stations/*.env.example` contains `WEBHOOK`.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest test_restarter test_deploy_config -v`. Expected: FAIL.
- [ ] **Step 3: Implement** all of the files above. Also update CI to `pip install -r requirements-dev.txt`.
- [ ] **Step 4: Verify:**
  - Run `sh -n restarter.sh`. (`shellcheck` is not installed here; say so in the report.)
  - In a temp copy of the repo, with `.env` and `stations/*.env` created from the examples and fake webhooks, run `COMPOSE_PROFILES=pulse,inner,outer docker compose config`. Expected: it exits 0, `az-now-playing` has the label `az-monitor.stack: prod`, and there are no unexpected services.
  - Run the full suite, then `git status` to confirm there are no stray files.
- [ ] **Step 5: Commit** `feat: per-station compose services and profiles, stack-scoped restarter, docs`

---

## Deployment (not for subagents; each step needs Joe's go-ahead)

1. **Test stack.** Joe creates two webhooks in greedy-shark's test channels: one standing in for ONE's channel and one for #all-channels. Set up the test checkout as in the README, with `stations/one.env` `STATUS_BOARD=true` and `stations/inner.env` → `rstest`. Verify:
   - ONE's per-track posts arrive in the test channel, and ONE's board message is edited as tracks change.
   - rstest has a board message only.
   - Recreating the containers keeps editing the same messages.
   - Deleting a board message makes it repost.
   - `docker ps --filter label=az-monitor.stack=test` lists only test containers.
2. **Production, ONE unchanged.** Copy `stations/one.env.example` to `stations/one.env` (`STATUS_BOARD=false`), confirm `.env` is on the host, then run `docker compose up -d --build` (this recreates `az-now-playing` and the restarter). Confirm the logs show `Connecting to spiral.radio/one`, that a track posts to ONE's channel, and that the image has no `.env` (`docker run --rm az-now-playing:latest ls -a`).
3. **Board for ONE.** Joe creates #all-channels and its webhook. Add `STATUS_BOARD_WEBHOOK` to `.env`, set `STATUS_BOARD=true` in `stations/one.env`, and run `docker compose up -d`. ONE's board message appears.
4. **Each secondary station, when it exists in AzuraCast:** confirm its shortcode, create `stations/<name>.env` from the example, and run `COMPOSE_PROFILES=<name> docker compose up -d`.
