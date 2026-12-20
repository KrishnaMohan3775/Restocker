"""Build the isolated demo MySQL database from a COMPLETE synthetic source (read-only).

Usage (repository root, backend virtualenv):
    backend/.venv/Scripts/python.exe -I demo/build_demo_db.py [--target restocker_demo] [--source restocker_synthetic_v2]

* The source (restocker_synthetic*) is only read. The target must NOT exist (never dropped
  or overwritten) and must be restocker_demo or restocker_test_demo_*.
* Tables are created from the source's own SHOW CREATE TABLE (primary keys, indexes, foreign
  keys, CHECK constraints, AUTO_INCREMENT) and filled with INSERT ... SELECT, all rows,
  unchanged (historical timestamps preserved). Triggers are created only AFTER the copy, so
  copying historical sales does not fire the stock triggers.
* Views, procedures, triggers and the event are recreated from the source definitions
  (database-qualified names re-pointed to the target, original sql_mode kept, DEFINER = the
  connecting user). The event keeps its source state (DISABLED).
* A table demo_provenance records the source, its generator content hash and per-table
  row counts. It is written LAST, after verification: a database without it is an
  incomplete build (the backend demo profile refuses to start on it). Verification compares counts, CHECKSUM TABLE and object definitions with the
  source and checks every foreign key.
Credentials come from MYSQL_URL (environment or backend/.env); never printed.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pymysql
from dotenv import dotenv_values
from sqlalchemy.engine.url import make_url

REPO = Path(__file__).resolve().parents[1]
TARGET_RE = re.compile(r"(restocker_demo|restocker_test_demo_[a-z0-9_]+)")
SOURCE_RE = re.compile(r"restocker_synthetic[a-z0-9_]*")
BUILDER_VERSION = "demo-builder-1.0.0"


class Stop(Exception):
    pass


def connect():
    url = os.environ.get("MYSQL_URL") or dotenv_values(REPO / "backend" / ".env").get("MYSQL_URL")
    if not url:
        raise Stop("MYSQL_URL is not configured")
    u = make_url(url)
    return pymysql.connect(host=u.host or "localhost", port=u.port or 3306, user=u.username,
                           password=u.password or "", charset="utf8mb4", autocommit=True)


def q(cur, sql, *args):
    cur.execute(sql, args or None)
    return cur.fetchall() if cur.description else cur.rowcount


def requalify(sql, source, target):
    return sql.replace(f"`{source}`.", f"`{target}`.")


def strip_definer(sql):
    return re.sub(r"DEFINER=`[^`]*`@`[^`]*`\s*", "", sql, count=1)


def objects(cur, db):
    """Normalised definitions of views, routines, triggers, events (for comparison)."""
    out = {}
    for (name,) in q(cur, "SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s", db):
        out[f"view:{name}"] = q(cur, "SELECT VIEW_DEFINITION FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                                db, name)[0][0].replace(f"`{db}`.", "")
    for name, kind in q(cur, "SELECT ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s", db):
        out[f"{kind.lower()}:{name}"] = q(cur, "SELECT ROUTINE_DEFINITION, SQL_MODE FROM information_schema.ROUTINES "
                                              "WHERE ROUTINE_SCHEMA=%s AND ROUTINE_NAME=%s", db, name)[0]
    for row in q(cur, "SELECT TRIGGER_NAME, EVENT_MANIPULATION, EVENT_OBJECT_TABLE, ACTION_TIMING, ACTION_STATEMENT, SQL_MODE "
                      "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s", db):
        out[f"trigger:{row[0]}"] = row[1:]
    for row in q(cur, "SELECT EVENT_NAME, EVENT_DEFINITION, INTERVAL_VALUE, INTERVAL_FIELD, STATUS FROM information_schema.EVENTS "
                      "WHERE EVENT_SCHEMA=%s", db):
        out[f"event:{row[0]}"] = row[1:]
    return out


def base_tables(cur, db):
    return [r[0] for r in q(cur, "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s "
                                 "AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", db)]


def checksums(cur, db, tables):
    return {t: (q(cur, f"SELECT COUNT(*) FROM `{db}`.`{t}`")[0][0], q(cur, f"CHECKSUM TABLE `{db}`.`{t}` EXTENDED")[0][1])
            for t in tables}


def content_hash(cur, db, table):
    cols = [r[0] for r in q(cur, "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                                 "ORDER BY ORDINAL_POSITION", db, table)]
    pk = [r[0] for r in q(cur, "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND "
                               "TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", db, table)] or cols
    digest = hashlib.sha256()
    cur.execute(f"SELECT {', '.join(f'`{c}`' for c in cols)} FROM `{db}`.`{table}` ORDER BY {', '.join(f'`{c}`' for c in pk)}")
    while True:
        rows = cur.fetchmany(10000)
        if not rows:
            return digest.hexdigest()
        for row in rows:
            digest.update(repr(row).encode())


def build(source, target, log=print):
    if not TARGET_RE.fullmatch(target):
        raise Stop(f"refusing target {target!r} (must be restocker_demo or restocker_test_demo_*)")
    if not SOURCE_RE.fullmatch(source) or source == target:
        raise Stop(f"refusing source {source!r}")
    conn = connect()
    cur = conn.cursor()
    try:
        if q(cur, "SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", target):
            raise Stop(f"{target} already exists; it is never dropped or overwritten")
        meta = q(cur, f"SELECT status, generator, generator_version, seed, start_date, end_date, content_hash "
                      f"FROM `{source}`.synthetic_generation_meta")
        if not meta or meta[0][0] != "COMPLETE":
            raise Stop(f"{source} is not a COMPLETE generator database")
        charset, collation = q(cur, "SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA "
                                    "WHERE SCHEMA_NAME=%s", source)[0]
        tables = base_tables(cur, source)
        src_before = checksums(cur, source, tables)

        q(cur, f"CREATE DATABASE `{target}` CHARACTER SET {charset} COLLATE {collation}")
        q(cur, f"USE `{target}`")
        q(cur, "SET SESSION FOREIGN_KEY_CHECKS = 0")
        for t in tables:                                             # 1. tables (definitions from the source)
            q(cur, q(cur, f"SHOW CREATE TABLE `{source}`.`{t}`")[0][1])
        for t in tables:                                             # 2. data, unchanged, before any trigger exists
            cols = [r[0] for r in q(cur, "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND "
                                         "TABLE_NAME=%s AND COALESCE(GENERATION_EXPRESSION, '') = '' ORDER BY ORDINAL_POSITION",
                                     source, t)]   # skip only VIRTUAL/STORED generated columns (not DEFAULT_GENERATED)
            col_sql = ", ".join(f"`{c}`" for c in cols)
            q(cur, f"INSERT INTO `{target}`.`{t}` ({col_sql}) SELECT {col_sql} FROM `{source}`.`{t}`")
        q(cur, "SET SESSION FOREIGN_KEY_CHECKS = 1")
        log(f"copied {len(tables)} tables")

        pending = [r[0] for r in q(cur, "SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s ORDER BY 1", source)]
        while pending:                                               # views may depend on other views
            deferred = []
            for name in pending:
                ddl = q(cur, f"SHOW CREATE VIEW `{source}`.`{name}`")[0][1]
                try:
                    q(cur, requalify(strip_definer(ddl), source, target))
                except pymysql.err.ProgrammingError as error:
                    if error.args[0] != 1146:                        # missing referenced view: retry later
                        raise
                    deferred.append(name)
            if len(deferred) == len(pending):
                raise Stop(f"cannot resolve view dependencies: {deferred}")
            pending = deferred
        routines = q(cur, "SELECT ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s ORDER BY 1", source)
        for name, kind in routines:
            row = q(cur, f"SHOW CREATE {kind} `{source}`.`{name}`")[0]
            q(cur, "SET SESSION sql_mode = %s", row[1])
            q(cur, requalify(strip_definer(row[2]), source, target))
        triggers = q(cur, "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s ORDER BY 1", source)
        for (name,) in triggers:
            row = q(cur, f"SHOW CREATE TRIGGER `{source}`.`{name}`")[0]
            q(cur, "SET SESSION sql_mode = %s", row[1])
            q(cur, requalify(strip_definer(row[2]), source, target))
        for (name,) in q(cur, "SELECT EVENT_NAME FROM information_schema.EVENTS WHERE EVENT_SCHEMA=%s ORDER BY 1", source):
            row = q(cur, f"SHOW CREATE EVENT `{source}`.`{name}`")[0]     # Event, sql_mode, time_zone, Create Event
            q(cur, "SET SESSION sql_mode = %s", row[1])
            q(cur, "SET SESSION time_zone = %s", row[2])
            q(cur, requalify(strip_definer(row[3]), source, target))
        q(cur, "SET SESSION sql_mode = DEFAULT")
        q(cur, "SET SESSION time_zone = DEFAULT")
        log(f"recreated {len(routines)} routines, {len(triggers)} triggers, views and events")

        # ---------------------------------------------------------------- verification
        dst = checksums(cur, target, tables)
        problems = [f"{t}: target {dst[t]} != source {src_before[t]}" for t in tables if dst[t] != src_before[t]]
        for t in tables:                                             # row content, column by column, in key order
            if content_hash(cur, source, t) != content_hash(cur, target, t):
                problems.append(f"{t}: row content differs")
        so, to = objects(cur, source), objects(cur, target)
        problems += [f"object {k} differs" for k in sorted(set(so) | set(to)) if so.get(k) != to.get(k)]
        for child, col, parent, pcol, name in q(cur, """
                SELECT k.TABLE_NAME, k.COLUMN_NAME, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, k.CONSTRAINT_NAME
                FROM information_schema.KEY_COLUMN_USAGE k WHERE k.TABLE_SCHEMA=%s AND k.REFERENCED_TABLE_NAME IS NOT NULL""", target):
            orphans = q(cur, f"SELECT COUNT(*) FROM `{target}`.`{child}` c LEFT JOIN `{target}`.`{parent}` p "
                             f"ON p.`{pcol}` = c.`{col}` WHERE c.`{col}` IS NOT NULL AND p.`{pcol}` IS NULL")[0][0]
            if orphans:
                problems.append(f"FK {name}: {orphans} orphan rows")
        fk_count = lambda db: q(cur, "SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=%s", db)[0][0]
        ck_count = lambda db: q(cur, "SELECT COUNT(*) FROM information_schema.CHECK_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=%s", db)[0][0]
        if (fk_count(target), ck_count(target)) != (fk_count(source), ck_count(source)):
            problems.append("foreign key / CHECK constraint counts differ")
        if checksums(cur, source, tables) != src_before:
            problems.append("SOURCE CHANGED during the build")
        if problems:
            raise Stop("verification failed: " + "; ".join(problems[:10]))

        q(cur, f"""CREATE TABLE `{target}`.demo_provenance (
                     id TINYINT PRIMARY KEY, builder_version VARCHAR(32) NOT NULL, source_database VARCHAR(64) NOT NULL,
                     source_generator VARCHAR(64), source_generator_version VARCHAR(16), source_seed BIGINT,
                     source_start_date DATE, source_end_date DATE, source_content_hash CHAR(64),
                     built_at_utc DATETIME NOT NULL, table_rows JSON NOT NULL, table_checksums_sha256 CHAR(64) NOT NULL,
                     note VARCHAR(255) NOT NULL)""")
        table_rows = {t: dst[t][0] for t in tables}
        q(cur, f"INSERT INTO `{target}`.demo_provenance VALUES (1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
          BUILDER_VERSION, source, meta[0][1], meta[0][2], meta[0][3], meta[0][4], meta[0][5], meta[0][6],
          datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0), json.dumps(table_rows),
          hashlib.sha256(json.dumps(dst, sort_keys=True, default=str).encode()).hexdigest(),
          "SYNTHETIC DATA copied unchanged from the generator database; not real store data")
        return {"target": target, "source": source, "tables": table_rows, "objects": len(to),
                "foreign_keys": fk_count(target), "checks": ck_count(target)}
    finally:
        cur.close()
        conn.close()


def main():
    p = argparse.ArgumentParser(description="Build the RESTOCKER demo database (read-only source)")
    p.add_argument("--target", default="restocker_demo")
    p.add_argument("--source", default="restocker_synthetic_v2")
    a = p.parse_args()
    try:
        r = build(a.source, a.target)
    except Stop as stop:
        print(f"REFUSED/FAILED: {stop}")
        sys.exit(2)
    print(f"built {r['target']} from {r['source']}: {r['objects']} objects, {r['foreign_keys']} foreign keys, "
          f"{r['checks']} CHECK constraints; verification passed")
    for t, n in r["tables"].items():
        print(f"  {t:<34} {n:>7}")


if __name__ == "__main__":
    main()
