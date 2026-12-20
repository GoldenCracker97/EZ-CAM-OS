# Stream password and encryption — implementation plan

**Goal:** optional `stream_password` and `stream_encryption`, with a Security card on the status page.

**Spec:** `docs/superpowers/specs/2026-12-20-stream-security-design.md`

**Global constraints:** defaults behave exactly as today (`rtsp://<host>.local:8554/camera`, no password). Viewer user name `ezcam`. Password: 8–64 of `A-Za-z0-9._-`. Encrypted port 8322. A protected stream never falls back to an open one. The real password never appears on the status page or in logs. Test first.

## Review focus

1. Invalid `stream_password` (spaces, too short): ignored with a warning, never passed to MediaMTX.
2. Encryption on: the runner publishes to `rtsps://127.0.0.1:8322/camera`, not the closed plain port.
3. Certificate already present: not regenerated (viewers keep the same one).
4. Password with YAML-special characters allowed by the rule (`.`, `-`, `_`): rendered safely quoted.
5. Old `ezcam.conf` without the new lines: unchanged behaviour.

## Tasks

1. **Config** (`config.py`, example, tests): `stream_password: str = ""`, `stream_encryption: bool = False`, validation and rendering.
2. **MediaMTX config generator** (`src/ezcam/mediamtx.py`, `paths.py`, tests): `render_config(cfg, key, cert) -> str`, `ensure_certificate(tls_dir, hostname, run) -> (key, cert)`, `publish_url(cfg)`, `stream_address(cfg, hostname)`, `main()`.
3. **Wiring** (`runner.py`, `apply.py`, `status.py`, tests): runner publishes to `publish_url(cfg)`; `stream` action restarts MediaMTX and the stream; status gains the address, `preview_embedded` and `security_notes`.
4. **Web** (`web/__init__.py`, `status.html`, `app.js`, tests): preview link when protected, Security card.
5. **OS and tests** (`mediamtx.service`, remove `etc/mediamtx.yml`, `openssl` package, `tests/test_os_files.py`, `tests/vm`): pre-start generator; smoke test boots with password and encryption and checks 401 over TLS and that port 8554 is closed.
6. **Docs**: README security section and settings table; hardware checklist.
