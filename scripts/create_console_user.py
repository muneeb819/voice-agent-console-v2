"""Create or update a Console user in PostgreSQL (schema v2, console_users).

Password hashing matches V1's src/user-store.ts and console/src/lib/password.ts byte for byte:
  scrypt$<16-byte salt hex>$<64-byte derived key hex>  (N=16384, r=8, p=1)

Usage (password prompted or piped via --password-stdin; never passed as an argv value):
  MMAVIE_DATABASE_URL=postgresql://... python scripts/create_console_user.py \
      --email admin@example.com --name "Admin" --role owner --modes v1,v2
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import re
import sys
import uuid

MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 200
ROLES = ("owner", "admin", "operator", "qa", "viewer")
EMAIL_RX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def hash_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"password must be {MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters")
    salt = os.urandom(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1,
                             maxmem=64 * 1024 * 1024, dklen=64)
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt, expected = bytes.fromhex(parts[1]), bytes.fromhex(parts[2])
    except ValueError:
        return False
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1,
                             maxmem=64 * 1024 * 1024, dklen=len(expected))
    return hmac.compare_digest(derived, expected)


def parse_modes(raw: str) -> list[str]:
    modes = [m.strip() for m in raw.split(",") if m.strip()]
    if not modes or any(m not in ("v1", "v2") for m in modes):
        raise ValueError("--modes must be a non-empty subset of v1,v2")
    return sorted(set(modes))


def upsert_user(database_url: str, *, email: str, full_name: str, role: str,
                modes: list[str], password: str) -> str:
    import psycopg

    email = email.strip().lower()
    if not EMAIL_RX.match(email) or len(email) > 254:
        raise ValueError("valid email address is required")
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    if not full_name.strip() or len(full_name) > 80:
        raise ValueError("full name must be 1-80 characters")
    pw_hash = hash_password(password)
    user_id = "usr_" + uuid.uuid4().hex[:24]
    with psycopg.connect(database_url) as conn:
        cur = conn.execute(
            "INSERT INTO console_users (id, email, full_name, password_hash, role, allowed_modes) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (lower(email)) DO UPDATE SET "
            "full_name = EXCLUDED.full_name, password_hash = EXCLUDED.password_hash, "
            "role = EXCLUDED.role, allowed_modes = EXCLUDED.allowed_modes, active = TRUE "
            "RETURNING id",
            (user_id, email, full_name.strip(), pw_hash, role, modes),
        )
        saved_id = cur.fetchone()[0]
        conn.execute(
            "INSERT INTO audit_log (actor, action, target, detail) VALUES "
            "('console-admin', 'console_user.upsert', %s, %s)",
            (saved_id, psycopg.types.json.Jsonb({"email": email, "role": role, "allowed_modes": modes})),
        )
        conn.commit()
    return saved_id


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--email", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--role", default="operator", choices=ROLES)
    ap.add_argument("--modes", default="v1,v2", help="comma-separated subset of v1,v2")
    ap.add_argument("--password-stdin", action="store_true", help="read password from stdin instead of prompting")
    args = ap.parse_args(argv)
    url = os.environ.get("MMAVIE_DATABASE_URL", "")
    if not url:
        print("MMAVIE_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        if args.password_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = getpass.getpass("New password (15-200 chars): ")
            if password != getpass.getpass("Confirm password: "):
                print("passwords do not match", file=sys.stderr)
                return 2
        uid = upsert_user(url, email=args.email, full_name=args.name, role=args.role,
                          modes=parse_modes(args.modes), password=password)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"saved console user {args.email.strip().lower()} (id={uid})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
