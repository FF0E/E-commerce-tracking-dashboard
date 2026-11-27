#!/usr/bin/env bash
# Build a release tag into a fresh database, run every test suite against that build from the same
# tagged checkout, and save the output as docs/evidence/test-results.txt.
#
#   set -a; source build/config.env; set +a
#   bash tests/verify_release.sh v2.0.0 verify_v200
#
# The database name must be new. Passwords come from the environment or hidden prompts, as for the build.
set -uo pipefail
tag=${1:?usage: tests/verify_release.sh <release tag> <new database name>}
db=${2:?usage: tests/verify_release.sh <release tag> <new database name>}
repo=$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel) || exit 1
commit=$(git -C "$repo" rev-parse --verify --quiet "refs/tags/$tag^{commit}") || { echo "No tag $tag in $repo"; exit 1; }
origin=$(git -C "$repo" remote get-url origin 2>/dev/null || echo "https://github.com/owner/E-commerce-tracking-dashboard.git")
owner=$(basename "$(dirname "${origin%.git}")" | sed 's/.*://'); name=$(basename "${origin%.git}")
checkout=$(mktemp -d)/release
git -C "$repo" worktree add --quiet --detach "$checkout" "$tag" || exit 1
trap 'git -C "$repo" worktree remove --force "$checkout"' EXIT
out="$repo/docs/evidence/test-results.txt"
cd "$checkout"
{
  echo "Verification of release tag $tag (commit $commit), $(date -u '+%Y-%m-%d %H:%M UTC')"
  echo "Python $(python3 -c 'import platform; print(platform.python_version())'), DuckDB $(python3 -c 'import duckdb; print(duckdb.__version__)')"
  echo
  echo "== bash build/build_database.sh $owner $name $tag $db --source . =="
  bash build/build_database.sh "$owner" "$name" "$tag" "$db" --source . 2>&1 | sed -E 's/^[0-9T:.+-]+ \| //'
  for suite in test_database test_app test_warehouse; do
    echo
    echo "== python3 tests/$suite.py --disposable-db $db =="
    python3 "tests/$suite.py" --disposable-db "$db" 2>&1
    echo "(exit status $?)"
  done
  echo
  echo "== python3 tests/test_build.py --source . --tag $tag --disposable-db $db =="
  python3 tests/test_build.py --source . --tag "$tag" --disposable-db "$db" 2>&1
  echo "(exit status $?)"
} | tee "$out"
echo "Saved $out"
