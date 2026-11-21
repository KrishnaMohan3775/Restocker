"""RESTOCKER synthetic data generator (entry point).

Usage (repository root):
    backend/.venv/Scripts/python.exe -I synthetic/generate.py [--database restocker_synthetic]
        [--seed 20241101] [--start-date 2024-11-01] [--days 730] [--scale 1.0]
        [--products 1,2,3] [--ngos 20]

Behaviour:
* Database absent           -> create it, build schema, simulate, validate.
* Database owned by this
  generator, COMPLETE, same
  configuration             -> nothing to do (no duplicate records).
* Anything else             -> refuse. The generator never resets, truncates
                               or deletes; choose a new --database name.
"""

import argparse
import json
import sys
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catalog import META_DDL, build_schema, load_products, prepare_master_data  # noqa: E402
from config import DEFAULT_DATABASE, GENERATOR, GENERATOR_VERSION, SimConfig  # noqa: E402
from db import (SafetyError, SynDB, check_name, create_owned_database, database_exists,  # noqa: E402
                operational_fingerprint)
from outcomes import build_outcomes  # noqa: E402
from provenance import SOURCE_FILES, source_fingerprint  # noqa: E402
from simulate import Simulator  # noqa: E402
from validate import content_hash, record_counts, run_checks  # noqa: E402


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def ownership(name, cfg):
    """('absent'|'complete'|reason) for an existing database name."""
    if not database_exists(name):
        return "absent"
    db = SynDB(name)
    try:
        has_meta = db.q("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                        "AND TABLE_NAME = 'synthetic_generation_meta'")[0][0]
        if not has_meta:
            return f"{name} exists but is not owned by {GENERATOR}"
        row = db.q("SELECT generator, config_hash, status FROM synthetic_generation_meta WHERE meta_id = 1")
        if not row or row[0][0] != GENERATOR:
            return f"{name} exists but is not owned by {GENERATOR}"
        if row[0][2] != "COMPLETE":
            return f"{name} holds an incomplete generation (status {row[0][2]}); use a new --database name"
        if row[0][1] != cfg.config_hash():
            return f"{name} was generated with a different configuration; use a new --database name"
        return "complete"
    finally:
        db.close()


def generate(name, cfg, log=print):
    check_name(name)
    state = ownership(name, cfg)
    if state == "complete":
        log(f"{name}: already generated with this configuration; nothing to do.")
        return {"status": "UNCHANGED"}
    if state != "absent":
        raise SafetyError(state)

    fingerprint_before = operational_fingerprint()
    source_start = source_fingerprint()          # exact code + SQL used for this run
    end_date = cfg.start_date + timedelta(days=cfg.days - 1)
    # Database + ownership marker (status RUNNING) are created together under a
    # named lock, before any schema object (fixes unmarked DBs after a failed build).
    create_owned_database(
        name, META_DDL,
        """INSERT INTO `{db}`.synthetic_generation_meta
           (meta_id, generator, generator_version, config_json, config_hash, seed, start_date, end_date,
            days, status, started_at_utc, operational_fingerprint_before, source_fingerprint, source_files)
           VALUES (1, %s, %s, %s, %s, %s, %s, %s, %s, 'RUNNING', %s, %s, %s, %s)""",
        (GENERATOR, GENERATOR_VERSION, json.dumps(cfg.as_dict(), sort_keys=True), cfg.config_hash(),
         cfg.seed, cfg.start_date, end_date, cfg.days, utcnow(), fingerprint_before["digest"],
         source_start, json.dumps(sorted(SOURCE_FILES))))
    db = SynDB(name)
    try:
        log(f"{name}: building schema")
        build_schema(db)
        prepare_master_data(db, cfg)
        products = load_products(db, cfg)
        log(f"{name}: simulating {cfg.days} days from {cfg.start_date} for {len(products)} products")
        stats = Simulator(db, cfg, products, log=log).run()
        build_outcomes(db, end_date)
        fingerprint_after = operational_fingerprint()
        source_end = source_fingerprint()
        db.q("UPDATE synthetic_generation_meta SET operational_fingerprint_after = %s, source_fingerprint_end = %s "
             "WHERE meta_id = 1", (fingerprint_after["digest"], source_end))
        if source_end != source_start:
            raise RuntimeError("generator source files changed during the run; provenance is ambiguous")
        checks = run_checks(db)
        counts = record_counts(db)
        counts["simulator"] = stats
        digest = content_hash(db)
        status = "COMPLETE" if all(c["passed"] for c in checks) else "INVALID"
        db.q("""UPDATE synthetic_generation_meta SET status = %s, finished_at_utc = %s, record_counts = %s,
                validation = %s, content_hash = %s WHERE meta_id = 1""",
             (status, utcnow(), json.dumps(counts, sort_keys=True), json.dumps(checks), digest))
        return {"status": status, "counts": counts, "checks": checks, "content_hash": digest,
                "source_fingerprint": source_start}
    except Exception as error:
        # Record the failure, but never let a secondary error hide the original one.
        try:
            db.clock_reset()
            db.q("UPDATE synthetic_generation_meta SET status = 'FAILED', finished_at_utc = %s, error = %s "
                 "WHERE meta_id = 1", (utcnow(), f"{type(error).__name__}: {error}"[:2000]))
        except Exception as secondary:  # noqa: BLE001
            log(f"{name}: could not record FAILED status ({type(secondary).__name__}); "
                f"original error follows")
        raise
    finally:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Generate the RESTOCKER synthetic dataset")
    defaults = SimConfig()
    parser.add_argument("--database", default=DEFAULT_DATABASE)
    parser.add_argument("--seed", type=int, default=defaults.seed)
    parser.add_argument("--start-date", type=date.fromisoformat, default=defaults.start_date)
    parser.add_argument("--days", type=int, default=defaults.days)
    parser.add_argument("--scale", type=float, default=defaults.scale)
    parser.add_argument("--products", default=None, help="comma-separated product ids (default: all 30)")
    parser.add_argument("--ngos", type=int, default=defaults.ngo_count)
    args = parser.parse_args(argv)
    products = tuple(int(x) for x in args.products.split(",")) if args.products else defaults.product_ids
    cfg = SimConfig(seed=args.seed, start_date=args.start_date, days=args.days, scale=args.scale,
                    product_ids=products, ngo_count=args.ngos)
    return args.database, cfg


def main():
    name, cfg = parse_args()
    try:
        result = generate(name, cfg)
    except SafetyError as error:
        print(f"REFUSED: {error}")
        sys.exit(2)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    if result["status"] == "UNCHANGED":
        return
    for c in result["checks"]:
        print(f"  {c['status']:<7} [{c['kind']:<11}] {c['check']}" + (f"  ({c['violations']})" if c["status"] == "FAIL" else ""))
    print(json.dumps(result["counts"], indent=1, sort_keys=True))
    print(f"content_hash: {result['content_hash']}")
    print(f"source_fingerprint: {result['source_fingerprint']}")
    print(f"STATUS: {result['status']}")
    sys.exit(0 if result["status"] == "COMPLETE" else 1)


if __name__ == "__main__":
    main()
