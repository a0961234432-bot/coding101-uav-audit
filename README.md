# coding101-uav-audit

Offline-capable fixed-wing UAV red-team audit and human-in-the-loop (HITL) engineering workbench.

## Attribution & Transparency Disclosure
- Built on top of the MIT-licensed [`vortra-core`](https://github.com/a0961234432-bot/vortra-core) physics engine (`v1.1.1-General`) via unidirectional dependency isolation.
- AI-assisted red-team audit recommendations use Google Gemini (`gemini-3.5-flash-lite`) with automatic `<500ms` offline replay fallback and deterministic physical validation.

## Quickstart

```bash
uv sync --python 3.13 --locked --extra dev
git config core.hooksPath .githooks
uv run --no-sync pytest -q
uv run --no-sync python scripts/check_anonymity.py
uv run --no-sync uav-audit --port 8766
```
