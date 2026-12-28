#!/usr/bin/env python3
"""Licence gate for config/model-catalog.json.

Rules:
  * A model marked `licence_verified: true` MUST carry a non-empty `licence` text
    (a bare flag with no recorded basis is a bogus verification -> FAIL).
  * Models with `licence_verified: false` are listed as warnings. They may be
    used in dev, but must not be approved for production (Model Registry
    `PATCH /v1/models/{id}/status`) until a person has read the model card.
  * `--strict` turns warnings into failures (use for release sign-off once the
    review in docs/licence-review.md is complete).

Exit code is non-zero on any FAIL (or on warnings with --strict).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / "config" / "model-catalog.json"


def check(catalog: dict, *, strict: bool) -> tuple[list[str], list[str]]:
    """Return (failures, warnings)."""
    failures: list[str] = []
    warnings: list[str] = []
    models = catalog.get("models")
    if not isinstance(models, list) or not models:
        return ["catalog has no 'models' list"], warnings
    for model in models:
        if not isinstance(model, dict):
            failures.append(f"catalog entry is not an object: {model!r}")
            continue
        name = model.get("name") or model.get("hf_repo") or "<unnamed>"
        verified = model.get("licence_verified")
        licence_text = (model.get("licence") or "").strip()
        if verified is True and not licence_text:
            failures.append(f"{name}: licence_verified=true but no licence text recorded")
        elif verified is not True:
            msg = f"{name}: licence NOT verified (dev use only until reviewed — see docs/licence-review.md)"
            (failures if strict else warnings).append(msg)
    return failures, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    parser.add_argument("--strict", action="store_true", help="fail on unverified licences too")
    args = parser.parse_args(argv)

    catalog = json.loads(Path(args.catalog).read_text())
    failures, warnings = check(catalog, strict=args.strict)
    for warning in warnings:
        print(f"WARNING: {warning}")
    for failure in failures:
        print(f"FAIL: {failure}")
    total = len(catalog.get("models") or [])
    verified = sum(1 for m in catalog.get("models") or [] if isinstance(m, dict) and m.get("licence_verified") is True)
    print(f"{verified}/{total} models licence-verified")
    if failures:
        print("Licence gate FAILED")
        return 1
    print("Licence gate passed" + (" (strict)" if args.strict else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
