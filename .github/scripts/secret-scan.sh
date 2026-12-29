#!/usr/bin/env bash
# Run Gitleaks with trusted policy and an isolated scan source.
set -euo pipefail

# Gitleaks and Git can include submitted filenames or configuration in errors.
exec 3>&2 >/dev/null 2>&1
snapshot=$(mktemp -d) || { printf '%s\n' 'Cannot prepare secret scan.' >&3; exit 1; }
failure='Cannot prepare secret scan.'
cleanup() {
  local status=$?
  rm -rf -- "$snapshot"
  if (( status != 0 )); then
    printf '%s\n' "$failure" >&3
  fi
}
trap cleanup EXIT

# This repository starts with zero fingerprint exceptions. Enforce that on
# every invocation, independent of the event or the age of the branch.
failure='The empty Gitleaks ignore baseline does not allow .gitleaksignore.'
test ! -e .gitleaksignore
test ! -L .gitleaksignore

failure='The approved Gitleaks configuration has changed.'
test -f .gitleaks.toml
test ! -L .gitleaks.toml
cp -- .gitleaks.toml "$snapshot/policy.toml"
printf '%s  %s\n' 'ecf8994caab52bafc96609f551bea181a0a55b89d71e5949ea15a38d20a054f0' "$snapshot/policy.toml" | shasum -a 256 --check --status

failure='Cannot prepare secret scan.'
mkdir "$snapshot/source"
touch "$snapshot/empty-ignore"
scan() {
  gitleaks "$@" --config "$snapshot/policy.toml" --gitleaks-ignore-path "$snapshot/empty-ignore" \
    --redact=100 --no-banner --no-color --exit-code 1 --ignore-gitleaks-allow
}

scan_git() {
  local git_dir index
  git_dir=$(git rev-parse --absolute-git-dir)
  index=$(git rev-parse --path-format=absolute --git-path index)
  failure='Gitleaks rejected the Git scan or could not complete it.'
  GIT_DIR="$git_dir" GIT_WORK_TREE="$snapshot/source" GIT_INDEX_FILE="$index" \
    scan git "$snapshot/source" "$@"
}

case "$1" in
  staged)
    scan_git --staged
    ;;
  tree)
    git checkout-index --all --ignore-skip-worktree-bits --prefix="$snapshot/source/"
    failure='The empty Gitleaks ignore baseline does not allow .gitleaksignore.'
    test ! -e "$snapshot/source/.gitleaksignore"
    test ! -L "$snapshot/source/.gitleaksignore"
    failure='Gitleaks rejected the tracked snapshot or could not complete the scan.'
    scan dir "$snapshot/source"
    ;;
  history)
    failure='Cannot resolve the commits for the secret scan.'
    tip=$(git rev-parse --verify "${HEAD_SHA:-HEAD}^{commit}")
    range="$tip"
    if [[ -n ${BASE_SHA:-} && $BASE_SHA != 0000000000000000000000000000000000000000 ]]; then
      base=$(git rev-parse --verify "$BASE_SHA^{commit}")
      range="$base..$tip"
    fi
    scan_git --log-opts="--full-history -m --no-ext-diff --no-textconv --text $range"
    ;;
  *)
    exit 2
    ;;
esac
