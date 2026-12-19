#!/usr/bin/env python3
"""Offline maintenance commands for the QuantForge SQLite database."""

from __future__ import annotations

import argparse
import json
import sys

from quantforge.data.storage import db_cache


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    backup = commands.add_parser("backup", help="create and verify an online backup")
    backup.add_argument("destination")

    verify = commands.add_parser("verify", help="verify a backup and its checksum")
    verify.add_argument("source")
    verify.add_argument("--sha256")

    restore = commands.add_parser("restore", help="restore a verified backup offline")
    restore.add_argument("source")
    restore.add_argument("--target")
    restore.add_argument("--sha256")
    restore.add_argument(
        "--offline-confirmed", action="store_true",
        help="assert that every QuantForge process using the target DB is stopped",
    )

    args = parser.parse_args()
    try:
        if args.command == "backup":
            result = db_cache.backup_database(args.destination)
        elif args.command == "verify":
            result = db_cache.verify_database_backup(
                args.source, expected_sha256=args.sha256,
            )
        else:
            result = db_cache.restore_database_backup(
                args.source, args.target,
                expected_sha256=args.sha256,
                offline_confirmed=args.offline_confirmed,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
