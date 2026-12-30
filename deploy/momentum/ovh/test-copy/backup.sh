#!/usr/bin/env bash
# The test copy's own backup before each release: a consistent copy of its database, checked by opening it.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
mkdir -p backups
out=backups/deerflow-$(date -u +%Y%m%dT%H%M%SZ).db
python3 -I - engine/volumes/momobot-test_gateway-data/_data/data/deerflow.db "$out" <<'P'
import sqlite3, sys
source, out = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30), sqlite3.connect(sys.argv[2])
source.backup(out)
assert out.execute("pragma quick_check").fetchall() == [("ok",)]
print("PASS test backup,", out.execute("select count(*) from users").fetchone()[0], "user rows")
P
