"""`kx` command-line tool for operators.

uv run kx generate-key [--fernet]   print a new random secret (KX_SECRET_KEY / KX_ENCRYPTION_KEY)
uv run kx check-db                  verify the database is reachable and the role is safe
uv run kx setup-token               print a fresh one-time code for the setup wizard
uv run kx ensure-storage            create the two private buckets if they're missing
uv run kx check-config              name any setting that is missing, blank or invalid
"""

import argparse
import secrets
import sys


def _generate_key(args: argparse.Namespace) -> int:
    if args.fernet:
        from app.core.secrets import generate_encryption_key

        print(generate_encryption_key())
    else:
        print(secrets.token_urlsafe(48))
    return 0


def _check_db(_: argparse.Namespace) -> int:
    from app.core.db import UnsafeDatabaseRole, check_database, get_engine, verify_database_role

    engine = get_engine()
    try:
        check_database(engine)
        verify_database_role(engine)
    except UnsafeDatabaseRole as exc:
        print(f"Unsafe database role: {exc}", file=sys.stderr)
        return 2
    print("Database reachable; application role is safe.")
    return 0


def _setup_token(_: argparse.Namespace) -> int:
    from app.core.db import session_scope
    from app.core.errors import Conflict
    from app.identity import service as identity

    try:
        with session_scope() as db:
            code = identity.issue_setup_token(db)
    except Conflict:
        print("Kxmeleon is already set up. Setup codes are no longer issued.", file=sys.stderr)
        return 1
    print(f"Setup code: {code}  (valid for {identity.SETUP_TOKEN_MINUTES} minutes; open /setup)")
    return 0


def _ensure_storage(args: argparse.Namespace) -> int:
    from app.files import storage

    if not storage.wait_for_buckets(args.wait):
        print(
            "Object storage isn't reachable. Check KX_S3_* and that the store is running.",
            file=sys.stderr,
        )
        return 1
    print("Buckets ready.")
    return 0


def _url_has_password(url: str | None) -> bool:
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    if not url:
        return False
    try:
        return bool(make_url(url).password)
    except ArgumentError:
        return False


def _check_config(_: argparse.Namespace) -> int:
    """Names every problem at once, without printing any value. Reads the environment
    directly, so one bad setting doesn't hide the others. In docker-compose.yml the
    database URLs are built from KX_APP_DB_PASSWORD and KX_MIGRATOR_DB_PASSWORD, and the
    S3 keys from MINIO_ROOT_USER and MINIO_ROOT_PASSWORD, so those are the names used."""
    import os

    from app.core.secrets import encryption_key_is_valid

    env = os.environ
    problems = []
    if len(env.get("KX_SECRET_KEY", "").strip()) < 32:
        problems.append("KX_SECRET_KEY is blank or shorter than 32 characters")
    if not encryption_key_is_valid(env.get("KX_ENCRYPTION_KEY", "")):
        problems.append("KX_ENCRYPTION_KEY is blank or not a Fernet key")
    if not _url_has_password(env.get("KX_DATABASE_URL")):
        problems.append("KX_APP_DB_PASSWORD is blank (the app's database password)")
    if "KX_MIGRATOR_DATABASE_URL" in env and not _url_has_password(env["KX_MIGRATOR_DATABASE_URL"]):
        problems.append("KX_MIGRATOR_DB_PASSWORD is blank (the migration role's password)")
    if not env.get("KX_S3_ACCESS_KEY", "").strip():
        problems.append("MINIO_ROOT_USER is blank (object storage access key)")
    if not env.get("KX_S3_SECRET_KEY", "").strip():
        problems.append("MINIO_ROOT_PASSWORD is blank (object storage secret key)")
    if problems:
        print("Set these in the deployment's environment variables:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print("Settings look complete.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kx", description="Kxmeleon ERP operator commands")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate-key", help="print a new random secret")
    gen.add_argument("--fernet", action="store_true", help="a key for KX_ENCRYPTION_KEY")
    gen.set_defaults(func=_generate_key)
    sub.add_parser("check-db", help="check database connectivity and role safety").set_defaults(
        func=_check_db
    )
    sub.add_parser("setup-token", help="issue a one-time setup code").set_defaults(
        func=_setup_token
    )
    store = sub.add_parser("ensure-storage", help="create the private buckets if missing")
    store.add_argument("--wait", type=int, default=60, help="seconds to wait for the store")
    store.set_defaults(func=_ensure_storage)
    sub.add_parser("check-config", help="name missing, blank or invalid settings").set_defaults(
        func=_check_config
    )
    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
