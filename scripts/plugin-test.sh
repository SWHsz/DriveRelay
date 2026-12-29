#!/bin/sh
set -eu
codex_bin="${DRIVERELAY_CODEX:-codex}"
export CODEX_HOME="$(mktemp -d "$PWD/build/plugin-home.XXXXXX")"
"$codex_bin" plugin marketplace add "$PWD/dist/marketplace"
"$codex_bin" plugin add driverelay-worker@driverelay-local
"$codex_bin" plugin add driverelay-supervisor@driverelay-local
"$codex_bin" plugin remove driverelay-supervisor@driverelay-local
"$codex_bin" plugin remove driverelay-worker@driverelay-local
"$codex_bin" plugin marketplace remove driverelay-local
