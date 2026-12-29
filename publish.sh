#!/usr/bin/env bash
# publish.sh check    stop unless this checkout is the newest commit of the log's default branch
# publish.sh commit   the same check, then commit and push the two generated files
set -euo pipefail

stop() { printf '%s\n' "$*" >&2; exit 1; }
lookup_failed() {
  stop "Could not verify origin's default head. No refresh was published; check origin and start a fresh run."
}

git rev-parse --git-dir >/dev/null ||
  stop "There is no checkout to publish from. Add actions/checkout before FixLog in the workflow."
branch=${FIXLOG_DEFAULT_BRANCH:-}
expected="refs/heads/$branch"
[[ -n "$branch" && "$GITHUB_REF" == "$expected" ]] ||
  stop "Refusing refresh: $GITHUB_REF is not the exact default branch $expected."

checkout=$(git rev-parse --verify HEAD 2>/dev/null) || lookup_failed
advertised=$(git ls-remote --symref --exit-code origin HEAD 2>/dev/null) || lookup_failed
remote_ref=
remote_sha=
while IFS=$'\t' read -r value target; do
  [[ "$target" == HEAD ]] || continue
  if [[ "$value" == "ref: refs/heads/"* && -z "$remote_ref" ]]; then
    remote_ref=${value#ref: }
  elif [[ "$value" =~ ^[0-9a-f]{40}$ && -z "$remote_sha" ]]; then
    remote_sha=$value
  else
    lookup_failed
  fi
done <<< "$advertised"
[[ -n "$remote_sha" ]] && git check-ref-format "$remote_ref" || lookup_failed
if [[ "$remote_ref" != "$expected" || "$remote_sha" != "$checkout" ]]; then
  printf 'Stale refresh: checkout %s (%s); origin default head %s (%s).\n' \
    "$checkout" "$expected" "$remote_sha" "$remote_ref" >&2
  stop "Use Actions > Refresh public fix history > Run workflow on the current default branch. Do not rerun the old event."
fi
[[ "${1:-}" == commit ]] || exit 0

git add -- README.md data/records.json
if git diff --cached --quiet; then
  echo "No generated changes to publish."
  exit 0
fi
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git commit -m "Refresh public fix history" -m "${FIXLOG_SUMMARY:-}"
if ! answer=$(git push origin "HEAD:$expected" 2>&1); then
  printf '%s\n' "$answer" >&2
  case "$answer" in
    *"error: 403"* | *"could not read Username"*)
      stop "This workflow may not write to the repository. Give it 'permissions: contents: write', and let actions/checkout keep its credentials." ;;
  esac
  stop "Publication was not confirmed; the answer above says why. If the branch advanced, use Run workflow on the current default branch."
fi
printf '%s\n' "$answer"
