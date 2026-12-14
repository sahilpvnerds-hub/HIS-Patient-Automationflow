"""Approve an intended API change by regenerating tests/snapshots/api_contract.json.

    python scripts/update_api_contract.py          # show the changes and write the snapshot
    python scripts/update_api_contract.py --check  # only show the changes; exit 1 if any

Commit the updated snapshot with the code change, so reviewers see exactly which fields,
required flags, enum values or endpoints changed. Breaking changes (a new required field,
a removed field or value) usually also need the Postman collection and clients updated.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="do not write the snapshot")
    args = parser.parse_args()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
    import django

    django.setup()
    from tests.contract import SNAPSHOT_PATH, build_contract, describe_changes, write_snapshot

    current = build_contract()
    if SNAPSHOT_PATH.exists():
        from tests.contract import load_snapshot

        changes = describe_changes(load_snapshot(), current)
    else:
        changes = ["(no snapshot yet - creating it)"]
    if not changes:
        print("API contract unchanged.")
        return 0
    print("API contract changes:\n  " + "\n  ".join(changes))
    if args.check:
        return 1
    write_snapshot(current)
    print(f"\nSnapshot written: {SNAPSHOT_PATH.relative_to(ROOT)} - commit it with your change.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
