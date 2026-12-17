#!/usr/bin/env bash
# Create a new project bundle from templates/project.
#
#   scripts/new_project.sh <name>
#
# <name>: lower-case letters, digits and underscores (e.g. finance). It becomes the bundle
# name, the job <name>_daily, the folder projects/<name> and the prefix of its tables.
# The new project already has the platform's shape (shared job entrypoint, frozen DEV bronze,
# PROD bronze, DQ gate, metric views, failure email: the daily job comes from the shared
# factory platform_common.bundle); every place to fill in is marked TODO(new-project), and
# the shared test shared/tests/test_projects.py::test_scaffold_is_filled_in lists what is left.
# CI picks the project up automatically: changed_projects.py discovers projects/*/databricks.yml.
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }

[[ $# -eq 1 ]] || { sed -n '2,13p' "$0" >&2; exit 2; }
name="$1"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
template="$ROOT/templates/project"
target="$ROOT/projects/$name"

[[ "$name" =~ ^[a-z][a-z0-9_]{1,30}$ ]] || die "invalid name '$name' (a-z, 0-9, _; start with a letter)"
case "$name" in
  shared|scripts|templates|docs|platform_ops|governance) die "'$name' is reserved" ;;
esac
[[ -d "$template" ]] || die "template not found: templates/project"
[[ ! -e "$target" ]] || die "projects/$name already exists"

cp -R "$template" "$target"

# File names first (deepest paths first so parent renames do not break children) ...
find "$target" -depth -name '*__PROJECT__*' | while read -r path; do
  dir="$(dirname "$path")" base="$(basename "$path")"
  mv "$path" "$dir/${base//__PROJECT__/$name}"
done
# ... then contents.
find "$target" -type f | while read -r file; do
  if grep -q '__PROJECT__' "$file"; then
    sed -i.bak "s/__PROJECT__/$name/g" "$file" && rm -f "$file.bak"
  fi
done

if grep -rq '__PROJECT__' "$target"; then
  die "unreplaced __PROJECT__ tokens left in projects/$name"
fi

todo=$(grep -rl 'TODO(new-project)' "$target" | sed "s|$ROOT/||" || true)
cat <<MSG
created projects/$name

Next:
  1. Fill in the TODO(new-project) markers:
$(echo "$todo" | sed 's/^/       /')
  2. Source tables: add a migration and grants for the read-only login if the data is new
     (see docs/runbook.md, "Neon OLTP source").
  3. Gold columns named region or cogs* need ABAC column_tags (governance job).
  4. .venv/Scripts/python -m pytest shared/tests/test_projects.py projects/$name
  5. bash scripts/bundle.sh $name dev validate && bash scripts/bundle.sh $name dev deploy
  6. Open a pull request: CI deploys the project to DEV, merging deploys it to PROD.
MSG
