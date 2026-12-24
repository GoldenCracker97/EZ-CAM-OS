#!/usr/bin/env bash
# End-to-end test in a virtual machine:
#   1. boot the installer ISO next to a blank disk and let it install (it powers off when done)
#   2. boot the installed disk with a USB stick holding ezcam.conf
#   3. check the status page shows the settings from the stick and no service failed
#      then stream from the kernel's virtual test camera for $SOAK_S seconds (default 900) to a
#      reader on this machine: the stream must never restart and frames must keep coming
#   4. run the installer again (an update) and boot without the stick: saved settings must survive
#   5. self-update to a good newer version from a pretend release server: the box must run it and accept it
#   6. self-update to a version whose status page is off: the box must fall back to the previous one
# Steps 5 and 6 need the test-updates folder that scripts/build.sh makes.
# Needs: qemu-system-x86_64, OVMF, mtools, dosfstools, curl, jq, openssl, python3, ffmpeg. Uses KVM when available.
set -euo pipefail
iso=$(realpath "${1:?usage: smoke.sh <installer.iso> [test-updates dir]}")
updates=${2:+$(realpath "$2")}
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
cleanup() {
  pkill -f "ezcam-smoke-$$" 2>/dev/null || true
  [[ -n "${server_pid:-}" ]] && kill "$server_pid" 2>/dev/null || true
  # Set SMOKE_LOGS=<dir> to keep the VM's serial logs.
  if [[ -n "${SMOKE_LOGS:-}" ]]; then mkdir -p "$SMOKE_LOGS" && cp "$work"/*.log "$SMOKE_LOGS"/ 2>/dev/null || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

ovmf_code=${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}
ovmf_vars=${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}
if [[ -w /dev/kvm ]]; then accel=(-accel kvm -cpu host); slow=1; else accel=(-accel tcg); slow=4; fi
cp "$ovmf_vars" "$work/vars.fd"
qemu-img create -q -f qcow2 "$work/disk.qcow2" 16G

# A fixed hardware ID, as a real PC has: the box's machine ID comes from it.
base=(qemu-system-x86_64 -name "ezcam-smoke-$$" -machine q35 -m 2048 -smp 2 "${accel[@]}"
  -uuid 5b1c6e7a-2f43-4d0e-9a51-3c8e2d7f6a10
  -drive if=pflash,format=raw,readonly=on,file="$ovmf_code"
  -drive if=pflash,format=raw,file="$work/vars.fd"
  -drive file="$work/disk.qcow2",if=virtio,format=qcow2
  -device qemu-xhci -display none)

echo "==> 1/6 Installing from $iso"
if ! timeout $((900 * slow)) "${base[@]}" \
    -drive file="$iso",if=none,id=inst,format=raw,readonly=on -device usb-storage,drive=inst \
    -serial file:"$work/install.log" -no-reboot; then
  echo "Installer did not finish in time"; tail -50 "$work/install.log" || true; exit 1
fi
echo "    installer powered off"

echo "==> 2/6 Booting the installed system with a config stick"
mkfs.vfat -C "$work/cfg.img" 32768 >/dev/null
mcopy -i "$work/cfg.img" "$here/ezcam-test.conf" ::EZCAM.CONF
"${base[@]}" -drive file="$work/cfg.img",if=none,id=stick,format=raw -device usb-storage,drive=stick \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18443-:443,hostfwd=tcp:127.0.0.1:18022-:22,hostfwd=tcp:127.0.0.1:18322-:8322,hostfwd=tcp:127.0.0.1:18554-:8554,hostfwd=tcp:127.0.0.1:18889-:8889,hostfwd=udp:127.0.0.1:18890-:8890 \
  -serial file:"$work/boot.log" &

status=""
for _ in $(seq 1 $((60 * slow))); do
  sleep 5
  status=$(curl -sk -m 5 https://127.0.0.1:18443/api/status || true)
  [[ -n "$status" ]] && break
done
if [[ -z "$status" ]]; then
  echo "Status page never answered"; tail -80 "$work/boot.log" || true; exit 1
fi

echo "==> 3/6 Checking"
echo "$status" | jq .
fail=0
[[ "$(jq -r .config_source.source <<<"$status")" == usb ]] || { echo "FAIL: settings not read from the stick"; fail=1; }
[[ "$(jq -r .stream_url <<<"$status")" == *smoketest.local* ]] || { echo "FAIL: hostname not applied"; fail=1; }
# v0.2.6 security: the page is HTTPS (port 80 only redirects), it runs as its own user, and the
# firewall lets in only what the settings use (SSH is on in the test settings, so 22 is open).
redirect=$(curl -s -m 10 -o /dev/null -w '%{http_code} %{redirect_url}' http://127.0.0.1:18080/api/status || true)
[[ "$redirect" == "307 https://127.0.0.1/api/status" ]] || { echo "FAIL: port 80 did not redirect to HTTPS ($redirect)"; fail=1; }
[[ "$(jq -r .page_user <<<"$status")" == ezcam-web ]] || { echo "FAIL: the status page does not run as ezcam-web"; fail=1; }
firewall=$(curl -sk -m 30 "https://127.0.0.1:18443/api/logs?view=timeline" | grep "Firewall: open TCP" | tail -1)
[[ "$firewall" == *"22,"* && "$firewall" == *8322* && "$firewall" != *8554* ]] \
  || { echo "FAIL: firewall rules don't match the settings: ${firewall:-none}"; fail=1; }
curl -sk -m 30 -o "$work/backup.zip" https://127.0.0.1:18443/api/backup
if ! unzip -p "$work/backup.zip" ezcam.conf | grep -q "hostname = smoketest"; then
  echo "FAIL: the backup has no settings"; fail=1
fi
# The box takes its own backup back (SSH and passwords are on, which once made it refuse).
restored=$(curl -sk -m 30 -F "backup=@$work/backup.zip" -F confirm=1 https://127.0.0.1:18443/api/restore)
[[ "$(jq -r .ok <<<"$restored")" == true ]] || { echo "FAIL: the box refused its own backup: $restored"; fail=1; }
# A device that connects and says nothing must not freeze the page for everyone else.
exec 9<>/dev/tcp/127.0.0.1/18443
curl -sk -m 5 -o /dev/null https://127.0.0.1:18443/api/status || { echo "FAIL: a silent connection froze the page"; fail=1; }
exec 9>&-
if unzip -p "$work/backup.zip" | grep -qE "testpass1|smoketest123|Smoke-Test_1\.pw"; then
  echo "FAIL: the backup holds a password"; fail=1
fi
logs=$(curl -sk -m 10 https://127.0.0.1:18443/api/logs || true)
if grep -E "Failed to start|Traceback" <<<"$logs"; then echo "FAIL: errors in the logs"; fail=1; fi
grep -q "MediaMTX" <<<"$logs" || { echo "FAIL: MediaMTX did not start"; fail=1; }
banner=""
for _ in $(seq 1 12); do
  banner=$(timeout 5 bash -c 'exec 3<>/dev/tcp/127.0.0.1/18022 && head -c 7 <&3' 2>/dev/null || true)
  [[ "$banner" == SSH-2.0 ]] && break
  sleep 5
done
[[ "$banner" == SSH-2.0 ]] || { echo "FAIL: SSH did not start although ssh_enabled = true"; fail=1; }
# The test settings turn on the stream password and encryption: the encrypted port must
# answer and refuse a viewer without the password, and the plain port must be closed.
[[ "$(jq -r .stream_url <<<"$status")" == rtsps://ezcam:PASSWORD@smoketest.local:8322/camera ]] || { echo "FAIL: stream address does not show password and encryption"; fail=1; }
reply=""
for _ in $(seq 1 12); do
  reply=$(printf 'DESCRIBE rtsps://127.0.0.1:18322/camera RTSP/1.0\r\nCSeq: 1\r\n\r\n' | timeout 8 openssl s_client -quiet -connect 127.0.0.1:18322 2>/dev/null | head -1 | tr -d '\r' || true)
  [[ "$reply" == "RTSP/1.0 401 Unauthorized" ]] && break
  sleep 5
done
[[ "$reply" == "RTSP/1.0 401 Unauthorized" ]] || { echo "FAIL: encrypted stream port did not refuse a viewer without the password (got: $reply)"; fail=1; }
plain=$(printf 'OPTIONS rtsp://127.0.0.1:18554/camera RTSP/1.0\r\nCSeq: 1\r\n\r\n' | timeout 5 bash -c 'exec 3<>/dev/tcp/127.0.0.1/18554 && cat >&3 && head -c 8 <&3' 2>/dev/null || true)
[[ -z "$plain" ]] || { echo "FAIL: the unencrypted stream port still answers"; fail=1; }
# The preview's own port answers on the box only: browsers get the picture through the page.
preview=$(curl -sk -m 10 -o /dev/null -w '%{http_code}' https://127.0.0.1:18889/preview/ || true)
[[ "$preview" == 000 ]] || { echo "FAIL: the preview port answers from outside (got: $preview)"; fail=1; }
# The boot partition must not be mounted while the box runs (the updater opens it itself).
if curl -sk -m 30 https://127.0.0.1:18443/api/logs/download | grep -E "(boot|efi)\.(auto)?mount"; then
  echo "FAIL: the system mounted the boot partition by itself"; fail=1
fi
if curl -sk -m 30 https://127.0.0.1:18443/api/logs/download | grep -q "serial-getty@ttyS0"; then
  echo "FAIL: a login prompt was started on the serial console"; fail=1
fi
[[ $fail == 0 ]] || exit 1

soak=${SOAK_S:-900}
echo "==> 3b/6 Streaming from the test camera for ${soak}s"
for _ in $(seq 1 $((24 * slow))); do
  status=$(curl -sk -m 5 https://127.0.0.1:18443/api/status || true)
  [[ "$(jq -r .camera_status <<<"$status")" == streaming ]] && break
  sleep 5
done
[[ "$(jq -r .camera_status <<<"$status")" == streaming ]] || { echo "FAIL: the test camera never streamed"; echo "$status" | jq .; curl -sk -m 10 https://127.0.0.1:18443/api/logs | tail -40; exit 1; }
fps=$(jq -r .resolution <<<"$status" | sed -E 's/.*@ ([0-9.]+) fps.*/\1/')
echo "    $(jq -r '.camera_name + ", " + .resolution + ", encoder " + .encoder_label' <<<"$status")"
timeline() { curl -sk -m 30 "https://127.0.0.1:18443/api/logs?view=timeline" || true; }
starts_before=$(timeline | grep -c "Stream starting" || true)
# A real viewer on this machine, over the encrypted port with the stream password.
timeout $((soak + 120)) ffmpeg -nostdin -loglevel error -rtsp_transport tcp \
  -i "rtsps://ezcam:Smoke-Test_1.pw@127.0.0.1:18322/camera" -t "$soak" -map 0:v -f null - \
  -progress "$work/soak.progress" || true
frames=$(grep -E '^frame=' "$work/soak.progress" | tail -1 | cut -d= -f2)
frames=${frames:-0}
# Without KVM the VM encodes only a few frames a second: then only that they keep coming.
share=$([[ $slow == 1 ]] && echo 0.8 || echo 0.05)
need=$(python3 -c "print(int($share * $fps * $soak))")
echo "    the viewer got $frames frames (needs at least $need)"
starts_after=$(timeline | grep -c "Stream starting" || true)
(( frames >= need )) || { echo "FAIL: frames stopped coming during the long run"; timeline | tail -20; exit 1; }
(( starts_after == starts_before )) || { echo "FAIL: the stream restarted during the long run"; timeline | tail -20; exit 1; }
if timeline | grep -E "No video for over|restarted .* times|Stream stopped with a problem"; then
  echo "FAIL: the stream had problems during the long run"; exit 1
fi
# The same stream over SRT, encrypted with the stream password as passphrase.
srt_s=30
timeout $((srt_s + 60)) ffmpeg -nostdin -loglevel error \
  -i "srt://127.0.0.1:18890?streamid=read:camera:ezcam:Smoke-Test_1.pw&passphrase=Smoke-Test_1.pw" \
  -t "$srt_s" -map 0:v -f null - -progress "$work/srt.progress" || true
srt_frames=$(grep -E '^frame=' "$work/srt.progress" 2>/dev/null | tail -1 | cut -d= -f2)
srt_frames=${srt_frames:-0}
srt_need=$(python3 -c "print(int($share * $fps * $srt_s))")
echo "    over SRT the viewer got $srt_frames frames (needs at least $srt_need)"
(( srt_frames >= srt_need )) || { echo "FAIL: the stream could not be watched over SRT"; exit 1; }
# The page's preview with sound: made on demand for its first viewer, picture copied, sound in
# Opus, and the stream itself must not notice.
starts_before=$(timeline | grep -c "Stream starting" || true)
# It has 15 seconds to start; on a busy machine without KVM that can take another try, as the page does.
for _ in $(seq 1 "$slow"); do
  codecs=$(timeout 60 ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name -of csv=p=0 \
    "rtsps://ezcam:Smoke-Test_1.pw@127.0.0.1:18322/preview" | sort | tr '\n' ' ' || true)
  [[ "$codecs" == *h264* && "$codecs" == *opus* ]] && break
done
echo "    preview with sound: $codecs"
[[ "$codecs" == *h264* && "$codecs" == *opus* ]] || { echo "FAIL: the preview with sound did not start"; exit 1; }
# And through the page, as a browser gets it: an offer in, the stream server's answer with the
# picture and the sound out. The box logs in to the protected stream itself.
offer=$(python3 - <<'PY'
import json
head = ["v=0", "o=- 1 1 IN IP4 0.0.0.0", "s=-", "t=0 0", "a=group:BUNDLE 0 1", "a=ice-ufrag:abcd", "a=ice-pwd:" + "a" * 24,
        "a=fingerprint:sha-256 " + ":".join(["AB"] * 32), "a=setup:actpass"]
def part(kind, pt, mid, codec, *more):
    return [f"m={kind} 9 UDP/TLS/RTP/SAVPF {pt}", "c=IN IP4 0.0.0.0", "a=rtcp-mux", f"a=mid:{mid}", "a=recvonly",
            f"a=rtpmap:{pt} {codec}", *more]
video = part("video", 96, 0, "H264/90000", "a=fmtp:96 level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f")
audio = part("audio", 111, 1, "opus/48000/2", "a=fmtp:111 minptime=10;useinbandfec=1")
print(json.dumps({"sdp": "\r\n".join(head + video + audio) + "\r\n"}))
PY
)
for _ in $(seq 1 "$slow"); do                          # as the page does: "Trying again"
  answer=$(curl -sk -m 30 -H 'Content-Type: application/json' --data "$offer" https://127.0.0.1:18443/api/preview || true)
  jq -e .ok <<<"$answer" >/dev/null 2>&1 && break
  sleep 5
done
echo "    preview through the page: $(jq -r '.error // (.sdp | [scan("(?m)^m=[a-z]+ [0-9]+")] | join(", "))' <<<"$answer")"
jq -e '.ok and (.sdp | test("(?m)^m=video 9 ")) and (.sdp | test("(?m)^m=audio 9 "))' <<<"$answer" >/dev/null || { echo "FAIL: the page could not start the preview: $answer"; exit 1; }
(( $(timeline | grep -c "Stream starting" || true) == starts_before )) || { echo "FAIL: the preview restarted the stream"; exit 1; }
# A viewer was connected for 15 minutes, so the backup recording ran.
recs=$(curl -sk -m 10 https://127.0.0.1:18443/api/recordings | jq '[.files[] | select(.size > 0)] | length')
echo "    backup recordings on the box: $recs"
(( recs >= 1 )) || { echo "FAIL: nothing was recorded while a viewer watched"; curl -sk -m 10 https://127.0.0.1:18443/api/recordings; exit 1; }
# The Be Right Back card switches live through the stream's control socket, and the stream carries on.
brb=$(curl -sk -m 10 -X POST -H 'Content-Type: application/json' -d '{"on": true}' https://127.0.0.1:18443/api/brb)
[[ "$(jq -r .live <<<"$brb")" == true ]] || { echo "FAIL: the Be Right Back card did not switch live ($brb)"; exit 1; }
sleep 10
[[ "$(curl -sk -m 5 https://127.0.0.1:18443/api/status | jq -r .camera_status)" == streaming ]] || { echo "FAIL: the stream stopped after showing the card"; exit 1; }
curl -sk -m 10 -X POST -H 'Content-Type: application/json' -d '{"on": false}' https://127.0.0.1:18443/api/brb >/dev/null
api() { curl -sk -m 20 -H 'Content-Type: application/json' "$@"; }
now() { api https://127.0.0.1:18443/api/status | jq -r "$1"; }
# The recording light and the kill switch, with a viewer connected: the light comes on while the box
# records; the switch takes the picture away at once, a settings change doesn't bring it back, and
# pressing it again does.
timeout 180 ffmpeg -nostdin -v error -rtsp_transport tcp -i "rtsps://ezcam:Smoke-Test_1.pw@127.0.0.1:18322/camera" \
  -map 0:v -c copy -f null - 2>/dev/null &
watcher=$!
for _ in $(seq 1 45); do [[ "$(now .recording_now.on)" == true ]] && break; sleep 2; done
[[ "$(now .recording_now.on)" == true ]] || { echo "FAIL: the recording light stayed off with a viewer connected: $(now .recording_now)"; exit 1; }
off=$(api -d '{"off": true}' https://127.0.0.1:18443/api/stream)
[[ "$(jq -r .ok <<<"$off")" == true ]] || { echo "FAIL: the kill switch did not stop the stream: $off"; exit 1; }
sleep 3
if kill -0 "$watcher" 2>/dev/null; then echo "FAIL: a viewer still had the stream 3 s after the kill switch"; kill "$watcher"; exit 1; fi
[[ "$(now '"\(.camera_status) \(.recording_now.on)"')" == "off false" ]] || { echo "FAIL: the page does not show the stream as stopped: $(now .camera_status)"; exit 1; }
api -d '{"video_bitrate_mbps": 11}' https://127.0.0.1:18443/api/settings >/dev/null
sleep 35                                              # longer than the watchdog waits before it repairs a stream
[[ "$(now .camera_status)" == off ]] || { echo "FAIL: the stream came back by itself after the kill switch"; exit 1; }
api -d '{"off": false}' https://127.0.0.1:18443/api/stream >/dev/null
for _ in $(seq 1 30); do [[ "$(now .camera_status)" == streaming ]] && break; sleep 2; done
[[ "$(now .camera_status)" == streaming ]] || { echo "FAIL: the stream did not start again after the kill switch"; exit 1; }
echo "    recording light and kill switch: on, off at once, stays off, on again"
api -d '{"video_bitrate_mbps": 12}' https://127.0.0.1:18443/api/settings >/dev/null
sleep 5
for _ in $(seq 1 30); do [[ "$(now .camera_status)" == streaming ]] && break; sleep 2; done
# The ⚠ icons: next to a setting that restarts the stream, not next to one that doesn't.
page=$(curl -sk -m 20 https://127.0.0.1:18443/)
python3 - "$page" <<'PY' || { echo "FAIL: the warning icons don't match the settings"; exit 1; }
import re, sys
page = sys.argv[1]
def label(name):
    m = re.search(r'<label[^>]*>(?:(?!</label>).)*name="%s"(?:(?!</label>).)*</label>' % name, page, re.S)
    return m.group(0) if m else ""
assert 'class="warn"' in label("video_bitrate_mbps"), "no icon next to the bitrate"
assert label("theme") and 'class="warn"' not in label("theme"), "an icon next to the theme"
PY
# Live detection through Twitch with made-up keys: whether or not this VM reaches Twitch, the card
# reports the problem and recording still follows Streamlabs or OBS as before.
api -X POST -d '{"live_detection": "twitch", "twitch_channel": "smoketest", "twitch_client_id": "abc123", "twitch_client_secret": "def456"}' \
  https://127.0.0.1:18443/api/settings | jq -e .ok >/dev/null || { echo "FAIL: live detection could not be saved"; exit 1; }
problem=""
for _ in $(seq 1 24); do
  problem=$(api https://127.0.0.1:18443/api/status | jq -r '.live.problem // empty')
  [[ -n "$problem" ]] && break
  sleep 5
done
echo "    live detection with made-up keys: $problem"
[[ "$problem" == "Can't reach Twitch" || "$problem" == "Twitch didn't accept the client ID or secret" ]] \
  || { echo "FAIL: the live detection problem was not reported"; exit 1; }
timeline | grep -q "Live detection problem: " || { echo "FAIL: the problem is not on the timeline"; exit 1; }
api -X POST -d '{"live_detection": "off"}' https://127.0.0.1:18443/api/settings >/dev/null
# The Workspace: a join-only job runs at once without stopping the stream; a shrink job stops the
# stream and always brings it back (this VM has no graphics chip, so the shrink itself fails here).
api() { curl -sk -m 20 -H 'Content-Type: application/json' "$@"; }
stream_id=""
for _ in $(seq 1 30); do
  stream_id=$(api https://127.0.0.1:18443/api/workspace | jq -r '.streams[0].id // empty')
  [[ -n "$stream_id" ]] && break
  sleep 5
done
[[ -n "$stream_id" ]] || { echo "FAIL: no finished recording for the Workspace"; api https://127.0.0.1:18443/api/recordings; exit 1; }
pieces=$(api https://127.0.0.1:18443/api/workspace | jq '.streams[0].pieces | length')
# A clip of the first 5 seconds, cut by the stream server and forwarded by the page.
curl -sk -m 60 -o "$work/clip.mp4" "https://127.0.0.1:18443/api/clip?stream=$stream_id&start=0&end=5&download=1"
clip=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$work/clip.mp4" 2>/dev/null || echo 0)
awk -v d="$clip" 'BEGIN { exit !(d >= 4 && d <= 7) }' || { echo "FAIL: the clip is not about 5 s long ($clip)"; exit 1; }
echo "    workspace: stream $stream_id with $pieces pieces"
job_state() { api https://127.0.0.1:18443/api/workspace | jq -r --arg id "$1" '.queue[] | select(.id == $id) | .state'; }
wait_job() {
  for _ in $(seq 1 60); do
    s=$(job_state "$1"); [[ "$s" == done || "$s" == failed || "$s" == cancelled ]] && { echo "$s"; return; }
    sleep 5
  done
  echo "timeout"
}
join_id=$(api -X POST -d "{\"stream_id\": \"$stream_id\", \"start_s\": 5, \"end_s\": 75, \"settings\": {\"preset\": \"join\"}}" \
  https://127.0.0.1:18443/api/workspace/jobs | jq -r '.job.id // empty')
[[ -n "$join_id" ]] || { echo "FAIL: could not queue a join-only job"; exit 1; }
[[ "$(wait_job "$join_id")" == done ]] || { echo "FAIL: the join-only job did not finish"; api https://127.0.0.1:18443/api/workspace | jq .queue; exit 1; }
joined=$(api https://127.0.0.1:18443/api/workspace | jq -r --arg id "$join_id" '.queue[] | select(.id == $id) | .output')
dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "https://127.0.0.1:18443/saved/$joined" || echo 0)
echo "    joined file $joined: $dur s"
# Without KVM the box encodes slower than real time, so its recordings hold fewer seconds than the clock says.
python3 -c "import sys; d = float('$dur' or 0); sys.exit(0 if abs(d - 70) < 3 or ($slow > 1 and 15 < d < 70) else 1)" || { echo "FAIL: the joined file is not 70 s long"; exit 1; }
if timeline | grep -q "Stream stopped for the workspace"; then echo "FAIL: joining stopped the stream"; exit 1; fi
shrink_id=$(api -X POST -d "{\"stream_id\": \"$stream_id\", \"start_s\": 0, \"end_s\": 20, \"settings\": {\"preset\": \"smaller\", \"resolution\": \"1080p60\", \"codec\": \"hevc\", \"mbps\": 6}}" \
  https://127.0.0.1:18443/api/workspace/jobs | jq -r '.job.id // empty')
[[ -n "$shrink_id" ]] || { echo "FAIL: could not queue a shrink job"; exit 1; }
[[ "$(api -X POST -d '{"confirm": true}' https://127.0.0.1:18443/api/workspace/start | jq -r .ok)" == true ]] || { echo "FAIL: the queue did not start"; exit 1; }
shrink_state=$(wait_job "$shrink_id")
echo "    shrink job: $shrink_state"
[[ "$shrink_state" == done || "$shrink_state" == failed ]] || { echo "FAIL: the shrink job did not end"; exit 1; }
if [[ "$shrink_state" == done ]]; then
  out=$(api https://127.0.0.1:18443/api/workspace | jq -r --arg id "$shrink_id" '.queue[] | select(.id == $id) | .output')
  [[ "$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "https://127.0.0.1:18443/saved/$out")" == hevc ]] \
    || { echo "FAIL: the shrunk file is not HEVC"; exit 1; }
fi
timeline | grep -A100 "Stream stopped for the workspace" | grep -q "Stream back after the workspace" \
  || { echo "FAIL: the stream was not brought back after the workspace"; timeline | tail -15; exit 1; }
back=""
for _ in $(seq 1 12); do
  [[ "$(api https://127.0.0.1:18443/api/status | jq -r .camera_status)" == streaming ]] && { back=1; break; }
  sleep 5
done
[[ -n "$back" ]] || { echo "FAIL: the stream did not stream again after the workspace"; exit 1; }
if timeline | grep -A100 "Stream stopped for the workspace" | grep -q "No video for over"; then
  echo "FAIL: the watchdog restarted the stream during the workspace job"; exit 1
fi
# So do settings for the camera in use, and they are kept.
[[ "$(api -X POST -d '{"value": "30"}' https://127.0.0.1:18443/api/camera/framerate | jq -r .ok)" == true ]] \
  || { echo "FAIL: this camera's frame rate could not be saved"; exit 1; }
# Deleting a recording goes through the root helper (the stream server owns the folder).
oldest=$(api https://127.0.0.1:18443/api/recordings | jq -r '[.files[] | select(.current | not)] | last | .name // empty')
if [[ -n "$oldest" ]]; then
  deleted=$(api -X POST -d "{\"names\": [\"$oldest\"], \"confirm\": true}" https://127.0.0.1:18443/api/recordings/delete | jq -r .deleted)
  [[ "$deleted" == 1 ]] || { echo "FAIL: a recording could not be deleted from the page"; exit 1; }
fi

echo "==> 4/6 Updating over the existing install, then booting without the stick"
pkill -f "ezcam-smoke-$$" || true
sleep 3
# The box kept the stick's settings, so it blanked the stick: no passwords left on it.
stick_text=$(mtype -i "$work/cfg.img" ::EZCAM.CONF | tr -d '\r')
if grep -qE "^(wifi_password|stream_password|ssh_password) *= *[^ ]" <<<"$stick_text"; then
  echo "FAIL: the settings stick still holds passwords"; exit 1
fi
grep -q "Fill in your WiFi below" <<<"$stick_text" || { echo "FAIL: the settings stick was not blanked"; echo "$stick_text" | head -5; exit 1; }
grep -qE "^# This box's setup WiFi password \(EZCam-Setup\): [A-Za-z0-9]{10}$" <<<"$stick_text" \
  || { echo "FAIL: the blanked stick doesn't tell the box's setup WiFi password"; echo "$stick_text" | head -3; exit 1; }
if ! timeout $((900 * slow)) "${base[@]}" \
    -drive file="$iso",if=none,id=inst,format=raw,readonly=on -device usb-storage,drive=inst \
    -serial file:"$work/update.log" -no-reboot; then
  echo "Update did not finish in time"; exit 1
fi
if [[ -n "$updates" ]]; then
  # A pretend release server for steps 5 and 6. The guest reaches this machine as 10.0.2.2.
  serve="$work/serve"
  for kind in good bad; do
    mkdir -p "$serve/$kind/releases"
    ver=$(cat "$updates/$kind/VERSION")
    for f in "ezcam-root-$ver.raw.zst" "ezcam-uki-$ver.efi" SHA256SUMS; do ln -s "$updates/$kind/$f" "$serve/$kind/$f"; done
    jq -n --arg v "$ver" --arg base "http://10.0.2.2:18999/$kind" '{tag_name: $v, assets: [
      "ezcam-root-\($v).raw.zst", "ezcam-uki-\($v).efi", "SHA256SUMS"
      | {name: ., browser_download_url: "\($base)/\(.)"}]}' > "$serve/$kind/releases/latest"
  done
  ln -s good "$serve/current"
  python3 -m http.server 18999 --bind 127.0.0.1 --directory "$serve" >"$work/server.log" 2>&1 &
  server_pid=$!
fi
"${base[@]}" -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18443-:443 -serial file:"$work/boot2.log" &
status=""
for _ in $(seq 1 $((60 * slow))); do
  sleep 5
  status=$(curl -sk -m 5 https://127.0.0.1:18443/api/status || true)
  [[ -n "$status" ]] && break
done
[[ "$(jq -r .config_source.source <<<"$status")" == saved ]] || { echo "FAIL: settings not kept after update"; echo "$status"; exit 1; }
[[ "$(jq -r .stream_url <<<"$status")" == rtsps://ezcam:PASSWORD@smoketest.local:8322/camera ]] || { echo "FAIL: settings lost after update"; exit 1; }

# Logs are kept on the data partition: this start must still show the start before it,
# and say that the box was switched off without a shutdown (step 3 ended with the VM being killed).
timeline() { curl -sk -m 30 "https://127.0.0.1:18443/api/logs?view=timeline" || true; }
starts=0
for _ in $(seq 1 $((12 * slow))); do
  starts=$(timeline | grep -c "Box started: version" || true)
  (( starts >= 2 )) && break
  sleep 5
done
(( starts >= 2 )) || { echo "FAIL: logs from before the restart were not kept"; timeline; curl -sk -m 10 https://127.0.0.1:18443/api/logs | tail -40; exit 1; }
timeline | grep -q "last shutdown was not clean" || { echo "FAIL: the unclean shutdown was not reported"; timeline; exit 1; }
curl -sk -m 60 "https://127.0.0.1:18443/api/logs/download?span=all" > "$work/all-logs.txt" || true
# The stream server's log is there, without its one line that repeats hundreds of times per start.
grep -q "INF MediaMTX v" "$work/all-logs.txt" || { echo "FAIL: the stream server's log is missing from the download"; exit 1; }
if grep -q "without absolute time" "$work/all-logs.txt"; then echo "FAIL: the repeated stream server line is still logged"; exit 1; fi
grep -q "^== Connected devices ==" "$work/all-logs.txt" || { echo "FAIL: the log download has no device list"; exit 1; }
[[ $(grep -c "Reached target .*Multi-User" "$work/all-logs.txt") -ge 2 ]] || { echo "FAIL: the log download does not hold the earlier start"; exit 1; }

if [[ -z "$updates" ]]; then
  echo "==> Smoke test passed (self-update steps skipped: no test-updates folder given)"
  exit 0
fi

update_state() { curl -sk -m 5 https://127.0.0.1:18443/api/update || true; }
# wait_update <seconds> <jq test>: poll the box's update state until the test is true.
wait_update() {
  local deadline=$((SECONDS + $1 * slow)) s
  while (( SECONDS < deadline )); do
    s=$(update_state)
    if [[ -n "$s" ]] && jq -e "$2" <<<"$s" >/dev/null 2>&1; then return 0; fi
    sleep 5
  done
  echo "Timed out waiting for: $2"; echo "Last update state: $(update_state)"
  curl -sk -m 10 https://127.0.0.1:18443/api/logs | tail -40 || true
  return 1
}
start_install() {
  curl -sk -m 10 -X POST https://127.0.0.1:18443/api/update/check >/dev/null
  wait_update 120 ".latest == \"$1\" and .can_install == true" || { echo "FAIL: update $1 was not offered"; exit 1; }
  curl -sk -m 10 -X POST -H 'Content-Type: application/json' -d '{"confirm": true}' \
    https://127.0.0.1:18443/api/update/install | jq -e '.ok == true' >/dev/null || { echo "FAIL: install of $1 did not start"; exit 1; }
}
base_version=$(jq -r .version <<<"$status")
good=$(cat "$updates/good/VERSION"); bad=$(cat "$updates/bad/VERSION")

echo "==> 5/6 Self-update to $good (must be running and accepted)"
wait_update 120 ".booted == \"$base_version\" and .accepted == \"$base_version\"" || { echo "FAIL: the installed version was not accepted at startup"; exit 1; }
start_install "$good"
wait_update 900 ".booted == \"$good\" and .accepted == \"$good\"" || { echo "FAIL: the box is not running $good after the update"; exit 1; }
[[ "$(curl -sk -m 5 https://127.0.0.1:18443/api/status | jq -r .stream_url)" == rtsps://ezcam:PASSWORD@smoketest.local:8322/camera ]] || { echo "FAIL: settings lost after the self-update"; exit 1; }
# The update restarted the box on purpose: the timeline keeps what happened before it, and that shutdown was clean.
timeline | grep -q "Update to $good installed; restarting" || { echo "FAIL: logs from before the self-update were not kept"; timeline; exit 1; }
timeline | grep -q "Box shutting down" || { echo "FAIL: the clean shutdown is missing from the timeline"; timeline; exit 1; }
(( $(timeline | grep -c "last shutdown was not clean") == 1 )) || { echo "FAIL: a clean restart was reported as unclean"; timeline; exit 1; }
# That restart came from the update service: it must have let go of the kept logs cleanly.
if curl -sk -m 30 "https://127.0.0.1:18443/api/logs/download?span=all" | grep -E "Failed unmounting var-log-journal.mount|ezcam-update.service: Failed"; then
  echo "FAIL: a shutdown did not let go of the kept logs cleanly"; exit 1
fi

echo "==> 5b/6 Going back to $base_version (still on the box: no download)"
curl -sk -m 10 -X POST https://127.0.0.1:18443/api/update/check >/dev/null
wait_update 120 ".previous == \"$base_version\"" || { echo "FAIL: $base_version was not offered to go back to"; exit 1; }
curl -sk -m 10 -X POST -H 'Content-Type: application/json' -d "{\"version\": \"$base_version\", \"confirm\": true}" \
  https://127.0.0.1:18443/api/update/go-back | jq -e '.ok == true' >/dev/null || { echo "FAIL: going back did not start"; exit 1; }
wait_update 900 ".booted == \"$base_version\" and .accepted == \"$base_version\"" || { echo "FAIL: the box did not go back to $base_version"; exit 1; }
timeline | grep -q "Went back to $base_version" || { echo "FAIL: going back was not finished"; timeline; exit 1; }

echo "==> 6/6 Self-update to $bad, which never becomes healthy (must fall back to $base_version)"
ln -sfn bad "$serve/current"
start_install "$bad"
wait_update 1500 ".booted == \"$base_version\" and .failed == \"$bad\"" || { echo "FAIL: the box did not fall back to $base_version"; exit 1; }
echo "==> Smoke test passed"
