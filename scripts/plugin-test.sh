#!/bin/sh
set -eu
codex_bin="${DRIVERELAY_CODEX:-codex}"
mkdir -p build
export CODEX_HOME="$(mktemp -d "$PWD/build/plugin-home.XXXXXX")"
"$codex_bin" plugin marketplace add "$PWD/dist/r02-rc3/marketplace"
"$codex_bin" plugin add driverelay-worker@driverelay-local
"$codex_bin" plugin add driverelay-supervisor@driverelay-local
"$codex_bin" plugin remove driverelay-supervisor@driverelay-local
"$codex_bin" plugin remove driverelay-worker@driverelay-local
"$codex_bin" plugin marketplace remove driverelay-local
