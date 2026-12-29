#!/bin/sh
set -eu
python scripts/schema.py
python -m pytest -q
mkdir -p dist/r02-rc3/offline
if test -d dist/offline; then cp dist/offline/*.whl dist/r02-rc3/offline/; fi
python -m build --wheel --no-isolation --outdir dist/r02-rc3
python scripts/plugins.py
python scripts/examples.py
python scripts/package.py
sha256sum -c dist/r02-rc3/SHA256SUMS
sha256sum -c dist/r02-rc3/archive.sha256
sh scripts/clean-install.sh
