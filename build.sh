#!/usr/bin/env bash
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# There is one supported build path: an installer-only ISO. The installed
# desktop is deployed by the installer from its offline package repository.
exec bash "$SCRIPT_DIR/build-installer.sh" "$@"
