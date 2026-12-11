#!/bin/bash
#
# Generate markdown output to track Jenkins job status
# Used by jenkins-run-completion-distpatcher.yaml to pretty-print Jenkins job status to PRs

set -euo pipefail

infile="$1"
context="$2"

stage_name="$(jq -r '.event.check_run.name' <"${context}")"
stage_result="$(jq -r '.event.check_run.conclusion' <"${context}")"
stage_end_ts="$(jq -r '.event.check_run.completed_at' <"${context}")"
stage_console="$(jq -r '.event.check_run.details_url' <"${context}")"

# First, print the infile header (created by GH action) up to the delimiter.
#   If no delimiter is present, infile was just (re)created.
# Then print our delimiter.
grep -B 999 -E '^----$' "${infile}" || { cat "${infile}"; echo "----"; }

# Build start / restart?
[[ ${stage_name} != packages_all_arches* ]] || exit 0

# Extract steps previously stored in HTML comment section, store, and re-emit as new comment metadata (hidden in HTML comment)
echo "<!--"
declare -a steps
declare -A results
while IFS=";" read -r step arch result ts_url; do
  # keep an ordered(-ish) list of steps.
  # This will contain duplicate steps (for arm64 and amd64 respectively); we'll filter later.
  steps+=( "$step" )
  results["${step}-${arch}"]="${result};${ts_url}"
  echo "STEP::${step};${arch};${result};${ts_url}"
done < <(sed -n 's/^STEP::\(.*\)$/\1/p' "${infile}")

# Extract architecture; append current step
step="${stage_name% (*}"
arch="${stage_name#* (}"; arch="${arch%)}"
steps+=( "$step" )
results["${step}-${arch}"]="${stage_result};[${stage_end_ts}](${stage_console})"
echo "STEP::${step};${arch};${stage_result};[${stage_end_ts}](${stage_console})"
echo "-->"

# Print steps result table for amd64 and arm64
echo
echo "| **Stage** | **AMD64** | **ARM64** |"
echo "|-----------|:---------:|:---------:|"

declare -A done_steps

for step in "${steps[@]}"; do

  [[ -z ${done_steps[${step}]:-} ]] || continue

  echo -n "| ${step} | "

  for a in "amd64" "arm64"; do
    res="${results[${step}-${a}]:-}"
    verdict="${res%;*}"
    ts_url="${res#*;}"

    res=""
    case "$verdict" in
      success) res="✅";;
      failure) res="❌";;
      "") ;;
      *)  res="🤷 (\"${verdict}\")";;
    esac

    # Merge result emoji and timestamp into the console link, make ts text small
    # ( [ts](link) ==> [emoji<sup><sub>ts</sub></sup>](link) )
    out="${ts_url/\[/\[${res}<sup><sub>}"
    out="${out/\]/</sub></sup>\]}"
    [[ -z "$res" ]] || echo -n "${out}"
    echo -n " | "
  done
  echo

  done_steps["${step}"]="done"
done
