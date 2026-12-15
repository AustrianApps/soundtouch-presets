#!/bin/sh
# Next semantic version and changelog from the Conventional Commits since the last version tag.
# Writes version.env (VERSION, VERSION_MINOR, VERSION_MAJOR) and CHANGES.md.
set -eu

last=$(git tag --merged HEAD --sort=-v:refname | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' | head -n 1 || true)
range=${last:+$last..}HEAD
subjects=$(git log --no-merges --format='%s' "$range")

if [ -z "$last" ]; then
  next=1.0.0
else
  major=${last%%.*}; rest=${last#*.}; minor=${rest%%.*}; patch=${rest#*.}
  if echo "$subjects" | grep -qE '^[a-z]+(\([^)]*\))?!:' || git log --format='%b' "$range" | grep -q '^BREAKING CHANGE'; then
    next=$((major + 1)).0.0
  elif echo "$subjects" | grep -qE '^feat(\([^)]*\))?:'; then
    next=$major.$((minor + 1)).0
  elif echo "$subjects" | grep -qE '^(fix|perf)(\([^)]*\))?:'; then
    next=$major.$minor.$((patch + 1))
  else
    echo "No feat, fix or breaking commits since $last: nothing to release." >&2
    exit 1
  fi
fi

section() {  # title, commit types
  lines=$(git log --no-merges --format='%s (%h)' "$range" | grep -E "^($2)(\([^)]*\))?: " | sed -E 's/^[a-z]+(\([^)]*\))?: /- /' || true)
  [ -z "$lines" ] || printf '### %s\n\n%s\n\n' "$1" "$lines"
}
{
  breaking=$(git log --no-merges --format='%s (%h)' "$range" | grep -E '^[a-z]+(\([^)]*\))?!: ' | sed -E 's/^[a-z]+(\([^)]*\))?!: /- /' || true)
  [ -z "$breaking" ] || printf '### Breaking changes\n\n%s\n\n' "$breaking"
  section "Features" 'feat'
  section "Fixes" 'fix|perf'
} > CHANGES.md
[ -n "$last" ] || echo "First release." > CHANGES.md

printf 'VERSION=%s\nVERSION_MINOR=%s\nVERSION_MAJOR=%s\n' "$next" "${next%.*}" "${next%%.*}" > version.env
echo "Last version: ${last:-none}, next version: $next"
cat CHANGES.md
