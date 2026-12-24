import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYS = ROOT / "os" / "system"
EXTRA = SYS / "mkosi.extra"
UNITS = EXTRA / "usr/lib/systemd/system"
NAMES = ["mediamtx", "ezcam-config", "ezcam-config-scan", "ezcam-pipeline", "ezcam-watchdog",
         "ezcam-netwatch", "ezcam-web"]


def test_all_units_exist():
    for n in NAMES:
        assert (UNITS / f"{n}.service").exists(), n


def test_restarting_units_never_hit_start_limit():
    for f in UNITS.glob("*.service"):
        t = f.read_text()
        assert "Restart=always" not in t or "StartLimitIntervalSec=0" in t, f.name


def test_pipeline_backoff():
    t = (UNITS / "ezcam-pipeline.service").read_text()
    assert "RestartSec=2" in t and "RestartMaxDelaySec=10" in t and "PartOf=mediamtx.service" in t


def test_unit_modules_exist():
    for f in UNITS.glob("*.service"):
        for mod in re.findall(r"python3 -m ezcam\.(\w+)", f.read_text()):
            assert (ROOT / "src/ezcam" / f"{mod}.py").exists() or (ROOT / "src/ezcam" / mod / "__main__.py").exists(), mod


def test_config_runs_before_network():
    t = (UNITS / "ezcam-config.service").read_text()
    assert "Before=" in t and "NetworkManager.service" in t and "configsvc boot" in t


def test_preset_enables_services():
    t = (EXTRA / "usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    for n in ["mediamtx", "ezcam-config", "ezcam-pipeline", "ezcam-watchdog", "ezcam-netwatch", "ezcam-web"]:
        assert f"enable {n}.service" in t
    assert "disable ssh.service" in t


def test_mediamtx_config_is_generated_before_start():
    t = (UNITS / "mediamtx.service").read_text()
    assert "ExecStartPre=/usr/bin/python3 -m ezcam.mediamtx" in t
    assert "ExecStart=/usr/local/bin/mediamtx /run/ezcam/mediamtx.yml" in t
    assert "ezcam-config.service" in t.split("After=")[1].splitlines()[0]
    assert not (EXTRA / "etc/mediamtx.yml").exists()      # no static, unprotected config to fall back to


def test_openssl_is_in_the_image():
    assert "\n        openssl\n" in (SYS / "mkosi.conf").read_text()


def test_fstab_data_partition():
    assert "PARTLABEL=ezcam-data /data ext4" in (EXTRA / "etc/fstab").read_text()


def test_kernel_cmdline():
    t = (SYS / "mkosi.conf").read_text()
    line = next(l for l in t.splitlines() if l.startswith("KernelCommandLine="))
    assert "systemd.volatile=overlay" in line and "panic=30" in line
    assert "root=" not in line                    # the build adds root= with the version in it
    b = (ROOT / "scripts/build.sh").read_text()
    assert '--kernel-command-line "root=PARTLABEL=ezcam-root-$version"' in b


def test_repart_labels():
    esp = (SYS / "mkosi.repart/00-esp.conf").read_text()
    root = (SYS / "mkosi.repart/10-root.conf").read_text()
    assert "Label=ezcam-esp" in esp and "SizeMinBytes=512M" in esp and "SizeMaxBytes=512M" in esp
    assert "Label=ezcam-root" in root and "Format=erofs" in root


def test_udev_rules():
    t = (EXTRA / "usr/lib/udev/rules.d/90-ezcam.rules").read_text()
    assert "ezcam-config-scan.service" in t and "video4linux" in t and 'ATTRS{type}=="SD"' in t


def test_captive_dns():
    assert "address=/#/10.42.0.1" in (EXTRA / "etc/NetworkManager/dnsmasq-shared.d/captive.conf").read_text()


def test_mediamtx_version_pinned():
    t = (ROOT / "os/mediamtx.version").read_text()
    assert re.search(r"^version=v1\.\d+\.\d+$", t, re.M) and re.search(r"^sha256=[0-9a-f]{64}$", t, re.M)


def test_mediamtx_runs_in_its_own_runtime_dir():
    t = (UNITS / "mediamtx.service").read_text()
    assert "RuntimeDirectory=mediamtx" in t and "WorkingDirectory=/run/mediamtx" in t


def test_ssh_keys_restored_before_sshd_config_test():
    lines = [l.strip() for l in (UNITS / "ssh.service.d/ezcam.conf").read_text().splitlines()
             if l.strip().startswith("ExecStartPre=")]
    assert lines == ["ExecStartPre=", "ExecStartPre=/usr/lib/ezcam/ssh-host-keys", "ExecStartPre=/usr/sbin/sshd -t"]


def test_sound_rule_waits_for_complete_card_and_never_starts_the_service():
    lines = [l for l in (EXTRA / "usr/lib/udev/rules.d/90-ezcam.rules").read_text().splitlines()
             if "ezcam-replug" in l and not l.startswith("#")]
    sound = next(l for l in lines if 'SUBSYSTEM=="sound"' in l)
    assert 'ACTION=="change|remove"' in sound
    assert len(lines) == 2 and all("restart ezcam-replug.service" in l for l in lines)
    assert "try-restart" in (ROOT / "src/ezcam/replug.py").read_text()       # never starts a stream that is off


def test_boot_partition_writers_are_masked():
    t = (SYS / "mkosi.postinst.chroot").read_text()
    assert "systemctl mask systemd-boot-random-seed.service systemd-boot-update.service" in t


def test_ci_checks_out_the_event_ref():
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    assert t.count('git fetch --quiet origin "$REF"') == 3 and t.count("checkout --quiet FETCH_HEAD") == 3
    assert t.count("REF: ${{ inputs.tag != '' && format('refs/tags/{0}', inputs.tag) || github.ref }}") == 3
    assert "github.sha" not in t


def test_release_attaches_sample_settings_file():
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    assert 'cp src/ezcam/ezcam.conf.example "$RUNNER_TEMP/ezcam.conf"' in t
    assert 'gh release upload "$TAG" out/ezcam-installer-*.iso "$RUNNER_TEMP/ezcam.conf"' in t


def test_stopping_the_stream_on_purpose_is_not_a_failure():
    # FFmpeg exits with 255 when it is stopped by a signal (a restart, a camera or mic change).
    assert "SuccessExitStatus=255" in (UNITS / "ezcam-pipeline.service").read_text()


def test_ci_uses_current_action_versions():
    # v5 / v4 target Node.js 20, which GitHub has deprecated (warning annotations on every run).
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "actions/setup-python@v7" in t and "actions/upload-artifact@v7" in t


def test_update_units():
    check = (UNITS / "ezcam-update-check.service").read_text()
    install = (UNITS / "ezcam-update.service").read_text()
    bless = (UNITS / "ezcam-bless.service").read_text()
    assert "python3 -m ezcam.update check" in check and "Type=oneshot" in check
    assert "python3 -m ezcam.update install" in install and "TimeoutStartSec=infinity" in install
    assert "python3 -m ezcam.update bless" in bless and "ezcam-web.service" in bless and "mediamtx.service" in bless
    preset = (EXTRA / "usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    assert "enable ezcam-bless.service" in preset
    assert "enable ezcam-update.service" not in preset      # installs only start from the status page


def test_only_the_health_check_accepts_a_new_version():
    t = (SYS / "mkosi.postinst.chroot").read_text()
    assert "systemd-bless-boot.service" in t.split("systemctl mask")[-1] or "mask systemd-bless-boot.service" in t


def test_update_tools_are_in_the_image():
    t = (SYS / "mkosi.conf").read_text()
    for pkg in ("zstd", "erofs-utils", "fdisk"):
        assert f"\n        {pkg}\n" in t, pkg


def test_build_publishes_update_files_and_checksums():
    b = (ROOT / "scripts/build.sh").read_text()
    assert 'ezcam-root-${version}.raw.zst' in b and 'ezcam-uki-${version}.efi' in b and "SHA256SUMS" in b
    assert "build.json" in b and "test-updates" in b
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    for name in ("out/ezcam-root-*.raw.zst", "out/ezcam-uki-*.efi", "out/SHA256SUMS"):
        assert name in ci, name


def test_boot_partition_is_not_mounted_while_running():
    # systemd would otherwise auto-mount the boot partition read-write at /boot,
    # which blocks the updater's own mount and leaves the FAT open to power cuts.
    t = (SYS / "mkosi.conf").read_text()
    line = next(l for l in t.splitlines() if l.startswith("KernelCommandLine="))
    assert "systemd.gpt_auto=0" in line.split()


def test_readme_pictures_exist():
    readme = (ROOT / "README.md").read_text()
    pictures = re.findall(r'<img src="([^"]+)"', readme)
    assert pictures and all((ROOT / p).is_file() for p in pictures)


def test_no_login_prompt_on_the_serial_console():
    # The kernel logs to ttyS0 (console=), which makes systemd start a login prompt there. A box
    # without a serial port restarts it every 10 s and fills the logs.
    assert "systemctl mask serial-getty@ttyS0.service" in (SYS / "mkosi.postinst.chroot").read_text()
    assert 'grep -q "serial-getty@ttyS0"' in (ROOT / "tests/vm/smoke.sh").read_text()


# ---------- kept logs ----------

def test_logs_are_kept_on_the_data_partition_before_the_journal_is_flushed():
    t = (UNITS / "ezcam-logstore.service").read_text()
    assert "DefaultDependencies=no" in t
    assert "ExecStart=/usr/bin/python3 -m ezcam.logstore start" in t
    assert "ExecStop=/usr/bin/python3 -m ezcam.logstore stop" in t and "RemainAfterExit=yes" in t
    after = re.search(r"^After=(.*)$", t, re.M).group(1).split()
    before = re.search(r"^Before=(.*)$", t, re.M).group(1).split()
    assert "data.mount" in after and "systemd-journald.service" in after
    assert "systemd-journal-flush.service" in before and "sysinit.target" in before
    assert "enable ezcam-logstore.service" in (EXTRA / "usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    assert (ROOT / "src/ezcam/logstore.py").exists()


def test_journal_is_kept_small_and_written_often():
    t = (EXTRA / "usr/lib/systemd/journald.conf.d/10-ezcam.conf").read_text()
    assert "[Journal]" in t and "Storage=persistent" in t
    assert re.search(r"^SystemMaxUse=\d+M$", t, re.M) and re.search(r"^SyncIntervalSec=\d+s$", t, re.M)


def test_machine_id_comes_from_the_hardware_so_it_is_the_same_every_start():
    # The root is read-only with a throw-away overlay: without this the ID is new on every start.
    assert "systemd.machine_id=firmware" in (SYS / "mkosi.conf").read_text()


def test_stream_stop_is_put_on_the_timeline():
    t = (UNITS / "ezcam-pipeline.service").read_text()
    assert "ExecStopPost=/usr/bin/python3 -m ezcam.events --stream-stopped" in t


# ---------- CI takes less time ----------

def test_ci_runs_once_per_change_and_cancels_superseded_runs():
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    # Branch work is tested by its pull request; a push to any branch as well ran everything twice.
    assert 'branches: ["main"]' in t and 'branches: ["**"]' not in t and 'tags: ["v*"]' in t
    assert "group: ci-${{ github.event.pull_request.number || github.ref }}" in t
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in t     # never on main or a release


def test_ci_skips_the_image_when_a_pull_request_changes_only_documentation():
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "image: ${{ steps.changes.outputs.image }}" in t
    assert "if: needs.unit.outputs.image != 'false'" in t
    script = t[t.index("id: changes"):t.index("- uses: actions/setup-python")]
    import subprocess
    body = script[script.index("run: |") + len("run: |"):]
    body = "\n".join(line[10:] for line in body.splitlines())

    def decide(event, files):
        # Run the workflow's own script with a fake git that lists the given files.
        fake_git = f'git() {{ printf "%s\\n" {" ".join(repr(f) for f in files)}; }}\n'
        r = subprocess.run(["bash", "-c", fake_git + body], capture_output=True, text=True,
                           env={"GITHUB_EVENT_NAME": event, "GITHUB_OUTPUT": "/dev/stdout", "PATH": "/usr/bin:/bin"})
        return r.stdout.strip()

    assert decide("pull_request", ["README.md", "docs/hardware-test.md", "docs/images/x.png"]) == "image=false"
    assert decide("pull_request", ["README.md", "src/ezcam/runner.py"]) == "image=true"
    assert decide("pull_request", ["tests/vm/smoke.sh"]) == "image=true"
    assert decide("push", ["README.md"]) == "image=true"            # main and releases always build


# ---------- v0.1.7: stability ----------

def test_wifi_power_saving_is_off():
    # Intel WiFi's power saving parks the radio between packets: sudden lag and stutter.
    t = (EXTRA / "etc/NetworkManager/conf.d/ezcam.conf").read_text()
    assert re.search(r"^\[connection\]\nwifi\.powersave=2$", t, re.M)


def test_usb_power_saving_is_off():
    # A camera or mic put to sleep mid-stream drops out.
    assert "usbcore.autosuspend=-1" in (SYS / "mkosi.conf").read_text()


def test_hang_protection_uses_the_hardware_watchdog():
    t = (EXTRA / "usr/lib/systemd/system.conf.d/10-ezcam.conf").read_text()
    assert "[Manager]" in t and re.search(r"^RuntimeWatchdogSec=\d+s$", t, re.M)
    assert re.search(r"^RebootWatchdogSec=\d+min$", t, re.M)


def test_more_hardware_is_supported():
    t = (SYS / "mkosi.conf").read_text()
    for pkg in ("mesa-va-drivers", "firmware-amd-graphics", "firmware-mediatek", "firmware-brcm80211",
                "intel-microcode", "amd64-microcode"):
        assert re.search(rf"^\s+{pkg}$", t, re.M), pkg


def test_long_run_streaming_test_in_the_vm():
    smoke = (ROOT / "tests/vm/smoke.sh").read_text()
    assert 'soak=${SOAK_S:-900}' in smoke and "rtsps://ezcam:Smoke-Test_1.pw@127.0.0.1:18322/camera" in smoke
    assert "test_camera = true" in (ROOT / "tests/vm/ezcam-test.conf").read_text()
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert re.search(r"apt-get install -y .*\bffmpeg\b", ci)


# ---------- v0.1.8: monthly security refresh, SRT in the VM test ----------

def test_monthly_refresh_rebuilds_and_publishes_a_patch_release():
    t = (ROOT / ".github/workflows/refresh.yml").read_text()
    assert "schedule:" in t and re.search(r"cron: \"\d+ \d+ \d+ \* \*\"", t) and "workflow_dispatch:" in t
    assert "contents: write" in t and "uses: ./.github/workflows/ci.yml" in t
    assert "gh release delete" in t                       # a failed build leaves no empty release behind
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "workflow_call:" in ci and "inputs.tag" in ci


def test_next_version():
    import subprocess
    script = ROOT / "scripts/next_version.py"
    for latest, nxt in (("v0.1.7", "v0.1.8"), ("v1.2.9", "v1.2.10"), ("v0.1.7-3-gabc", "v0.1.8")):
        assert subprocess.run(["python3", str(script), latest], capture_output=True, text=True).stdout.strip() == nxt
    assert subprocess.run(["python3", str(script), "nonsense"], capture_output=True).returncode != 0


def test_vm_test_also_watches_over_srt():
    smoke = (ROOT / "tests/vm/smoke.sh").read_text()
    assert "hostfwd=udp:127.0.0.1:18890-:8890" in smoke
    assert "srt://127.0.0.1:18890?streamid=read:camera:ezcam:Smoke-Test_1.pw&passphrase=Smoke-Test_1.pw" in smoke


# ---------- found on real hardware with v0.1.7 ----------

def test_kept_logs_are_let_go_before_their_folder_is_unmounted():
    # Seen at shutdown: "umount: /var/log/journal: target is busy" because systemd unmounted the
    # bind mount before ezcam-logstore had made the journal let go of it. Ordering after the mount
    # makes ezcam-logstore stop (and unmount it cleanly) first.
    t = (UNITS / "ezcam-logstore.service").read_text()
    after = re.search(r"^After=(.*)$", t, re.M).group(1).split()
    assert "var-log-journal.mount" in after
    smoke = (ROOT / "tests/vm/smoke.sh").read_text()
    assert "Failed unmounting var-log-journal.mount" in smoke


def test_unused_tpm_policy_service_is_masked():
    # "TPM device not usable as it does not support the required functionality": a failed unit at
    # every start on the NUC. The box does not use TPM policies.
    assert "systemctl mask systemd-pcrlock-make-policy.service" in (SYS / "mkosi.postinst.chroot").read_text()


def test_update_service_restarting_the_box_is_not_a_failure():
    t = (UNITS / "ezcam-update.service").read_text()
    assert re.search(r"^SuccessExitStatus=.*\bSIGTERM\b", t, re.M)


def test_monthly_refresh_can_be_tried_safely_and_skips_when_a_release_is_recent():
    t = (ROOT / ".github/workflows/refresh.yml").read_text()
    assert "dry_run:" in t and "type: boolean" in t                  # build and test only, publish nothing
    assert "RECENT_DAYS: 14" in t                                    # a release this fresh already has the fixes
    assert "scripts/release_notes.py" in t                           # the notes list what was merged


def test_release_notes_list_pull_request_titles():
    import subprocess
    log = ("Merge pull request #9 from GoldenCracker97/claude/x\x1fv0.1.8: SRT, stability report\n\x1e\n"
           "Fix a typo in the README\x1f\x1e\n")
    out = subprocess.run(["python3", str(ROOT / "scripts/release_notes.py")], input=log, capture_output=True,
                         text=True).stdout
    assert out == "- v0.1.8: SRT, stability report\n- Fix a typo in the README\n"


def test_twitch_output_unit_is_started_only_by_the_watchdog():
    t = (UNITS / "ezcam-twitch.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.twitch" in t and "Restart=always" in t
    assert "StartLimitIntervalSec=0" in t and "[Install]" not in t        # never started at boot by itself
    assert "ezcam-twitch" not in (EXTRA / "usr/lib/systemd/system-preset/90-ezcam.preset").read_text()


def test_vm_test_checks_recording_and_the_live_card():
    smoke = (ROOT / "tests/vm/smoke.sh").read_text()
    assert "/api/recordings" in smoke and "/api/brb" in smoke
    assert "brb_enabled = true" in (ROOT / "tests/vm/ezcam-test.conf").read_text()


def test_noisy_services_cannot_flood_the_log():
    # MediaMTX wrote 54,000 "without absolute time" warnings in 5 s at one stream start (8 MB of log).
    for unit in ("mediamtx.service", "ezcam-pipeline.service"):
        t = (UNITS / unit).read_text()
        assert "LogRateLimitIntervalSec=" in t and "LogRateLimitBurst=" in t, unit


def test_the_startup_ramdisk_stays_small():
    t = (SYS / "mkosi.conf").read_text()
    assert "KernelModulesInitrdInclude=default" in t
    assert "KernelModulesInitrdExclude=.*" in t       # without it the include list changes nothing
    for m in ("/mmc_block.ko", "/sdhci-pci.ko", "/uas.ko"):     # eMMC-only and USB-disk boxes still boot
        assert m in t


def test_a_stuck_stream_is_not_waited_for_at_a_restart():
    assert "TimeoutStopSec=8" in (UNITS / "ezcam-pipeline.service").read_text()


def test_go_back_service_runs_the_go_back_command():
    t = (UNITS / "ezcam-go-back@.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.update go-back %i" in t and "SuccessExitStatus=SIGTERM" in t


def test_the_unused_tpm_lock_services_are_masked():
    # Seen at every start on the box: six PCR-lock services, two failing; the box uses no
    # TPM-bound secrets.
    t = (SYS / "mkosi.postinst.chroot").read_text()
    for unit in ("systemd-pcrlock-file-system.service", "systemd-pcrlock-firmware-code.service",
                 "systemd-pcrlock-firmware-config.service", "systemd-pcrlock-machine-id.service",
                 "systemd-pcrlock-secureboot-authority.service", "systemd-pcrlock-secureboot-policy.service",
                 "systemd-pcrphase.service", "systemd-pcrphase-sysinit.service", "systemd-tpm2-setup.service"):
        assert unit in t, unit


def test_workspace_unit_brings_the_stream_back():
    unit = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-workspace.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.workspace\n" in unit
    assert "ExecStopPost=/usr/bin/python3 -m ezcam.workspace --restore\n" in unit
    assert "KillSignal=SIGTERM" in unit and "Restart=" not in unit
    boot = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-workspace-recover.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.workspace --restore\n" in boot and "WantedBy=multi-user.target" in boot


def test_workspace_recovery_runs_at_boot():
    preset = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    assert "enable ezcam-workspace-recover.service\n" in preset
    assert "ezcam-workspace.service" not in preset          # the queue only runs when the user starts it


def test_firewall_unit_runs_before_services():
    unit = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-firewall.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.firewall\n" in unit
    assert "Before=network-pre.target" in unit and "Wants=network-pre.target" in unit
    assert "mediamtx.service" in unit and "ezcam-web.service" in unit
    preset = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system-preset/90-ezcam.preset").read_text()
    assert "enable ezcam-firewall.service\n" in preset
    conf = (ROOT / "os/system/mkosi.conf").read_text()
    assert "nftables" in conf


def test_web_unit_is_unprivileged():
    unit = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-web.service").read_text()
    for line in ("User=ezcam-web", "Group=ezcam-data", "SupplementaryGroups=video render systemd-journal",
                 "AmbientCapabilities=CAP_NET_BIND_SERVICE", "CapabilityBoundingSet=CAP_NET_BIND_SERVICE",
                 "NoNewPrivileges=yes", "ProtectSystem=strict", "ReadWritePaths=-/data/overlays -/run/ezcam-page",
                 "ProtectHome=yes", "PrivateTmp=yes"):
        assert line + "\n" in unit, line
    assert "ezcam-actions.service" in unit
    helper = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-actions.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ezcam.actions\n" in helper and "User=" not in helper
    post = (ROOT / "os/system/mkosi.postinst.chroot").read_text()
    assert "groupadd --system ezcam-data" in post
    assert "useradd --system --no-create-home --shell /usr/sbin/nologin --gid ezcam-data" in post
    perms = (ROOT / "os/system/mkosi.extra/usr/lib/tmpfiles.d/ezcam-data.conf").read_text()
    for line in ("d /run/ezcam 2755 root ezcam-data -", "z /data/ezcam.conf 0640 root ezcam-data -",
                 "d /data/tls 2750 root ezcam-data -", "z /data/tls/server.key 0640 root ezcam-data -"):
        assert line in perms, line
    cfg = (ROOT / "os/system/mkosi.extra/usr/lib/systemd/system/ezcam-config.service").read_text()
    assert "ExecStartPre=-/usr/bin/systemd-tmpfiles --create /usr/lib/tmpfiles.d/ezcam-data.conf\n" in cfg


def test_saved_settings_are_not_world_readable(tmp_path):
    import stat
    from ezcam.config import save_atomic
    p = tmp_path / "ezcam.conf"
    save_atomic(p, "wifi_password = secret123\n")
    assert stat.S_IMODE(p.stat().st_mode) == 0o640


SANDBOX = ("NoNewPrivileges=yes", "PrivateTmp=yes", "ProtectHome=yes", "ProtectKernelTunables=yes",
           "ProtectControlGroups=yes", "RestrictSUIDSGID=yes")


def test_services_are_sandboxed():
    units = sorted((ROOT / "os/system/mkosi.extra/usr/lib/systemd/system").glob("*.service"))
    assert units
    for u in units:
        text = u.read_text()
        if "# Not sandboxed:" in text:          # with the reason (mounts, disks, kernel modules)
            continue
        for opt in SANDBOX:
            name = opt.split("=")[0]
            assert opt + "\n" in text or f"# Sandbox: no {name}" in text, f"{u.name}: {opt}"
    exempt = {u.name for u in units if "# Not sandboxed:" in u.read_text()}
    assert exempt == {"ezcam-bless.service", "ezcam-config-scan.service", "ezcam-config.service",
                      "ezcam-go-back@.service", "ezcam-logstore.service", "ezcam-replug.service", "ezcam-update-check.service",
                      "ezcam-update.service"}


def test_a_stuck_service_cannot_keep_the_stream_away_for_long():
    for name, limit in (("mediamtx", 4), ("ezcam-pipeline", 8)):
        unit = (ROOT / f"os/system/mkosi.extra/usr/lib/systemd/system/{name}.service").read_text()
        assert f"\nTimeoutStopSec={limit}\n" in unit, name


def test_the_stream_servers_one_noisy_line_stays_out_of_the_log():
    unit = (UNITS / "mediamtx.service").read_text()
    # "~" drops lines that match; without it, only matching lines would be kept.
    assert "\nLogFilterPatterns=~received RTP packet without absolute time\n" in unit


def test_the_license_is_complete_and_goes_into_the_image():
    import hashlib

    text = (ROOT / "LICENSE").read_bytes()
    assert hashlib.sha256(text).hexdigest() == "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"    # gnu.org's GPL-3.0
    assert 'license = "GPL-3.0-only"' in (ROOT / "pyproject.toml").read_text()
    assert "usr/share/doc/ezcam/LICENSE" in (ROOT / "scripts/build.sh").read_text()
    assert "usr/share/doc/mediamtx/LICENSE" in (ROOT / "scripts/fetch-mediamtx.sh").read_text()
    assert "WithDocs=no" not in (SYS / "mkosi.conf").read_text()              # each package's own license stays in


def test_no_release_is_built_while_the_status_page_is_broken():
    t = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "run: tests/ui/run-all.sh" in t and "needs: [unit, browser]" in t
    listed = (ROOT / "tests/ui/run-all.sh").read_text()
    for check in (ROOT / "tests/ui").glob("*.js"):
        assert check.stem == "screenshots" or f"check {check.stem}" in listed, check.name      # that one takes the README's pictures


# ---------- v0.3.0 bug hunt ----------

def test_the_data_partition_is_mended_without_anyone_at_a_keyboard():
    line = next(l for l in (SYS / "mkosi.conf").read_text().splitlines() if l.startswith("KernelCommandLine="))
    assert "fsck.repair=yes" in line.split()


def test_a_replug_check_replaced_by_the_next_one_is_not_a_failure():
    assert "SuccessExitStatus=SIGTERM" in (UNITS / "ezcam-replug.service").read_text()


def test_services_that_hang_are_restarted():
    # They say every few seconds that they work (ezcam.alive).
    for name in ("ezcam-watchdog", "ezcam-netwatch", "ezcam-web"):
        unit = (UNITS / f"{name}.service").read_text()
        assert "WatchdogSec=90" in unit and "Restart=always" in unit, name
