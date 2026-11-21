"""Database access for the synthetic generator.

Safety:
* The target database name must match restocker_synthetic[a-z0-9_]* and
  must differ from the operational database configured in MYSQL_URL.
* Connections are opened with the synthetic database selected and the
  binding is re-checked; SQL files that reference any other schema abort.
* The operational database is only ever read, in a READ ONLY session,
  to fingerprint it before and after a run.
* Connection details are never printed.
"""

import calendar
import hashlib
import json
import os
import re
from pathlib import Path

import pymysql
from sqlalchemy.engine.url import make_url

REPO = Path(__file__).resolve().parents[1]
NAME_RE = re.compile(r"restocker_synthetic[a-z0-9_]*")
SQL_MODE = ("ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
            "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION")


class SafetyError(Exception):
    pass


def _env_url(name):
    value = os.environ.get(name)
    if value:
        return value
    from dotenv import dotenv_values
    return dotenv_values(REPO / "backend" / ".env").get(name)


def server_url():
    """Server to create the synthetic DB on (SYNTHETIC_MYSQL_URL, else MYSQL_URL)."""
    url = _env_url("SYNTHETIC_MYSQL_URL") or _env_url("MYSQL_URL")
    if not url:
        raise SafetyError("No MySQL connection configured (MYSQL_URL or SYNTHETIC_MYSQL_URL)")
    return make_url(url)


def operational_url():
    url = _env_url("MYSQL_URL")
    return make_url(url) if url else None


def check_name(name):
    if not NAME_RE.fullmatch(name or ""):
        raise SafetyError(f"refusing database name {name!r}: must match restocker_synthetic[a-z0-9_]*")
    op = operational_url()
    if op is not None and op.database == name:
        raise SafetyError("refusing to use the operational database")
    return name


def connect(database=None, url=None):
    url = url or server_url()
    conn = pymysql.connect(host=url.host or "localhost", port=url.port or 3306, user=url.username,
                           password=url.password or "", database=database, charset="utf8mb4",
                           autocommit=True)
    cur = conn.cursor()
    cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci")
    cur.execute("SET SESSION sql_mode = %s", (SQL_MODE,))
    cur.execute("SET SESSION time_zone = '+00:00'")
    return conn


def database_exists(name):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s", (name,))
        return cur.fetchone() is not None
    finally:
        conn.close()


def _create(cur, name):
    cur.execute("SELECT 1 FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s", (name,))
    if cur.fetchone():
        raise SafetyError(f"{name} already exists")
    try:
        # No IF NOT EXISTS: a concurrent creator makes this fail (1007) instead of sharing the DB.
        cur.execute(f"CREATE DATABASE `{name}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    except pymysql.err.MySQLError as error:
        if error.args and error.args[0] == 1007:
            raise SafetyError(f"{name} already exists (created concurrently)") from None
        raise


def create_database(name):
    """Create an empty database (no ownership marker)."""
    check_name(name)
    conn = connect()
    try:
        _create(conn.cursor(), name)
    finally:
        conn.close()


def create_owned_database(name, meta_ddl, meta_insert, meta_args):
    """Create the database and its ownership marker as one guarded step.

    A server-wide named lock serialises concurrent attempts on the same name;
    the marker row (status RUNNING) is written before any other object, so a
    database created by this generator is never left unmarked.
    """
    check_name(name)
    conn = connect()
    lock = f"restocker-synthetic:{name}"
    try:
        cur = conn.cursor()
        cur.execute("SELECT GET_LOCK(%s, 30)", (lock,))
        if cur.fetchone()[0] != 1:
            raise SafetyError(f"another process is creating {name}")
        try:
            _create(cur, name)
            cur.execute(meta_ddl.format(db=name))
            cur.execute(meta_insert.format(db=name), meta_args)
        finally:
            cur.execute("SELECT RELEASE_LOCK(%s)", (lock,))
            cur.fetchall()
    finally:
        conn.close()


def split_sql(text):
    delim, buf, out = ";", [], []
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"^\s*DELIMITER\s+(\S+)\s*$", line, re.I)
        if m:
            delim = m.group(1)
            continue
        buf.append(line)
        joined = "\n".join(buf)
        if joined.rstrip().endswith(delim):
            stmt = joined.rstrip()[: -len(delim)].strip("\n")
            if stmt.strip():
                out.append(stmt)
            buf = []
    return out


class SynDB:
    """Connection bound to one synthetic database."""

    def __init__(self, name):
        self.name = check_name(name)
        self.conn = connect(name)
        self.cur = self.conn.cursor()
        self.assert_bound()

    def assert_bound(self):
        self.cur.execute("SELECT DATABASE()")
        current = self.cur.fetchone()[0]
        if current != self.name:
            raise SafetyError(f"connection bound to {current!r}, expected {self.name!r}")

    def q(self, sql, args=None):
        self.cur.execute(sql, args)
        rows = self.cur.fetchall() if self.cur.description else self.cur.rowcount
        while self.cur.nextset():
            pass
        return rows

    def many(self, sql, rows):
        if rows:
            self.cur.executemany(sql, rows)

    def call(self, proc, *args):
        return self.q(f"CALL {proc}({', '.join(['%s'] * len(args))})", args)

    def clock(self, moment):
        """Simulated session time: NOW()/CURDATE()/CURRENT_TIMESTAMP follow it."""
        self.cur.execute("SET TIMESTAMP = %s", (calendar.timegm(moment.timetuple()),))

    def clock_reset(self):
        self.cur.execute("SET TIMESTAMP = DEFAULT")

    def run_file(self, rel):
        count = 0
        for stmt in split_sql((REPO / rel).read_text(encoding="utf-8")):
            code = re.sub(r"--[^\n]*", "", stmt).strip()
            if re.fullmatch(r"USE\s+`?restocker`?", code, re.I) or re.match(r"SET\s+GLOBAL\b", code, re.I):
                continue
            if re.search(r"\bUSE\b", code, re.I) or re.search(r"\brestocker\b(?!_)", code, re.I):
                raise SafetyError(f"{rel}: statement references another schema")
            self.q(stmt)
            count += 1
        return count

    def close(self):
        try:
            self.clock_reset()
        finally:
            self.conn.close()


def operational_fingerprint():
    """Read-only fingerprint of the operational DB: definitions + table checksums."""
    op = operational_url()
    if op is None or not op.database:
        return {"digest": None, "note": "no operational database configured"}
    name = op.database
    conn = connect(url=op)
    try:
        cur = conn.cursor()
        cur.execute("SET SESSION TRANSACTION READ ONLY")
        parts = {}
        lists = {
            "TABLE": ("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE'", 1),
            "VIEW": ("SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA=%s", 1),
            "PROCEDURE": ("SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=%s AND ROUTINE_TYPE='PROCEDURE'", 2),
            "TRIGGER": ("SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=%s", 2),
            "EVENT": ("SELECT EVENT_NAME FROM information_schema.EVENTS WHERE EVENT_SCHEMA=%s", 3),
        }
        tables = []
        for kind, (sql, col) in lists.items():
            cur.execute(sql, (name,))
            for (obj,) in sorted(cur.fetchall()):
                cur.execute(f"SHOW CREATE {kind} `{name}`.`{obj}`")
                text = re.sub(r" AUTO_INCREMENT=\d+", "", cur.fetchone()[col])
                parts[f"{kind}:{obj}"] = hashlib.sha256(text.encode()).hexdigest()
                if kind == "TABLE":
                    tables.append(obj)
        for table in tables:
            cur.execute(f"SELECT COUNT(*) FROM `{name}`.`{table}`")
            rows = cur.fetchone()[0]
            cur.execute(f"CHECKSUM TABLE `{name}`.`{table}` EXTENDED")
            parts[f"DATA:{table}"] = f"{rows}:{cur.fetchone()[1]}"
        digest = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
        return {"digest": digest, "objects": len(parts)}
    finally:
        conn.close()
