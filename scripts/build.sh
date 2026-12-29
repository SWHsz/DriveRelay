#!/bin/sh
set -eu
python scripts/schema.py
python -m pytest -q
python -m build --wheel --no-isolation
python scripts/plugins.py
python scripts/examples.py
python scripts/package.py
sha256sum -c dist/SHA256SUMS
sha256sum -c dist/archive.sha256
sh scripts/clean-install.sh
