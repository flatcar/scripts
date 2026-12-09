#!/bin/bash

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/impl/util.sh"

github_inactivity=15
if [[ ${1:-} = '-g' ]]; then
    github_inactivity=${2}
    shift 2
fi

gentoo_url=${1}; shift
scripts_repo=${1}; shift
old_ref=${1}; shift
new_ref=${1}; shift
gentoo_out_dir=${1}; shift

if [[ -z ${gentoo_out_dir} ]]; then
    fail "Path to target directory for Gentoo must not be empty"
fi
if [[ -e ${gentoo_out_dir} ]]; then
    fail "Expected ${gentoo_out_dir} to not exist"
fi

echo "Creating workdir"

dir=$(mktemp -d -p .)
dir=$(realpath "${dir}")

echo "Workdir: ${dir}"
echo "Figuring out gentoo commits for ${old_ref} and ${new_ref}"

b1="tmp-branch-${RANDOM}"
b2="tmp-branch-${RANDOM}"

git -C "${scripts_repo}" worktree add --quiet -b "${b1}" "${dir}/old-scripts" "${old_ref}"
git -C "${scripts_repo}" worktree add --quiet -b "${b2}" "${dir}/new-scripts" "${new_ref}"

old_gentoo_hash=$(git -C "${dir}/old-scripts" submodule status | xgrep -m1 -F 'sdk_container/src/third_party/gentoo')
old_gentoo_hash=${old_gentoo_hash:1}
old_gentoo_hash=${old_gentoo_hash%% *}
new_gentoo_hash=$(git -C "${dir}/new-scripts" submodule status | xgrep -m1 -F 'sdk_container/src/third_party/gentoo')
new_gentoo_hash=${new_gentoo_hash:1}
new_gentoo_hash=${new_gentoo_hash%% *}

git -C "${scripts_repo}" worktree remove -f "${dir}/old-scripts"
git -C "${scripts_repo}" worktree remove -f "${dir}/new-scripts"
git -C "${scripts_repo}" branch --quiet -D "${b1}" "${b2}"

echo "Gentoo commit for ${old_ref}: ${old_gentoo_hash}"
echo "Gentoo commit for ${new_ref}: ${new_gentoo_hash}"

function kill_if_inactive() {
    local silent=''
    if [[ ${1:-} = '--quiet' ]]; then silent=x; shift; fi
    local workdir=${1}; shift
    local timeout=${1}; shift
    local -n ret_ref=${1}; shift
    # rest is a command and its args

    local cmd_type
    cmd_type=$(type -t "${1}")
    if [[ ${cmd_type} != 'file' ]]; then
        fail "Expected ${1} to be an executable file, not ${cmd_type}"
    fi

    local pipe="${workdir}/output_pipe"
    mkfifo "${pipe}"
    local rvfile="${workdir}/rv"

    (
        # disable job control in this subshell - no need for it and gets
        # rid of annoying messages printed by bash when subprocess
        # finishes before waiting for it
        set +m
        # disable kill builtin in favor of external program, will use it
        # for killing the process group
        enable -n kill
        # run command as subprocess inside a block to shut up the `[1]
        # ${PID}` message, also assign it a separate process group, so we
        # can kill it and its children if need be
        { setpgid "${@}" &>"${pipe}" & } 2>/dev/null
        local -i pid=${!} ret
        local REPLY
        # wait for first message from the command
        ret=0
        read -r -t "${timeout}" <"${pipe}" || ret=${?}
        if [[ ret -gt 128 ]]; then
            local -i pgid to_kill
            # shellcheck disable=SC2009 # pgrep won't give us process group id
            pgid=$(ps -o pgid "${pid}" | grep -o '[0-9]*')
            # avoid sending -1 to kill
            if [[ pgid -eq 1 ]]; then to_kill=pid; else to_kill=-pgid; fi
            # timed out, kill the command
            #
            # docs say nothing about its exit status…
            kill -SIGTERM "${to_kill}" || :
        elif [[ ret -eq 0 ]]; then
            if [[ -n ${silent} ]]; then
                while read -r; do :; done <"${pipe}"
            else
                # print the first message from the command and the rest of
                # stuff from the pipe
                echo "${REPLY}"
                while read -r; do
                    echo "${REPLY}"
                done <"${pipe}"
            fi
        else
            # nothing to do, command printed nothing and finished before
            # timeout
            :
        fi

        ret=0
        wait "${pid}" 2>/dev/null || ret=$?
        echo "${ret}" >"${rvfile}"
    )

    gf_ret=$(<"${rvfile}")
    rm "${pipe}" "${rvfile}"
}

function git_fetch() {
    local workdir=${1}; shift
    local repo=${1}; shift
    local git_ref=${1}; shift

    local -i i gf_ret times=5
    local success=''
    for ((i = 0; i < times; ++i)); do
        gf_ret=0
        kill_if_inactive --quiet "${workdir}" "${github_inactivity}" gf_ret git -C "${repo}" fetch --depth 1 origin "${git_ref}"
        if [[ gf_ret -eq 0 ]]; then
            success=x
            break;
        elif [[ gf_ret -le 128 ]]; then
            fail "git failed with exit status ${gf_ret}"
        fi
    done
    if [[ -z ${success} ]]; then
        fail "github at its best (fetching ${git_ref} from ${repo} failed ${times} times because of inactivity)"
    fi
}

mkdir -p "${gentoo_out_dir}"

git -C "${gentoo_out_dir}" init --quiet
git -C "${gentoo_out_dir}" remote add origin "${gentoo_url}"

echo "Fetching ${new_gentoo_hash} from ${gentoo_url}"

git_fetch "${dir}" "${gentoo_out_dir}" "${new_gentoo_hash}"

if [[ ${new_gentoo_hash} != "${old_gentoo_hash}" ]]; then
    git -C "${gentoo_out_dir}" worktree add --quiet -b 'gentoo-tmp' "${dir}/gentoo-tmp" FETCH_HEAD

    echo "Fetching ${old_gentoo_hash} from ${gentoo_url}"

    git_fetch "${dir}" "${gentoo_out_dir}" "${old_gentoo_hash}"
    git -C "${gentoo_out_dir}" checkout --quiet FETCH_HEAD
    rm -rf "${dir}/gentoo-tmp/.git"
else
    git -C "${gentoo_out_dir}" checkout --quiet FETCH_HEAD
fi

rm -rf "${gentoo_out_dir}/.git"

echo "Assembling a fake Gentoo repo"

git -C "${gentoo_out_dir}" init --quiet
touch "${gentoo_out_dir}/.pkg-auto-fake-gentoo-repo"
git -C "${gentoo_out_dir}" add .
git -C "${gentoo_out_dir}" commit --quiet -m old
git -C "${gentoo_out_dir}" tag old
if [[ ${new_gentoo_hash} != "${old_gentoo_hash}" ]]; then
    mv "${gentoo_out_dir}/.git" "${dir}/dotgit"
    # shellcheck disable=SC2115 # we know gentoo_out_dir is not empty at this point
    rm -rf "${gentoo_out_dir}/"{*,.*}
    mv "${dir}/dotgit" "${gentoo_out_dir}/.git"
    touch "${gentoo_out_dir}/.pkg-auto-fake-gentoo-repo"
    cp -a "${dir}/gentoo-tmp/"{*,.*} "${gentoo_out_dir}"
    git -C "${gentoo_out_dir}" add .
    git -C "${gentoo_out_dir}" commit --quiet -m new
fi
git -C "${gentoo_out_dir}" tag new

echo "Removing workdir"

rm -rf "${dir}"

echo "Done"
