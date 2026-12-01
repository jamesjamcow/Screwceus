"""`screwceus-admin`: manage personal access tokens directly in the database (local dev, support)."""

from __future__ import annotations

import argparse
import sys

from sqlmodel import Session

from .auth import issue_token, list_tokens, revoke_token
from .db import get_engine
from .models import iso


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screwceus-admin", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue-token", help="mint a PAT and print it once")
    issue.add_argument("--user-id", required=True)
    issue.add_argument("--org-id", required=True)
    issue.add_argument("--name", default="admin-cli")
    commands.add_parser("list-tokens", help="list every token (never the secret)")
    revoke = commands.add_parser("revoke-token", help="revoke a token by id")
    revoke.add_argument("id", type=int)
    args = parser.parse_args(argv)

    with Session(get_engine(), expire_on_commit=False) as session:
        if args.command == "issue-token":
            row, raw = issue_token(session, args.user_id, args.org_id, args.name)
            session.commit()
            print(f"issued token {row.id} for {args.user_id} in {args.org_id}", file=sys.stderr)
            print(raw)
        elif args.command == "list-tokens":
            print("id\tprefix\tuser_id\torganization_id\tname\tcreated_at\tlast_used_at\trevoked_at")
            for t in list_tokens(session):
                print("\t".join(str(v) for v in (t.id, t.prefix, t.user_id, t.organization_id, t.name,
                                                 iso(t.created_at), iso(t.last_used_at) or "-",
                                                 iso(t.revoked_at) or "-")))
        elif args.command == "revoke-token":
            if not revoke_token(session, args.id):
                print(f"no token {args.id}", file=sys.stderr)
                return 1
            print(f"revoked token {args.id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
