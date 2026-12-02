#!/bin/bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT=$(mktemp)
CRI_LOG=$(mktemp)
LATE_AVC_LOG=$(mktemp)
IPE_DIR=$(mktemp -d)
CONFIG_PATH=$(mktemp)
export CRI_LOG LATE_AVC_LOG ACL_IPE_DIR="$IPE_DIR" ACL_CONTAINERD_CONFIG_PATH="$CONFIG_PATH"
trap 'rm -f -- "$OUTPUT" "$CRI_LOG" "$LATE_AVC_LOG" "$CONFIG_PATH" "$IPE_DIR/policies/acl_ipe_boot_policy/active"; rmdir -- "$IPE_DIR/policies/acl_ipe_boot_policy" "$IPE_DIR/policies" "$IPE_DIR"' EXIT

dmesg() {
    printf '%s\n' "${DMESG_LOG:-boot completed}"
    [[ "${POST_AVC_SOURCE:-}" == dmesg ]] && cat "$LATE_AVC_LOG"
    return 0
}
journalctl() {
    printf '%s\n' "${JOURNAL_LOG:-}"
    [[ "${POST_AVC_SOURCE:-}" == journal ]] && cat "$LATE_AVC_LOG"
    return 0
}
getenforce() { printf '%s\n' "${MODE:-Enforcing}"; }
stat() { printf '%s\n' 'system_u:object_r:shadow_t:s0'; }
chcon() { :; }
sleep() { :; }
timeout() {
    local duration="$1" status=0
    shift
    if [[ "$1" == crictl && "$duration" != "${3%s}" ]]; then
        return 1
    fi
    "$@" || status=$?
    if [[ "${EXPIRE_AFTER_PULL:-false}" == true && "${4:-}" == pull && "$status" -eq 0 ]] ||
        [[ "${EXPIRE_AFTER_START:-false}" == true && "${4:-}" == start && "$status" -eq 0 ]]; then
        SECONDS=190
    fi
    return "$status"
}
append_unrelated_avc() {
    printf '%s\n' 'audit: avc: denied { write } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0' >> "$LATE_AVC_LOG"
}
containerd() {
    [[ "$1" == --config && "$2" == "$ACL_CONTAINERD_CONFIG_PATH" && "$3" == config && "$4" == dump ]] || return 1
    [[ "${CONFIG_ERROR:-false}" == false ]] || return 1
    printf "[plugins.'io.containerd.cri.v1.images']\n  snapshotter = '%s'\n" "${SNAPSHOTTER:-erofs}"
}
crictl() {
    [[ "$1" == --timeout ]] || return 1
    local client_timeout="$2"
    shift 2
    printf '%s\n' "$*" >> "$CRI_LOG"
    case "$1" in
        pull) [[ "$client_timeout" == 60s ]] || return 1 ;;
        stop|rm|stopp|rmp) [[ "$client_timeout" == 5s ]] || return 1 ;;
        *) [[ "$client_timeout" == 120s ]] || return 1 ;;
    esac
    case "$1" in
        pull)
            local attempts
            attempts=$(grep -c '^pull ' "$CRI_LOG")
            (( attempts > ${PULL_FAILURES:-0} ))
            ;;
        runp)
            jq -e '.linux.cgroup_parent == "system.slice" and
                   .linux.security_context.namespace_options.network == 2' "$2" > /dev/null || return 1
            printf '%s\n' sandbox-123
            ;;
        create)
            jq -e '.image.image == "mcr.microsoft.com/azurelinux/base/nginx:1" and
                   .linux.security_context.selinux_options.type == "container_t" and
                   .linux.security_context.run_as_user.value == 0 and
                   (.command[2] | contains("tr -d")) and
                   .envs[0].key == "LC_ALL" and .envs[0].value == "C" and
                   .mounts[0].readonly == true and
                   .mounts[0].selinux_relabel == false and
                   (.mounts[0].host_path | startswith("/tmp/acl-selinux-denial."))' "$3" > /dev/null || return 1
            [[ "${CREATE_ERROR:-false}" == false ]] || return 1
            printf '%s\n' container-123
            ;;
        start)
            if [[ "${POST_AVC_KIND:-}" == unrelated ]]; then
                append_unrelated_avc
            fi
            return 0
            ;;
        inspect)
            printf '{"status":{"state":"%s","exitCode":%s}}\n' \
                "${CONTAINER_STATE:-CONTAINER_EXITED}" "${READ_EXIT:-1}"
            ;;
        logs)
            if [[ "${POST_AVC_KIND:-}" == expected ]]; then
                printf '%s\n' 'audit: avc: denied { read } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0' >> "$LATE_AVC_LOG"
            fi
            printf '%s\n' "${PROCESS_CONTEXT:-system_u:system_r:container_t:s0:c123,c456}"
            if [[ "${READ_EXIT:-1}" -ne 0 ]]; then
                printf 'cat: /acl-selinux-denial: %s\n' "${READ_ERROR:-Permission denied}" >&2
            fi
            ;;
        rmp)
            if [[ "${POST_AVC_KIND:-}" == cleanup ]]; then
                append_unrelated_avc
            fi
            return 0
            ;;
        stop|rm|stopp) return 0 ;;
        *) echo "Unexpected crictl invocation: $*" >&2; return 1 ;;
    esac
}
export -f dmesg journalctl getenforce stat chcon sleep timeout append_unrelated_avc containerd crictl

check_case() {
    local name="$1" expected_status="$2" expected_output="$3" expect_cri="${4:-true}" status=0
    : > "$CRI_LOG"
    : > "$LATE_AVC_LOG"
    bash "$SCRIPT_DIR/run-selinux-avc-test.sh" > "$OUTPUT" 2>&1 || status=$?
    if [[ "$status" -ne "$expected_status" ]] || ! grep -Fq "$expected_output" "$OUTPUT"; then
        printf 'FAIL: %s (status %s, expected %s)\n' "$name" "$status" "$expected_status" >&2
        cat "$OUTPUT" >&2
        exit 1
    fi
    if { grep -Fq 'runp ' "$CRI_LOG" && ! grep -Fq 'rmp sandbox-123' "$CRI_LOG"; } ||
        { grep -Fq 'start container-123' "$CRI_LOG" && ! grep -Fq 'rm container-123' "$CRI_LOG"; }; then
        printf 'FAIL: %s did not clean up the CRI container and sandbox\n' "$name" >&2
        cat "$CRI_LOG" >&2
        exit 1
    fi
    if [[ "$expect_cri" == false && -s "$CRI_LOG" ]]; then
        printf 'FAIL: %s unexpectedly invoked CRI\n' "$name" >&2
        cat "$CRI_LOG" >&2
        exit 1
    fi
    printf 'PASS: %s\n' "$name"
}

check_case 'confined read is denied' 0 'Enforcing SELinux denied container_t read of shadow_t'
PULL_FAILURES=1
export PULL_FAILURES
check_case 'one failed pull retries successfully' 0 'Enforcing SELinux denied container_t read of shadow_t'
[[ $(grep -c '^pull ' "$CRI_LOG") == 2 ]]
PULL_FAILURES=2
export PULL_FAILURES
check_case 'pull attempts are bounded' 1 'Could not pull SELinux probe image after 2 attempts'
[[ $(grep -c '^pull ' "$CRI_LOG") == 2 ]]
unset PULL_FAILURES
EXPIRE_AFTER_PULL=true
export EXPIRE_AFTER_PULL
check_case 'CRI work fails before using cleanup reserve' 1 'SELinux probe CRI deadline exceeded'
unset EXPIRE_AFTER_PULL
EXPIRE_AFTER_START=true
export EXPIRE_AFTER_START
check_case 'expired CRI budget still cleans up the container and sandbox' 1 'SELinux probe CRI deadline exceeded'
unset EXPIRE_AFTER_START
READ_EXIT=0
export READ_EXIT
check_case 'unexpectedly allowed read fails' 1 'Confined read was not denied as expected (exit 0)'
READ_EXIT=139
export READ_EXIT
check_case 'crashed read is not accepted' 1 'Confined read was not denied as expected (exit 139)'
READ_EXIT=1
READ_ERROR='No such file or directory'
export READ_EXIT READ_ERROR
check_case 'other read failure is not accepted' 1 'Confined read was not denied as expected (exit 1)'
unset READ_ERROR
PROCESS_CONTEXT=system_u:system_r:spc_t:s0
export PROCESS_CONTEXT
check_case 'wrong process domain fails' 1 'Probe process did not run as container_t'
unset PROCESS_CONTEXT
CREATE_ERROR=true
export CREATE_ERROR
check_case 'container startup failure is reported' 1 'Could not create SELinux probe container'
unset CREATE_ERROR
CONTAINER_STATE=CONTAINER_RUNNING
export CONTAINER_STATE
check_case 'hung container fails' 1 'SELinux probe container did not exit'
unset CONTAINER_STATE
MODE=Permissive
export MODE
check_case 'permissive mode fails' 1 'SELinux is not enforcing'
unset MODE

DMESG_LOG='audit: avc: denied { read } comm="cat" name="other" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG
check_case 'unrelated AVC still fails' 1 'AVC denials found in dmesg: 1'
DMESG_LOG='audit: avc: denied { read } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG
check_case 'prior CRI probe AVC is excluded' 0 'Enforcing SELinux denied container_t read of shadow_t'
DMESG_LOG='audit: avc: denied { read } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456,c789 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG
check_case 'unexpected source categories are not excluded' 1 'AVC denials found in dmesg: 1'
DMESG_LOG='boot completed'
JOURNAL_LOG='audit: avc: denied { read } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0:c123,c456 tclass=file permissive=0'
export DMESG_LOG JOURNAL_LOG
check_case 'category-tagged target is not excluded' 1 'AVC denials found in journal: 1'
JOURNAL_LOG=''
export JOURNAL_LOG
DMESG_LOG='audit: avc: denied { write } comm="cat" name="acl-selinux-denial.abcdef" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG
check_case 'other access to probe is not excluded' 1 'AVC denials found in dmesg: 1'
DMESG_LOG='boot completed'
JOURNAL_LOG='audit: avc: denied { read } comm="cat" name="other" scontext=system_u:system_r:container_t:s0:c123,c456 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG JOURNAL_LOG
check_case 'unrelated journal AVC still fails' 1 'AVC denials found in journal: 1'

DMESG_LOG='boot completed'
JOURNAL_LOG=''
export DMESG_LOG JOURNAL_LOG
POST_AVC_SOURCE=dmesg
POST_AVC_KIND=expected
export POST_AVC_SOURCE POST_AVC_KIND
check_case 'expected probe read AVC after startup is excluded' 0 'Enforcing SELinux denied container_t read of shadow_t'
POST_AVC_KIND=unrelated
export POST_AVC_KIND
check_case 'unexpected AVC during startup fails post-probe dmesg scan' 1 'AVC denials found in dmesg: 1'
POST_AVC_SOURCE=journal
export POST_AVC_SOURCE
check_case 'unexpected AVC during startup fails post-probe journal scan' 1 'AVC denials found in journal: 1'
POST_AVC_SOURCE=dmesg
POST_AVC_KIND=cleanup
export POST_AVC_SOURCE POST_AVC_KIND
check_case 'unexpected AVC during cleanup fails post-probe scan' 1 'AVC denials found in dmesg: 1'
unset POST_AVC_SOURCE POST_AVC_KIND

mkdir -p "$IPE_DIR/policies/acl_ipe_boot_policy"
printf '1\n' > "$IPE_DIR/policies/acl_ipe_boot_policy/active"
check_case 'active IPE EROFS skips only denial probe' 0 'SKIPPED: SELinux denied-read probe with IPE EROFS CRI' false
MODE=Permissive
export MODE
check_case 'active IPE EROFS still requires enforcing mode' 1 'SELinux is not enforcing' false
unset MODE
DMESG_LOG='audit: avc: denied { read } comm="other" name="other" scontext=system_u:system_r:container_t:s0 tcontext=system_u:object_r:shadow_t:s0 tclass=file permissive=0'
export DMESG_LOG
check_case 'active IPE EROFS still rejects unrelated AVC' 1 'AVC denials found in dmesg: 1' false
DMESG_LOG='boot completed'
export DMESG_LOG
SNAPSHOTTER=overlayfs
export SNAPSHOTTER
check_case 'active IPE with overlayfs runs denial probe' 0 'Enforcing SELinux denied container_t read of shadow_t'
unset SNAPSHOTTER
printf '0\n' > "$IPE_DIR/policies/acl_ipe_boot_policy/active"
check_case 'inactive IPE runs denial probe' 0 'Enforcing SELinux denied container_t read of shadow_t'
printf 'invalid\n' > "$IPE_DIR/policies/acl_ipe_boot_policy/active"
check_case 'unexpected IPE state fails' 1 'Unexpected IPE policy state: invalid' false
printf '1\n' > "$IPE_DIR/policies/acl_ipe_boot_policy/active"
CONFIG_ERROR=true
export CONFIG_ERROR
check_case 'unreadable IPE snapshotter fails' 1 'Could not determine IPE containerd CRI snapshotter' false
