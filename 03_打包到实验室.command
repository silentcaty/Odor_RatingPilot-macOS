#!/bin/bash
cd -P -- "$(dirname -- "$0")" || exit 1
exec /bin/bash macos/launch.sh package "$@"
