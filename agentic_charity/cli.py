import argparse
import getpass
import sys
from pathlib import Path

from sqlalchemy import select

from .app import build_context
from .config import Settings
from .core.db import User
from .core.security import hash_password


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agentic-charity")
    commands = parser.add_subparsers(dest="command", required=True)
    user = commands.add_parser("create-user", help="add a staff account")
    user.add_argument("username")
    user.add_argument("--role", choices=["reviewer", "approver"], default="reviewer")
    commands.add_parser("sync-peers", help="import and verify the registries in AGENTIC_CHARITY_PEERS")
    commands.add_parser("import-iati", help="import IATI 2.x activities for duplicate detection").add_argument("file", type=Path)
    commands.add_parser("anchor", help="anchor new ledger entries on the configured chain")
    commands.add_parser("demo", help="fill an empty instance with fictional data")
    args = parser.parse_args(argv)
    ctx = build_context(Settings.from_env())

    with ctx.sessions() as db:
        if args.command == "create-user":
            password = getpass.getpass("Password (12+ characters): ")
            if len(password) < 12:
                print("The password is too short", file=sys.stderr)
                return 1
            if db.scalar(select(User).where(User.username == args.username)):
                print("This user already exists", file=sys.stderr)
                return 1
            db.add(User(username=args.username, password_hash=hash_password(password), role=args.role))
            db.commit()
            print(f"Created {args.role} {args.username}")
        elif args.command == "sync-peers":
            from .modules.registry import service
            failed = 0
            for url in ctx.settings.peers:
                try:
                    count = service.import_feed(db, url, service.fetch_feed(url))
                    db.commit()
                    print(f"{url}: {count} projects")
                except Exception as exc:  # one broken peer must not stop the others
                    db.rollback()
                    failed += 1
                    print(f"{url}: {exc}", file=sys.stderr)
            return 1 if failed else 0
        elif args.command == "import-iati":
            from .modules.registry import service
            print(f"Imported {service.import_iati(db, args.file.read_bytes())} records")
            db.commit()
        elif args.command == "anchor":
            if ctx.settings.anchor != "eas":
                print("Set AGENTIC_CHARITY_ANCHOR=eas and the chain settings first", file=sys.stderr)
                return 1
            from .modules.registry.anchor import EASAnchor, anchor_pending
            print(f"Anchored {anchor_pending(db, EASAnchor(ctx.settings))} entries")
        elif args.command == "demo":
            from .demo import seed
            print(seed(ctx, db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
