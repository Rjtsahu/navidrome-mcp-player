# Contributing to Navidrome MCP Player

Thank you for your interest in contributing!

## Development Setup

```bash
git clone https://github.com/Rjtsahu/navidrome-mcp-player.git
cd navidrome-mcp-player
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Running Tests

Run the full test suite before opening a pull request:

```bash
pytest -v
```

Tests use mocked `httpx` transports, stubbed `mpv` IPC commands, and FastAPI's `TestClient` so they run quickly without requiring a live Navidrome server or `mpv` binary.

## Guidelines

- Keep changes focused and include unit tests for new behavior or bug fixes.
- Preserve existing security invariants (never expose stream URLs or credentials in API/MCP responses, validate IDs, and keep auth fail-closed).
- Update `README.md` if you add or change configuration options, MCP tools, or REST endpoints.
