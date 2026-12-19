#!/usr/bin/env bash
# End-to-end test in a virtual machine:
#   1. boot the installer ISO next to a blank disk and let it install (it powers off when done)
#   2. boot the installed disk with a USB stick holding ezcam.conf
#   3. check the status page shows the settings from the stick and no service failed
#   4. run the installer again (an update) and boot without the stick: saved settings must survive
# Needs: qemu-system-x86_64, OVMF, mtools, dosfstools, curl, jq. Uses KVM when available.
set -euo pipefail
iso=$(realpath "${1:?usage: smoke.sh <installer.iso>}")
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
cleanup() {
  pkill -f "ezcam-smoke-$$" 2>/dev/null || true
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

base=(qemu-system-x86_64 -name "ezcam-smoke-$$" -machine q35 -m 2048 -smp 2 "${accel[@]}"
  -drive if=pflash,format=raw,readonly=on,file="$ovmf_code"
  -drive if=pflash,format=raw,file="$work/vars.fd"
  -drive file="$work/disk.qcow2",if=virtio,format=qcow2
  -device qemu-xhci -display none)

echo "==> 1/4 Installing from $iso"
if ! timeout $((900 * slow)) "${base[@]}" \
    -drive file="$iso",if=none,id=inst,format=raw,readonly=on -device usb-storage,drive=inst \
    -serial file:"$work/install.log" -no-reboot; then
  echo "Installer did not finish in time"; tail -50 "$work/install.log" || true; exit 1
fi
echo "    installer powered off"

echo "==> 2/4 Booting the installed system with a config stick"
mkfs.vfat -C "$work/cfg.img" 32768 >/dev/null
mcopy -i "$work/cfg.img" "$here/ezcam-test.conf" ::EZCAM.CONF
"${base[@]}" -drive file="$work/cfg.img",if=none,id=stick,format=raw -device usb-storage,drive=stick \
  -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18022-:22 \
  -serial file:"$work/boot.log" &

status=""
for _ in $(seq 1 $((60 * slow))); do
  sleep 5
  status=$(curl -s -m 5 http://127.0.0.1:18080/api/status || true)
  [[ -n "$status" ]] && break
done
if [[ -z "$status" ]]; then
  echo "Status page never answered"; tail -80 "$work/boot.log" || true; exit 1
fi

echo "==> 3/4 Checking"
echo "$status" | jq .
fail=0
[[ "$(jq -r .config_source.source <<<"$status")" == usb ]] || { echo "FAIL: settings not read from the stick"; fail=1; }
[[ "$(jq -r .stream_url <<<"$status")" == rtsp://smoketest.local:8554/camera ]] || { echo "FAIL: hostname not applied"; fail=1; }
logs=$(curl -s -m 10 http://127.0.0.1:18080/api/logs || true)
if grep -E "Failed to start|Traceback" <<<"$logs"; then echo "FAIL: errors in the logs"; fail=1; fi
grep -q "MediaMTX" <<<"$logs" || { echo "FAIL: MediaMTX did not start"; fail=1; }
banner=""
for _ in $(seq 1 12); do
  banner=$(timeout 5 bash -c 'exec 3<>/dev/tcp/127.0.0.1/18022 && head -c 7 <&3' 2>/dev/null || true)
  [[ "$banner" == SSH-2.0 ]] && break
  sleep 5
done
[[ "$banner" == SSH-2.0 ]] || { echo "FAIL: SSH did not start although ssh_enabled = true"; fail=1; }
[[ $fail == 0 ]] || exit 1

echo "==> 4/4 Updating over the existing install, then booting without the stick"
pkill -f "ezcam-smoke-$$" || true
sleep 3
if ! timeout $((900 * slow)) "${base[@]}" \
    -drive file="$iso",if=none,id=inst,format=raw,readonly=on -device usb-storage,drive=inst \
    -serial file:"$work/update.log" -no-reboot; then
  echo "Update did not finish in time"; exit 1
fi
"${base[@]}" -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:18080-:80 -serial file:"$work/boot2.log" &
status=""
for _ in $(seq 1 $((60 * slow))); do
  sleep 5
  status=$(curl -s -m 5 http://127.0.0.1:18080/api/status || true)
  [[ -n "$status" ]] && break
done
[[ "$(jq -r .config_source.source <<<"$status")" == saved ]] || { echo "FAIL: settings not kept after update"; echo "$status"; exit 1; }
[[ "$(jq -r .stream_url <<<"$status")" == rtsp://smoketest.local:8554/camera ]] || { echo "FAIL: hostname lost after update"; exit 1; }
echo "==> Smoke test passed"
