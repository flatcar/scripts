#!/bin/bash
#
# Copyright (c) 2021 The Flatcar Maintainers.
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

# >>> This file is supposed to be SOURCED from the repository ROOT. <<<
#
# packages_build() should be called w/ the positional INPUT parameters below.

# OS image binary packages build automation stub.
#   This script will use an SDK container to build packages for an OS image.
#
# PREREQUISITES:
#
#   1. SDK version and OS image version are recorded in sdk_container/.repo/manifests/version.txt
#   2. Scripts repo version tag of OS image version to be built is available and checked out.
#   3. SDK container is either
#       - available via ghcr.io/flatcar/flatcar-sdk-[ARCH]:[VERSION] (official SDK release)
#       OR
#       - available via build cache server "/containers/[VERSION]/flatcar-sdk-[ARCH]-[VERSION].tar.gz"
#         (dev SDK)
#
# INPUT:
#
#   1. Architecture (ARCH) of the TARGET OS image ("arm64", "amd64").
#
#
# OPTIONAL INPUT:
#
#   2. SIGNER. Environment variable. Name of the owner of the artifact signing key.
#        Defaults to nothing if not set - in such case, artifacts will not be signed.
#        If provided, SIGNING_KEY environment variable should also be provided, otherwise this environment variable will be ignored.
#
#   3. SIGNING_KEY. Environment variable. The artifact signing key.
#        Defaults to nothing if not set - in such case, artifacts will not be signed.
#        If provided, SIGNER environment variable should also be provided, otherwise this environment variable will be ignored.
#
#   4. A file ../scripts.patch to apply with "git am -3" for the scripts repo.
#
#   5. RCLONE_S3_*. Environment variables. Credentials for mirroring Portage distfiles. See rclone's documentation.
#
#   6. QUICK_REBUILD. Environment variable. When true, automatically detect which packages have changed since the last nightly and just rebuild these and their reverse dependencies.
#
# OUTPUT:
#
#   1. Exported container image "flatcar-packages-[ARCH]-[VERSION].tar.gz" with binary packages
#       pushed to buildcache (for use with tests).
#   2. "./ci-cleanup.sh" with commands to clean up temporary build resources,
#        to be run after this step finishes / when this step is aborted.
#   3. If signer key was passed, signatures of artifacts from point 1, pushed along to buildcache.
#   4. DIGESTS of the artifacts from point 1, pushed to buildcache. If signer key was passed, armored ASCII files of the generated DIGESTS files too, pushed to buildcache.

function packages_build() {
    # Run a subshell, so the traps, environment changes and global
    # variables are not spilled into the caller.
    (
        set -euo pipefail

        _packages_build_impl "${@}"
    )
}
# --

function _packages_build_impl() {
    local arch="$1"

    source ci-automation/ci_automation_common.sh
    source ci-automation/gpg_setup.sh

    source sdk_container/.repo/manifests/version.txt
    local sdk_version="${FLATCAR_SDK_VERSION}"

    # Get SDK from either the registry or import from build cache
    # This is a NOP if the image is present locally.
    local sdk_name="flatcar-sdk-${arch}"
    local docker_sdk_vernum="$(vernum_to_docker_image_version "${sdk_version}")"

    docker_image_from_registry_or_buildcache "${sdk_name}" "${docker_sdk_vernum}"
    local sdk_image="$(docker_image_fullname "${sdk_name}" "${docker_sdk_vernum}")"
    echo "docker image rm -f '${sdk_image}'" >> ./ci-cleanup.sh

    # Set name of the packages container for later rename / export
    local vernum="${FLATCAR_VERSION}"
    local docker_vernum="$(vernum_to_docker_image_version "${vernum}")"
    local packages_container="flatcar-packages-${arch}-${docker_vernum}"
    local logs_tarball="packages-${arch}-logs-$(date --utc '+%F-%H%M-%S').tar.xz"

    source sdk_lib/sdk_container_common.sh

    logdir=__build__/packages-logs-to-upload
    mkdir -p "${logdir}"

    apply_local_patches

    unset FLATCAR_DEV_BUILDS
    local tag bp_args=()
    if bool_is_true "${QUICK_REBUILD}"; then
        if tag=$(git describe --no-abbrev --tags --match "*-nightly-*"); then
            export FLATCAR_DEV_BUILDS="https://${BUILDCACHE_SERVER}"
            # If coreos-kernel needs to be rebuilt, which is somewhat likely,
            # then coreos-modules also does because of the module signing key.
            # Unfortunately, there is no way to tell Portage this, short of
            # copying all of coreos-kernel's dependencies to coreos-modules, so
            # we have to rebuild both these heavy packages unconditionally.
            bp_args+=( --getbinpkgver "$(strip_version_prefix "${tag}")" --rebuild --getbinpkg_exclude "
                $(git diff --stat --name-only "${tag}" sdk_container/src/third_party/\*.ebuild | sed -r 's:.*/([^/]+/[^/]+)/[^/]+\.ebuild$:\1:')
                sys-kernel/coreos-modules
            " )
        else
            echo "Quick rebuild requested but cannot identify the previous nightly build." >&2
        fi
    fi

    # Build packages; store packages in container
    failed=''
    ./run_sdk_container -x ./ci-cleanup.sh  -n "${packages_container}" -v "${vernum}" \
        -C "${sdk_image}" -e "FLATCAR_DEV_BUILDS ${!RCLONE_S3_*}" \
        ./build_packages --board="${arch}-usr" "${bp_args[@]}" || failed=x

    # Copy the build logs to a directory accessible for us.
    ./run_sdk_container -n "${packages_container}" -v "${vernum}" -C "${sdk_image}" \
        bash -c "source sdk_lib/sdk_container_common.sh; cp -a /build/${arch@Q}-usr/var/log/portage ${logdir@Q}; scavenge_for_configure_logs /build/${arch@Q}-usr/var/tmp/portage ${logdir@Q}" || :

    if [[ -z ${failed} ]]; then
        # run_sdk_container updates the version file, use that version from here on
        source sdk_container/.repo/manifests/version.txt
        local vernum="${FLATCAR_VERSION}"
        local docker_vernum="$(vernum_to_docker_image_version "${vernum}")"
        local packages_image="flatcar-packages-${arch}"

        # generate image + push to build cache
        docker_commit_to_buildcache "${packages_container}" "${packages_image}" "${docker_vernum}"
    fi
    if dir_contains_globs "${logdir}" '*'; then
        (
            cd "${logdir}"
            tar -cJf "${logs_tarball}" *
            create_digests "${SIGNER}" "${logs_tarball}"
            sign_artifacts "${SIGNER}" "${logs_tarball}"*
            copy_to_buildcache "build-logs/${FLATCAR_SDK_VERSION}" "${logs_tarball}"*
        )
    fi
    if [[ -n ${failed} ]]; then exit 1; fi
}
# --
