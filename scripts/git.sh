#!/usr/bin/env sh
set -eu

exec git --git-dir=.repo/git --work-tree=. "$@"
