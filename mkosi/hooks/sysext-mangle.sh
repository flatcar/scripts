#!/usr/bin/env bash
# build_sysext's tail: the mangle script, then its extension-release instead of
# mkosi's. A finalize script sees only the overlay's upper layer, like upstream.
set -euo pipefail

[[ "${MKOSI_DEBUG:-0}" == "1" ]] && set -x

. "${SRCDIR}/lib/sdk-env.sh"

SYSEXT_ID="$(jq -r '.Output' "${MKOSI_CONFIG}")"
mapfile -t packages < <(jq -r '.Packages[]' "${MKOSI_CONFIG}")
mangle="${BUILD_LIBRARY_DIR}/sysext_mangle_${SYSEXT_ID}"
# OEM sysexts use their metapackage's files/manglefs.sh (create_oem_sysexts).
if [[ ${SYSEXT_ID} == oem-* ]]; then
  mangle="$(portageq get_repo_path / coreos-overlay)/${packages[0]}/files/manglefs.sh"
fi
if [[ -x "${mangle}" ]]; then
  "${mangle}" "${BUILDROOT}"
else
  echo "[mangle] ${SYSEXT_ID}: no ${mangle##*/}"
fi

# As build_sysext: opaque dirs would hide base's contents. mkosi's overlay
# uses userxattr, so check the user namespace too.
find "${BUILDROOT}" -xdev -type d -print0 | while IFS= read -r -d '' dir; do
  for ns in user trusted; do
    if [[ "$(getfattr -h --only-values -n "${ns}.overlay.opaque" "${dir}" 2>/dev/null)" == y ]]; then
      setfattr -h -x "${ns}.overlay.opaque" "${dir}"
    fi
  done
done

# build_sysext:236-240, 293-319 from here on.
ARCH="$(jq -r '.Architecture' "${MKOSI_CONFIG}")"
outdir="$(mkosi_output_dir)"
FLATCAR_VERSION_ID="$(. "${outdir}/base/usr/lib/os-release"; echo "${VERSION_ID}")"

# If there's only one package, grab its metadata for the sysext.
unset PVR HOMEPAGE SYSEXT_NAME
if [[ ${#packages[@]} -eq 1 ]]; then
  pkgdb="${outdir}/${SUBIMAGE:?}-pkgdb"
  CPV=$(portageq best_version "${pkgdb}" "${packages[0]}")
  IFS=$'\n' read -r -d '' PVR HOMEPAGE SYSEXT_NAME < <(portageq metadata "${pkgdb}" installed "${CPV}" PVR HOMEPAGE SYSEXT_NAME; printf '\0')
fi

EXTENSION_RELOAD_MANAGER=0
[[ -d ${BUILDROOT}/usr/lib/systemd ]] && EXTENSION_RELOAD_MANAGER=1

EXTENSION_RESTART_UNITS=()
[[ -d ${BUILDROOT}/usr/lib/tmpfiles.d ]] && EXTENSION_RESTART_UNITS+=( systemd-tmpfiles-setup-again.service )
[[ -d ${BUILDROOT}/usr/lib/udev/rules.d ]] && EXTENSION_RESTART_UNITS+=( systemd-udev-trigger.service )

grep . <<EOF | install -m0644 -D /dev/stdin "${BUILDROOT}/usr/lib/extension-release.d/extension-release.${SYSEXT_ID}"
ID='flatcar'
${VERSION_FIELD_OVERRIDE:-VERSION_ID}=${FLATCAR_VERSION_ID@Q}
ARCHITECTURE=${ARCH@Q}
EXTENSION_RELOAD_MANAGER=${EXTENSION_RELOAD_MANAGER}
EXTENSION_RESTART_UNITS='${EXTENSION_RESTART_UNITS[*]}'
SYSEXT_ID=${SYSEXT_ID@Q}
${SYSEXT_NAME:+SYSEXT_NAME=${SYSEXT_NAME@Q}}
${PVR:+SYSEXT_VERSION_ID=${PVR@Q}}
${HOMEPAGE:+SYSEXT_HOME_URL=${HOMEPAGE@Q}}
SYSEXT_BUG_REPORT_URL='https://issues.flatcar.org'
EOF

# Label against base's policy; mkosi's SELinuxRelabel= is off for sysexts.
if pkg_use_enabled coreos-base/coreos selinux; then
  # setfiles from version 3.11 requires the passed path to have no symlinks
  real_install_root=$(realpath "${BUILDROOT}")
  real_fs_root=$(realpath "${outdir}/base")
  setfiles -Dv -r "${real_install_root}" -c "${real_fs_root}"/etc/selinux/mcs/policy/policy.* "${real_fs_root}/etc/selinux/mcs/contexts/files/file_contexts" "${real_install_root}/usr"
fi
