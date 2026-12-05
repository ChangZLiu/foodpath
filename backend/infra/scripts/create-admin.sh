#!/usr/bin/env bash
# Create (or promote) an administrator: same as create-user.sh with --admin.
exec "$(dirname "$0")/create-user.sh" "${1:?usage: create-admin.sh you@example.com}" --admin
