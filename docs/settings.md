[← EZ-CAM-OS](../README.md) · [Hardware](hardware.md) · [Install and update](install.md) · [Everyday use](guide.md) · [Security](security.md) · [Troubleshooting](troubleshooting.md) · [Camera tips](camera-tips.md) · [Settings reference](settings.md) · [For developers](developers.md)

# Settings reference

| Setting | Default | What it does |
|---|---|---|
| `wifi_ssid` | (none) | Your WiFi name. Required for WiFi. |
| `wifi_password` | (none) | Your WiFi password. Leave empty for an open network. |
| `wifi_country` | `US` | Two-letter country code for WiFi channels. |
| `wifi_security` | `auto` | `auto` (WPA2, and mixed WPA2/WPA3 networks) or `wpa3` (WPA3-only networks; the WiFi password can then be any length). |
| `wifi_band` | `auto` | `auto`, `2.4` or `5` (GHz). Force 5 GHz for speed, or 2.4 GHz to reach further. |
| `hostname` | `ezcam` | The box's name: `https://<hostname>.local`. |
| `video_bitrate_mbps` | `12` | Stream quality, 1–50. Lower it if the picture stutters over weak WiFi. |
| `video_codec` | `h264` | `h264`, or `hevc` (H.265): a better picture at the same bitrate. Streamlabs or OBS must be able to play HEVC, and the status page preview may not show it. If the graphics chip can't encode HEVC, the box uses H.264 and says so. |
| `camera` | `auto` | `auto`, or a camera name as shown on the status page. |
| `mic` | `auto` | `auto`, `none` (silent), or a microphone name as shown on the status page. |
| `framerate` | `auto` | `auto`, or a number up to 60. |
| `audio_delay_ms` | `0` | Holds the sound back by this many milliseconds (0–2000) when it comes before the picture in Streamlabs or OBS. Start around 100 and adjust. |
| `setup_hotspot_password` | (the box's own) | Password of the `EZCam-Setup` hotspot (8+ characters). Empty: the box makes its own once it has settings, writes it on the stick and shows it under **Settings → Passwords**. |
| `web_password` | (none) | Password for the status page. Any user name works. |
| `remove_web_password` | — | `yes` turns the page password off (for a forgotten one). An instruction to the box, not a kept setting. |
| `stream_password` | (none) | Password for watching the stream (user name `ezcam`): 8 to 64 characters, letters, numbers and `! $ ( ) * + . ; < = > [ ] ^ _ - , @ # &` (the stream server's own limit). |
| `protocol` | `both` | What Streamlabs or OBS can use: `both`, `rtsp` or `srt`. The other one's port is then closed. If `srt` is chosen but SRT can't be encrypted (see `stream_password`), RTSP stays on. |
| `mic_gain_db` / `mic_muted` | `0` / `false` | Microphone gain (-20 to 20 dB) and mute; both change live. |
| `recording` | `true` | Keep the stream on the box's drive as a backup. |
| `recording_mode` | `streaming` | `streaming`: while Streamlabs or OBS is connected, and 5 minutes longer; `always`. |
| `recording_keep_hours` | `8` | Hours of recordings kept (1–168). |
| `recording_file_minutes` | `240` | Length of each recording file (1–240 minutes). A new file also starts whenever the stream restarts or this is changed. |
| `recording_max_gb` | `0` | Space limit for recordings in GB (0: none beyond keeping a tenth of the drive free). |
| `pip_camera` / `pip_corner` / `pip_size_pct` | (none) / `bottom-right` / `25` | A second camera in a corner: its name, which corner, its width in percent (10–50). |
| `logo_enabled` / `logo_corner` / `logo_size_pct` | `false` / `top-right` / `12` | Show the logo uploaded on the page, where, how wide (3–40 percent). |
| `brb_enabled` | `false` | A Be right back button on the Live tab. |
| `twitch_mode` | `off` | Straight to Twitch: `off`, `manual`, `backup` or `always`. |
| `twitch_stream_key` | (none) | Your Twitch stream key; never shown on the page. |
| `twitch_bitrate_mbps` / `twitch_backup_minutes` | `6` / `10` | Bitrate sent to Twitch (1–10); how long a backup lasts at most (1–120 minutes). |
| `twitch_server` | `rtmps://live.twitch.tv/app` | Twitch's ingest address (leave as is unless Twitch tells you otherwise). |
| `srt_latency_ms` | `300` | How long SRT may resend lost packets, 120–2000 ms. Raise it if the timeline says an SRT viewer lost packets; it adds that much delay. |
| `stream_encryption` | `false` | `true` encrypts the stream; the address becomes `rtsps://…:8322/camera`. |
| `theme` | `default` | Look of the status page: `default` (light or dark, like your device), `christmas`, `purple-green` or `orange-black`. Also under **Settings → This box → Page theme**, where picking one previews it before you save. |
| `live_detection` | `off` | How the box learns you're live: `off`, `twitch` (checked about once a minute) or `streamlabs` (instant). |
| `twitch_channel`, `twitch_client_id`, `twitch_client_secret` | empty | For `twitch`: your channel and a free app's keys from dev.twitch.tv. The secret is never shown on the page. |
| `streamlabs_token`, `streamlabs_address` | empty | For `streamlabs`: the Remote Control token, and its computer (empty = the computer watching the stream). |
| `live_record_only`, `live_badge`, `live_confirm`, `live_backup_guard` | `true` | While you're live: record only then, show the LIVE badge, ask before disruptive changes, Twitch backup only if you were live. |
| `live_keep_days` | `7` | Days to keep recordings made while live (1–90). |
| `ssh_enabled` / `ssh_password` | `false` | Remote login for troubleshooting (user `ezcam`). |

The box also reads `ezcam.conf.txt`, uppercase `EZCAM.CONF`, Windows (CRLF) line endings and files saved by Notepad.
