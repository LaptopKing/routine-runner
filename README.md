# Routine Runner

OS-scheduled multi-pass Builder Review, Cold-Stranger E2E verification, ScriptAnything Token/Time/Precision benchmarking, and daily rotating Persona UX/UI/DX attack orchestrator for priority projects. Each pass writes a structured Markdown report under `reports/<date>/` and attaches it to the Discord `#work-log` embed.

## Managed Projects
- `cephalo` (`/home/strider/projects/cephalo`) — Special focus (`cli-dx`, `mcp-dx`, `daemon-api`, `web-ui`, `ux`)
- `getmynews` (`/home/strider/projects/getmynews`) — Special focus (`web-ui`, `ux`, `responsive`, `api-dx`, `a11y`)
- `quadrel` (`/home/strider/projects/quadrel`) — (`cli-dx`, `web-ui`, `ux`, `discord-ux`, `pipeline-dx`)
- `code-audit` (`/home/strider/projects/code-audit`) — (`cli-dx`, `tui-ux`, `installer-dx`)
- `code-performance` (`/home/strider/projects/code-performance`) — (`cli-dx`, `tui-ux`, `workflow-dx`)
- `code-legal` (`/home/strider/projects/code-legal`) — (`cli-dx`, `scanner-accuracy`, `compliance-ux`)
- `script-anything` (`/home/strider/projects/script-anything`) — Special focus (`cli-dx`, `skill-ux`, `cross-platform-dx`, `benchmark-e2e`)

## Daily Schedule (`systemd --user`)
1. `02:00` — `routine-pass@audit.timer` (`code-audit` + unit tests, delta-aware)
2. `06:00` — `routine-pass@perf.timer` (`code-performance` + measured timing verification, delta-aware)
3. `10:00` — `routine-pass@legal.timer` (`code-legal` + compliance audit, delta-aware)
4. `14:00` — `routine-pass@persona-e2e.timer` (Real-world E2E + daily rotating adversarial Persona UI/UX/DX attack)
5. `16:00` — `routine-pass@script-anything.timer` (ScriptAnything Measure -> Improve -> Re-measure loop with Token, Time & Precision tracking)
6. `17:30` — `routine-pass@git-sync.timer` (Git Sync & Publish: AI triage of uncommitted & unpushed changes across 8 repos)
7. `18:00` — `routine-daily-digest.timer` (0-token consolidated end-of-day Discord `#work-log` summary)

## CLI Commands
```bash
python3 runner.py run --pass {audit|perf|legal|persona-e2e|script-anything|git-sync} [--force] [--dry-run] [--no-discord] [--no-agy] [--no-ab] [--projects p1,p2]
python3 runner.py digest [--date YYYY-MM-DD] [--dry-run] [--no-discord]
python3 runner.py persona [--peek|--rotate|--history]
python3 runner.py probe [--projects p1,p2] [--persona-mode default]
python3 runner.py test-discord [--message "..."] [--attach reports/YYYY-MM-DD/pass-audit.md]
```
