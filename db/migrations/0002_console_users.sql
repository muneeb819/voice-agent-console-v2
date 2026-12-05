-- MMA-VIE schema v2: Console dual-mode user accounts.
-- Password hashes use V1's exact scrypt encoding (scrypt$<salt_hex>$<64-byte_hash_hex>,
-- N=16384, r=8, p=1) so V1 accounts can be imported without password resets once V1 is connected.

CREATE TABLE console_users (
    id              TEXT PRIMARY KEY,
    email           TEXT NOT NULL,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL CHECK (password_hash ~ '^scrypt\$[0-9a-f]{32,128}\$[0-9a-f]{128}$'),
    role            TEXT NOT NULL DEFAULT 'operator' CHECK (role IN ('owner', 'admin', 'operator', 'qa', 'viewer')),
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    allowed_modes   TEXT[] NOT NULL DEFAULT '{v1,v2}' CHECK (allowed_modes <@ ARRAY['v1', 'v2']::text[]),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at   TIMESTAMPTZ
);

CREATE UNIQUE INDEX console_users_email_lower ON console_users (lower(email));
