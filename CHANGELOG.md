# Changelog

## 0.1.1 (14 Dec 2026)

- Commands now run without a shell by default, so the command string is never interpreted twice.
  Use `--shell` for pipes, `&&` or redirects. A command that needs a shell without `--shell` gets a clear error
  before any run.
- On Windows, launchers on PATH (like `npm.cmd` or `uv.exe`) are found without a shell.
- The proxy's request handler is now a normal class with small methods (was one 173 line function).
- The proxy's `Server` header shows the real version.
- `.env.example` and a full Features list in the README.
- 46 tests (was 32).

## 0.1.0 (11 Dec 2026)

First release on PyPI: 16 scenarios, resilience score, HTML/Markdown/JSON reports, pytest plugin, CI gate,
passthrough mode.
