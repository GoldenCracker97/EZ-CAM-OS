# Stream password and encryption — design

Date: 2026-12-20
Status: Approved in conversation ("Passwords and encryption")

## Intent

Today anyone on the home network can watch the stream, and the video crosses
the network unencrypted. Add an optional stream password and optional stream
encryption, and make the status page say which protections are still off.

## What the user sees

Two new lines in `ezcam.conf`:

```
stream_password = MyStreamPass1
stream_encryption = true
```

| Settings | Stream address to enter in Streamlabs / OBS |
|---|---|
| neither (default) | `rtsp://ezcam.local:8554/camera` |
| password | `rtsp://ezcam:PASSWORD@ezcam.local:8554/camera` |
| encryption | `rtsps://ezcam.local:8322/camera` |
| both | `rtsps://ezcam:PASSWORD@ezcam.local:8322/camera` |

The status page shows the right address (with the word PASSWORD, never the
real one) and a Security card listing what is still open.

## Rules

- `stream_password`: empty by default. 8 to 64 characters from letters, digits
  and `. _ -` (MediaMTX rejects others, and these need no escaping in an
  address). The viewer user name is always `ezcam`. An invalid value is
  ignored with a warning that says the stream has no password.
- `stream_encryption`: `false` by default. When `true`, MediaMTX runs RTSP in
  strict TLS mode: only `rtsps` on port 8322, the plain port 8554 is closed,
  and the box publishes to itself over TLS. Default stays off until playback
  in Streamlabs is confirmed on real hardware.
- The box may always publish and use the API from localhost without a password.
- The certificate is self-signed, made once per box with `openssl` and kept on
  the data partition (`/data/tls`), so it survives restarts and updates.
- Preview: embedded only when the stream has neither protection. Otherwise the
  status page shows an "Open preview" link; the browser then asks for the
  password and, with encryption, warns once about the self-signed certificate.
- Security card notes for: no stream password, stream not encrypted, no status
  page password, default hotspot password.
- Changing either setting restarts the stream server and the stream.
- If the stream server's config can't be produced (for example the certificate
  can't be made), the stream server does not start. A protected stream never
  falls back to an open one.

## Non-goals

- Encrypting the status page itself (HTTPS). Its password still travels in
  the clear on the home network.
- Per-viewer accounts, or reaching the box from outside the home network.
- Encrypting `ezcam.conf` on the stick or the box.

## Approaches

1. **Generate the MediaMTX config when the stream server starts (chosen).**
   One small program reads the saved settings and writes the config; it runs
   as the service's pre-start step, so a restart always picks up the settings.
2. **Fixed config plus MediaMTX's HTTP auth hook.** No config generation, but
   it can't switch encryption and adds a moving part to every connection.
3. **A firewall or VPN on the box.** Stronger, but far more setup than a
   plug-and-play box should need.

## How it gets made (my calls)

- `python3 -m ezcam.mediamtx` writes `/run/ezcam/mediamtx.yml` (mode 0600) and
  makes the certificate when needed. It is `ExecStartPre` of `mediamtx.service`.
  The static `/etc/mediamtx.yml` goes away.
- Verified with MediaMTX v1.22.1 and FFmpeg: strict mode closes 8554; FFmpeg
  publishes to `rtsps://127.0.0.1:8322` with the self-signed certificate;
  reads without or with wrong credentials get 401; readers show up as
  `rtspsSession` in the API.
