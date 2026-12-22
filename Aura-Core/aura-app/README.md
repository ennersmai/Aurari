# Aura application

The API starts in `src/aura/main.py`. The chat routes share a turn pipeline in `src/aura/orchestrator/coordinator.py`. The UI is under `frontend/src/pages`. The database schema lives in `scripts` and is applied at startup.

## Local development on Windows

Use Python 3.12 or newer, Git, Node.js 24 with npm, PowerShell and the SurrealDB CLI. Run these commands from this directory. Copy `env.example` to `.env` only for a new installation and configure the providers you intend to use.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"
npm.cmd --prefix frontend ci
./launch-aura.ps1
```

The launcher script starts SurrealDB on loopback port 8000, the FastAPI service on 8080 and a Next.js development server. Keep these services private. Optional voice, Discord and OpenCode features need their own configuration. Do not copy a live database into a new checkout.

## Verification

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m pip check
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend audit --omit=dev
```

The Python suite uses both doubles and embedded SurrealDB. See [the browser portrait guide](docs/browser-portrait.md) for the optional GPU stage.
