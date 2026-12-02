# Testing

ACL reuses the Flatcar **Mantle/Kola** test framework:

- **Kola** is the test harness that boots images and runs test cases against them.
- **Mantle** is the container that packages kola along with platform-specific plumbing (QEMU, cloud SDKs, etc.).

## Test Categories

- `cl.basic` — fundamental OS health checks
- `cl.verity` — dm-verity integrity validation
- `cl.ignition.*` — Ignition provisioning scenarios
- `cl.cloudinit.*` — cloud-init configuration
- `cl.update.*` — A/B update lifecycle
- `sysext.*` — sysext activation and runtime behavior

## Enforcing Tests

**`kola_enforcing.yaml`** — a structured allowlist of kola test names that must pass before any image is published, with per-platform exception rules.

Results are emitted in TAP format and converted to Markdown summaries.

## GitHub Validation

The required `github-acl-pr-validation` status check remains the ACL product
validation gate.

All 13 inherited Flatcar GitHub Actions workflow definitions in
`.github/workflows/` have a `.disabled` suffix. GitHub only discovers workflow
files ending in `.yml` or `.yaml`, so these definitions no longer register
scheduled, pull-request, comment, manual, or reusable workflows. Their contents
and helper scripts are retained for reference.

These legacy workflows assumed Flatcar release channels, package maintenance,
credentials, or runner infrastructure that is not configured for ACL. They
must not be counted as upstream compatibility coverage. Dedicated validation
of ACL changes against upstream Flatcar is follow-up work.

Re-enabling a definition requires removing its `.disabled` suffix in a reviewed
change, adapting its branch, authorization, and runner configuration, and
restoring any required reusable workflows together with their callers.

## ACL-Specific Tests

Additional tests live in `acl/tests/`:

- Secure Boot verification (`run-secureboot-test.sh`)
- systemd service health (`run-systemd-health-test.sh`)
- Disk I/O error detection (`run-dmesg-io-error-test.sh`)
- Container runtime smoke tests (`run-container-test.sh`)
- SELinux AVC check and confined-container denial probe (`run-selinux-avc-test.sh`)

The SELinux test checks for unexpected AVCs before and after its confined-read
probe and requires enforcing mode. It verifies that a confined container cannot
read a DAC-readable protected file, while still catching unrelated denials
during startup or cleanup. When IPE is active and containerd selects the EROFS
CRI snapshotter, only the denied-read probe is explicitly skipped: the EROFS
profile's mount-wide `context=` fallback conflicts with CRI workload labels.
The probe still runs on current QEMU smoke boots (without active IPE) and on
Azure without that EROFS profile. Once EROFS supports SELinux-labeled CRI
workloads, run the denied-read probe with IPE/EROFS active as well and remove
this skip.
