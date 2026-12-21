# v0.2.6: tighter security, clips, network discovery, backups — design

Date: 2026-12-21
Status: Draft for approval

## Intent

v0.2.6 focuses on **tightening security practices** (the user's words), plus three conveniences
already agreed: clips from recordings, announcing the box on the network, and settings backup and
restore. The box sits on a home network and is run by non-technical people, so every protection
must work without them understanding it, and none may make the stream less stable.

## Goals

**Security (all eight, user's decision)**
1. The status page is served over **HTTPS**.
2. A **firewall** closes every port the box isn't using.
3. **Signed updates**: the box only installs releases signed with the project's key.
4. A **unique setup-hotspot password** per box instead of the shared `ezcamsetup`.
5. **Wrong-password lockout** on the status page.
6. **Least privilege**: the status page no longer runs as root; other services are sandboxed.
7. **Browser security headers** on every page.
8. A **first-start nudge** to set a page password.

**Conveniences**
9. **Clips**: watch or download any time range of the recordings in the browser, instantly.
10. **Network discovery**: the box advertises its status page and stream on the network (mDNS).
11. **Backup and restore** of the settings, **without passwords** (user's decision).

## Non-goals

- No internet-facing access (remote access stays out; port forwarding stays discouraged).
- No alerts (on hold, user's decision).
- No change of video engine (FFmpeg stays).

## Anti-goals

- A security change that can stop the stream, lock the user out of their own box, or leave the box
  unreachable after an update.
- A backup file that contains any password, key or token.
- An update that installs without a valid signature (once signing is in place).

## Constraints

- Debian 13 image, all services currently run as root; Flask's built-in server on port 80; a
  self-signed certificate already exists for the stream (`mediamtx.ensure_certificate`, made only
  when encryption is on); MediaMTX 1.22 has a playback server (`playback`, `playbackAddress`,
  permission `playback`), off today; avahi-daemon already runs.
- The setup hotspot's captive page must stay plain HTTP (phones probe captive portals over HTTP).
- Old releases (v0.2.5 and earlier) are unsigned; boxes on them update to v0.2.6 without checking
  a signature (they don't know how), which is expected.
- CI builds the release; signing needs a private key there, kept as a GitHub Actions secret.

## Design

### 1. HTTPS for the status page
- The box always has its certificate (made at first start whether or not stream encryption is on,
  kept on the data partition, names `<hostname>.local` and the box's IP addresses as alternative
  names; remade when the box is renamed).
- The page is served on **443 (HTTPS)**; **80** answers only with a redirect to HTTPS, except while
  the setup hotspot runs (its captive page and `/api/setup-wifi` stay on HTTP, as today).
- The browser warns once about the box's own certificate; the README explains this.
- Cookies are `Secure` and `HttpOnly`; the page password works the same.

### 2. Firewall (nftables)
- Inbound default **drop**; allowed: loopback, established/related, ICMP/ICMPv6, DHCPv4/v6 client,
  mDNS (5353/udp), the page (80, 443), and only the stream ports the settings use: RTSP 8554 or
  RTSPS 8322 (+ the UDP RTP/RTCP ports when RTSP over UDP is on), SRT 8890/udp when SRT is on,
  the preview 8889/tcp + 8189/udp, SSH 22 only when SSH is on, and DHCP/DNS (67/udp, 53) only while
  the setup hotspot runs.
- The rules are generated from the settings (`python3 -m ezcam.firewall`) at boot before the stream
  server starts, and again whenever a setting that changes a port is saved, and when the hotspot
  starts or stops. If generating fails, the previous rules stay (never "no firewall", never
  "everything blocked").
- Outbound is unrestricted (updates, Twitch, Streamlabs, NTP).

### 3. Signed updates
- CI signs each release's `SHA256SUMS` with an **Ed25519** key (OpenSSL, no extra package): a
  `SHA256SUMS.sig` is attached next to it. The private key is the Actions secret
  `EZCAM_RELEASE_KEY`; a release build without it fails instead of shipping unsigned.
- The public key is in the repository (`os/system/release-key.pem`) and in the image
  (`/usr/share/ezcam/release-key.pem`). Before installing, the box checks the signature with
  `openssl pkeyutl -verify`, then the checksums as today. A missing or wrong signature: "This
  update isn't signed by EZ-RTSP-OS, so it was not installed." and nothing changes.
- **Going back** applies the same rule, so only signed versions (v0.2.6 and later) are offered;
  older ones need a reinstall from the USB installer (the page says so when the list is empty).
- Test builds (pull requests, the VM test's update server) sign with a throwaway key generated in
  CI, and only those test images trust it.
- Key creation: see "Decisions needing the user" below.

### 4. Unique setup-hotspot password
- `setup_hotspot_password` defaults to empty; at first start the box makes one (10 characters from
  an easy-to-read alphabet, no look-alikes) and saves it.
- It is shown on the installer's last screen ("Setup WiFi password: …, write it down"), the
  installer writing it into the new data partition, on the status page's Passwords card (shown,
  since it only protects setup), and in the log download's status (masked).
- A settings stick can still set it. Upgraded boxes still on `ezcamsetup` get the Passwords card's
  existing warning plus a **Make one for me** button.

### 5. Wrong-password lockout
- After **5 wrong page passwords from one address within 10 minutes**, that address gets "Too many
  wrong passwords. Try again in 5 minutes." (429) for 5 minutes; logged once on the timeline.
  Other addresses are unaffected; a correct password resets the count.

### 6. Least privilege
- The status page runs as a new user **`ezcam-web`** (port 443/80 via `CAP_NET_BIND_SERVICE`),
  reading settings and writing only through a small root helper, **`ezcam-actions`** (a systemd
  service listening on a Unix socket only `ezcam-web` may open). The helper accepts a fixed list of
  requests (save settings text, run setting actions, start/stop the named EZCam services, reboot,
  start an update or going back, write overlays, delete recordings or saved videos by validated
  name, the Workspace queue edits) and checks every argument; anything else is refused and logged.
- Other services get systemd sandboxing where it can't break them: `NoNewPrivileges`,
  `ProtectHome`, `PrivateTmp`, `ProtectKernelTunables`, `ProtectControlGroups`,
  `RestrictSUIDSGID`, and `ProtectSystem=strict` with explicit write paths where a service only
  writes known places. Anything touching devices (stream, preview, Workspace) keeps device access.
- The VM test proves every page action still works.

### 7. Browser security headers
- Every response: `Content-Security-Policy` (self only; images also `data:`; the preview frame from
  `https://<host>:8889`; no inline scripts — the lip-sync page's script moves to a file),
  `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy` (camera, microphone, geolocation off), and `Strict-Transport-Security`
  is **not** sent (a self-signed box must stay reachable if its certificate changes).

### 8. First-start nudge
- While no page password is set, a banner on every page: "Anyone on your network can change
  this box's settings. **Set a page password**", linking to the Passwords card. It can be hidden
  for a day ("Not now"); it never blocks anything.

### 9. Clips from recordings
- MediaMTX's playback server is turned on, listening on `127.0.0.1:9996` only; the box's own
  address may use `playback`.
- Recordings tab: each stream (run of pieces) gets **Clip**: start and end within it, then **Watch**
  (plays in the page) or **Download** (an MP4 named after the times). The page fetches it through
  the status page (same password, HTTPS), which forwards to the playback server
  (`/get?path=camera&start=…&duration=…&format=mp4`). No re-encoding; the stream is untouched.

### 10. Network discovery
- avahi advertises `_https._tcp` "EZCam status page (<hostname>)" on 443, `_rtsp._tcp` on 8554 or
  8322 (with `encryption=yes` in its text when encrypted) and `_srt._udp` on 8890 when SRT is on,
  rewritten on settings changes. Nothing secret is in the records.

### 11. Backup and restore (no passwords)
- **System → Box → Download backup**: `ezcam-backup-<hostname>-<date>.zip` with the settings file
  (every password, key and token removed: WiFi, page, stream, SSH, hotspot passwords, Twitch stream
  key, Twitch client secret, Streamlabs token), the per-camera picture settings, the logo and Be
  Right Back pictures, and a small `backup.json` (version, date).
- **Restore**: upload it; the page lists what will change; on confirm the box applies it, keeping
  its own passwords and keys (a fresh box asks for a WiFi password and the rest as usual). One
  stream restart if needed; the ⚠ confirmation applies while live.
- A test checks that no secret field from the settings ever appears in a backup.

## Decisions needing the user

- **The signing key.** Proposal: this session creates the key pair, stores the private key directly
  as the repository secret `EZCAM_RELEASE_KEY` through GitHub's API (never shown in chat, never
  written to the repository), and commits only the public key. Nobody holds a copy outside GitHub;
  if the secret were ever lost, a new key would mean one reinstall from the USB installer for
  self-updates to resume. Alternative: the user makes the key on their own computer and adds it.

## Calls made by the designer (the user can change these)

- HTTPS always, redirect from HTTP, except the setup hotspot's captive page.
- Going back only to signed versions (none until v0.2.7 exists).
- Lockout: 5 tries / 10 minutes / 5-minute block per address.
- The hotspot password is shown on the status page (it only protects setup).
- No HSTS (keeps the box reachable if its certificate is remade).
- Firewall leaves outbound open.

## Left to the builder

- Exact nftables syntax and where the ruleset loads in boot order (before network-online).
- Which systemd sandboxing options each service tolerates (verified in the VM test).
- How Flask serves HTTPS and the HTTP redirect (two listeners in one process, or a small redirector).
