#!/bin/bash

set -euo pipefail

WORK_SCRIPTS_DIR=${PWD}/scripts

source "${0%/*}/common.sh"

mkdir pkg-auto-workdir
git -C scripts fetch --depth 1 origin krnowak/pkg-auto-commits
git -C scripts worktree add ../pkg-auto-workdir/pkg-auto-scripts krnowak/pkg-auto-commits
cd pkg-auto-workdir
./pkg-auto-scripts/pkg_auto/download_sdk_and_listings.sh -s ../scripts -x aux-cleanups aux

cat <<EOF >config
scripts: ../scripts
aux: aux
reports: reports
old-base: ${OLD_BASE}
new-base: ${NEW_BASE}
cleanups: file,wd-cleanups
ignore-packages: dev-lang/rust-bin,x11-drivers/nvidia-drivers-service
EOF

echo "Update \`sdk_container/src/third_party/gentoo\` to ${REPO}@${COMMIT}." >PR_BODY

if ./pkg-auto-scripts/pkg_auto/generate_reports.sh -w wd config; then

    {
        echo
        echo 'Generating reports succeeded, see uploaded artifacts'
    } >>PR_BODY
    if [[ -s reports/updates/changelog_stubs ]]; then
        if grep -q -F TODO reports/updates/changelog_stubs; then
            echo "Changelog generated, TODO items remaining."
        else
            echo "Changelog generated."
        fi >>PR_BODY
        cp -a reports/updates/changelog_stubs "../scripts/changelog/updates/$(date --utc '+%F')-updates.md"
        pushd ../scripts
        prepare_git_repo
        git add ./changelog
        git commit -s -m 'changelog: Add an entry'
        popd
    fi
    if [[ -s reports/developer-warnings ]]; then
        {
            echo
            echo 'DEVEL WARNINGS:'
            echo
            cat reports/developer-warnings
        } >>PR_BODY
    fi
    if [[ -s reports/warnings ]]; then
        {
            echo
            echo 'WARNINGS:'
            echo
            cat reports/warnings
        } >>PR_BODY
    fi
    if [[ -s reports/manual-work-needed ]]; then
        {
            echo
            echo 'MANUAL WORK NEEDED:'
            echo
            cat reports/manual-work-needed
        } >>PR_BODY
    fi
    if [[ -s reports/updates/summary_stubs ]]; then
        {
            echo
            echo '---'
            echo
            cat reports/updates/summary_stubs
        } >>PR_BODY
    fi

else

    {
        echo
        echo 'Generating reports failed, see uploaded artifacts and action run'
    } >>PR_BODY

fi

# not really necessary, it seems to be slow in github runner and the
# it will be cleaned up anyway
#
# source wd-cleanups
# source aux-cleanups

{
    echo "REPORTS_DIR=${PWD}/reports"
    echo "PR_BODY_FILE=${PWD}/PR_BODY"
} >>"${GITHUB_OUTPUT}"
