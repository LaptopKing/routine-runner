# Routine Runner

A scheduled multi-pass **Builder Review**, **Cold-Stranger E2E verification**, and **rotating Persona UX/UI/DX attack** orchestrator for your local git repositories.

Each pass runs deterministic checks first (unit tests, optional static scanners, and headless Playwright browser probes), optionally invokes an AI coding agent (`agy`) to fix verified issues, writes a structured Markdown report under `reports/<date>/`, and posts a concise summary embed to Discord.

## Features

- **7 Specialized Passes:**
  1. `audit` (`02:00`) — Security, maintenance, and unit tests (delta-aware: skips unchanged clean repos for up to 7 days)
  2. `perf` (`06:00`) — Performance hotspots and resource usage (delta-aware)
  3. `legal` (`10:00`) — License, privacy, and compliance checks (delta-aware)
  4. `persona-e2e` (`14:00`) — Real-world E2E probes + daily rotating adversarial Persona attack across 21 built-in personas
  5. `git-sync` (`17:30`) — Triage uncommitted & unpushed changes across active repositories
  6. `autonomous` (`daemon`) — Closed-loop backlog execution (`state/backlog.json`) with daily token budgets and battery-aware concurrency
  7. `product` (`12:00`) — Product usefulness & feature builder with roadmap tracking (`state/product_roadmap.json`)
- **Dirty-Worktree Safe:** Snapshots pre-existing dirty/untracked files before every run and never runs `git add -A` or force-pushes.
- **Zero Required Dependencies:** Runs on Python 3.10+ standard library (optional `playwright` for browser probes).
- **Portable & Config-Driven:** Auto-discovers active git repos in your workspace or reads `routine.config.json`.

## 1-Minute Quickstart

```bash
git clone https://github.com/<your-username>/routine-runner.git
cd routine-runner

# Generate a starter routine.config.json from your workspace repositories
python3 runner.py init --projects-root /path/to/your/projects

# List discovered & configured projects
python3 runner.py projects

# Run a deterministic dry-run pass (no AI calls, no Discord posts)
python3 runner.py run --pass audit --no-agy --dry-run --no-discord
```

## Configuration

### `routine.config.json`

Copy `routine.config.example.json` to `routine.config.json` (or generate it with `python3 runner.py init`). Both `routine.config.json` and `.env` are gitignored so your local paths and credentials stay private.

- `projects_root`: Directory containing your git repositories (can also be set via `ROUTINE_PROJECTS_ROOT`).
- `exclude`: Repository names to skip during auto-discovery.
- `projects`: Optional per-project overrides (`special_focus`, `surfaces`, `test_cmd`, `services`, `web_probe`, `core_promises`, `critical_journeys`).
- `autonomy`: Daemon settings (`active_days`, `max_daily_tokens`, `poll_seconds`, `cooldown_minutes`, `max_batch_items`, `product_interval_hours`).

### Environment Variables (`.env`)

Copy `.env.example` to `.env` to configure:
- **Discord:** `ROUTINE_DISCORD_WEBHOOK_URL` or `ROUTINE_DISCORD_BOT_TOKEN` + `ROUTINE_DISCORD_CHANNEL_ID`
- **AI Runner:** `ROUTINE_AGY_BIN`, `ROUTINE_AGY_MODEL`, `ROUTINE_MAX_DAILY_TOKENS`
- **External Scanners (optional):** `ROUTINE_SCANNER_AUDIT`, `ROUTINE_SCANNER_PERF`, `ROUTINE_SCANNER_LEGAL`
- **Post-Run Hook (optional):** `ROUTINE_POST_RUN_HOOK`

## CLI Reference

```bash
python3 runner.py init [--projects-root PATH] [--force]
python3 runner.py projects [--all]
python3 runner.py run --pass {audit|perf|legal|persona-e2e|git-sync|autonomous|product} [--force] [--dry-run] [--no-discord] [--no-agy] [--projects p1,p2]
python3 runner.py daemon [--poll-seconds 300] [--once] [--dry-run] [--no-discord] [--max-daily-tokens 1500000] [--cooldown-minutes 30]
python3 runner.py backlog [--seed] [--prune] [--days 3] [--status open|done|blocked|all]
python3 runner.py roadmap [--project <name>]
python3 runner.py digest [--date YYYY-MM-DD] [--dry-run] [--no-discord]
python3 runner.py persona [--peek|--rotate|--history]
python3 runner.py probe [--projects p1,p2] [--persona-mode default]
python3 runner.py test-discord [--message "..."] [--attach reports/YYYY-MM-DD/pass-audit.md]
```

## Scheduling (`systemd --user`)

Parameterized unit templates are provided in `systemd/`:

```bash
./systemd/install.sh
```

Then enable the timers or daemon you want with `systemctl --user enable --now ...`.

## License

[MIT](LICENSE)
