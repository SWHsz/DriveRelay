#!/bin/sh
set -eu
here="$PWD"
tmp="$(mktemp -d)"
python3 -m zipfile -e "$here/dist/r02-rc3/DriveRelay-1.0.1rc3.zip" "$tmp"
cd "$tmp/DriveRelay"
sha256sum -c dist/r02-rc3/SHA256SUMS >/dev/null
python3 -m venv "$tmp/test"
export PATH="$tmp/test/bin:$PATH"
export DRIVERELAY_HOME="$tmp/state"
install_wheel() {
  python -m pip install --disable-pip-version-check --no-index --find-links=dist/r02-rc3/offline dist/r02-rc3/driverelay-1.0.1rc3-py3-none-any.whl
}
install_wheel
cd "$tmp"
driverelay doctor --offline
driverelay demo --profile research --offline
driverelay demo --profile software --offline
python -c 'import os;from pathlib import Path;from driverelay.demo import fixture,submit;r=fixture(Path(os.environ["DRIVERELAY_HOME"]));submit(r)'
driverelay verify --project relay --sequence 1 > before.json
python -m pip uninstall -y driverelay
test ! -e "$tmp/test/bin/driverelay"
cd "$tmp/DriveRelay"
install_wheel
cd "$tmp"
driverelay verify --project relay --sequence 1 > after.json
cmp before.json after.json
driverelay reconcile --project relay --dry-run > reconcile.json
python -c 'import json;d=json.load(open("reconcile.json"));assert d["local"]["sequence"]==1 and d["local"]["phase"]=="PARTIAL"'
python -m pip uninstall -y driverelay
echo "Clean install, demos, uninstall, reinstall and same source verified."
