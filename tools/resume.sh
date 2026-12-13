#!/usr/bin/env bash
# Rebuild a previous release candidate without using the original runner's disk.
set -euo pipefail
if [[ $# != 3 || ! "$1" =~ ^[0-9]+$ || ! "$2" =~ ^[0-9a-f]{40}$ || "$3" != /* ]]; then
  echo "Usage: bash tools/resume.sh RUN_ID FULL_SHA NEW_ABSOLUTE_PATH" >&2
  exit 2
fi
run=$1
sha=$2
out=$3
repo=heisenberg0020/pstack_codex
git merge-base --is-ancestor "$sha" HEAD
mkdir "$out"
metadata=$(gh api "repos/$repo/actions/runs/$run" --jq '[.head_sha, .path, .conclusion, .run_attempt] | @tsv')
if [[ "$metadata" != "$(printf '%s\t%s\tsuccess\t1' "$sha" .github/workflows/poteto.yml)" ]]; then
  echo "The requested run does not attest this commit" >&2
  exit 1
fi

gh run download "$run" -R "$repo" -n proof-1 -D "$out/incoming"
gh run download "$run" -R "$repo" -n "candidate-$sha-1" -D "$out/original"
unset GH_TOKEN GITHUB_TOKEN
git clone --quiet --no-local --no-checkout . "$out/repo"
git -C "$out/repo" checkout --quiet --detach "$sha"
"${PYTHON:-python3}" -IB "$out/repo/tools/relay.py" review --commit "$sha" \
  --from-dir "$out/incoming" --out "$out/rebuilt"
cmp "$out/original/review.json" "$out/rebuilt/candidate/review.json"
cmp "$out/original/SHA256SUMS" "$out/rebuilt/candidate/SHA256SUMS"
file="poteto-${sha:0:12}.tar.gz"
cmp "$out/original/$file" "$out/rebuilt/candidate/$file"
echo "PASS restored run $run at $sha. Candidate bytes and receipts match."
