#!/bin/sh
#
# release.sh VERSION  -- promote the dev branch to a public release on main.
#
# Run it WITHOUT making it executable (no chmod needed). It asks for the
# version number, so you never edit this file:
#
#     sh release.sh            # prompts: Release version (e.g. 1.2):
#     sh release.sh 1.2        # or pass it directly (no prompt)
#
# The CI (.github/workflows/build.yml) fires on a push to main: if __version__
# in k3panel.py has no matching vX.Y[.Z] tag yet, it builds the installers and
# auto-creates tag vVERSION + a GitHub Release. So all this does is get the
# right __version__ onto main via a fast-forward.
#
# Guard rails (it refuses rather than guess): run on the dev branch, after you
# have finalized the CHANGELOG; origin/main must be fast-forwardable from dev;
# tag vVERSION must not already exist.
#
set -eu

VERSION="${1:-}"
if [ -z "$VERSION" ]; then
  printf 'Release version (e.g. 1.2): '
  read -r VERSION
fi
if [ -z "$VERSION" ]; then
  echo "error: no version given" >&2; exit 2
fi
# MAJOR.MINOR[.PATCH][rcN]
if ! printf '%s\n' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+(\.[0-9]+)?(rc[0-9]+)?$'; then
  echo "error: '$VERSION' is not a MAJOR.MINOR[.PATCH][rcN] version" >&2; exit 2
fi

cd "$(git rev-parse --show-toplevel)"

branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "dev" ] || { echo "error: on '$branch', expected dev" >&2; exit 1; }

echo ">> fetching origin"
git fetch origin --tags -q

if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null 2>&1 \
   || git ls-remote --exit-code --tags origin "refs/tags/v$VERSION" >/dev/null 2>&1; then
  echo "error: tag v$VERSION already exists -- bump the version" >&2; exit 1
fi

# Stamp the version into the single source of truth.
if ! grep -Eq "^__version__ *= *'$VERSION'$" k3panel.py; then
  echo ">> setting __version__ = '$VERSION'"
  perl -i -pe "s/^(__version__\s*=\s*).*/\1'$VERSION'/" k3panel.py
fi
grep -nE "^__version__" k3panel.py

# Date-stamp this version's CHANGELOG heading: "## [VERSION] - Unreleased"
# becomes "## [VERSION] - YYYY-MM-DD" so released entries self-date. No-op if
# the heading is absent or already dated. (-i.bak works on both BSD/macOS and
# GNU sed.)
today="$(date +%Y-%m-%d)"
if grep -q "^## \[$VERSION\] - Unreleased\$" CHANGELOG.md 2>/dev/null; then
  echo ">> dating CHANGELOG [$VERSION] -> $today"
  sed -i.bak "s/^## \[$VERSION\] - Unreleased\$/## [$VERSION] - $today/" CHANGELOG.md
  rm -f CHANGELOG.md.bak
fi

# Commit whatever is pending (version bump + your CHANGELOG edits + code).
if [ -n "$(git status --porcelain)" ]; then
  echo ">> committing release on dev"
  git add -A
  git commit -m "Release $VERSION"
else
  echo ">> working tree clean; nothing new to commit on dev"
fi

echo ">> pushing dev"
git push origin dev

# main must be reachable by fast-forward from dev: no commits on main that
# aren't already on dev.
git fetch origin -q
main_only="$(git rev-list --count origin/main --not dev)"
if [ "$main_only" != "0" ]; then
  echo "error: main has $main_only commit(s) not on dev -- branches diverged." >&2
  echo "       Reconcile first (git merge origin/main, on dev) then re-run." >&2
  exit 1
fi

echo ">> fast-forwarding main to dev and pushing (this triggers the build/release)"
git checkout main
git merge --ff-only dev
git push origin main
git checkout dev

echo
echo ">> done. Watch the build with:  gh run watch"
echo ">> the release will appear at:  https://github.com/cwpowell/k3panel/releases/tag/v$VERSION"
