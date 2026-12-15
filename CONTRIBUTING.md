# Contributing to ImmichSlim

Thank you for helping improve **ImmichSlim**!

## Development Setup

```bash
./scripts/setup.sh
```

Run backend tests & linter:

```bash
.venv/bin/ruff check backend tests
.venv/bin/pytest -v
```

Run frontend dev server (proxies `/api` and `/ws` to `:8765`):

```bash
cd frontend && npm run dev
```

## Security & Secret Hygiene Rules

- Never commit `./data/`, `./.temp/`, `config.yaml`, `*.db`, personal IP addresses, API keys, SMB passwords, or SSH keys.
- All new features must preserve safe defaults (`dry_run: true` for initial config, `force: false` for Immich Trash, `_ImmichSlim_Trash` for external originals, and `./.temp` isolated scratch lifecycle).
- Update `REBUILD_PROMPT.md` and `CHANGELOG.md` when adding or changing major components.
