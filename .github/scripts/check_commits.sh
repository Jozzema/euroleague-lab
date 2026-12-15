#!/bin/sh
# Commit hygiene for a public repository: every commit in the range must be authored and committed
# under a GitHub noreply address, and its message must carry no attribution trailers, session links
# or email addresses. Prints the commit and the rule broken, never the offending text itself (CI logs
# are public).
#   .github/scripts/check_commits.sh <rev-list range>     e.g. origin/main..HEAD
set -eu
bad=0
for c in $(git rev-list "$@"); do
    short=$(git rev-parse --short "$c")
    for role in author:ae committer:ce; do
        email=$(git log -1 --format="%${role#*:}" "$c")
        case "$email" in
            *@users.noreply.github.com | noreply@github.com) ;;
            *) echo "$short: ${role%%:*} email is not a GitHub noreply address"; bad=1 ;;
        esac
    done
    msg=$(git log -1 --format=%B "$c")
    if printf '%s\n' "$msg" | grep -q -i -E 'claude-session|claude\.ai/code|co-authored-by|generated with'; then
        echo "$short: attribution trailer or session link in the message"; bad=1
    fi
    if printf '%s\n' "$msg" | grep -q -E '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'; then
        echo "$short: email address in the message"; bad=1
    fi
done
[ "$bad" = 0 ] && echo "commit hygiene: ok ($(git rev-list --count "$@") commits)"
exit "$bad"
