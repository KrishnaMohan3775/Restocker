"""Source fingerprint: which exact code and SQL generated a dataset.

fingerprint = SHA-256 over SOURCE_FILES in sorted order, each contributing
    <repo-relative posix path> NUL <byte length> NUL <bytes>
where CRLF is normalised to LF (so a Git checkout with core.autocrlf does not
change the fingerprint). Absolute paths, timestamps, .pyc files, Git metadata
and tests are not included.

SOURCE_FILES are the generator modules plus the SQL files that build the
synthetic schema, procedures and triggers (they shape the generated data).
"""

import hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

SOURCE_FILES = (
    "db/events.sql",
    "db/procedures.sql",
    "db/schema.sql",
    "db/triggers.sql",
    "db/views.sql",
    "seed/seed_master_data.sql",
    "synthetic/catalog.py",
    "synthetic/config.py",
    "synthetic/db.py",
    "synthetic/demand.py",
    "synthetic/generate.py",
    "synthetic/outcomes.py",
    "synthetic/provenance.py",
    "synthetic/simulate.py",
    "synthetic/validate.py",
)


def source_fingerprint(root=REPO, files=SOURCE_FILES):
    """SHA-256 hex digest of the given repo-relative files under root."""
    digest = hashlib.sha256()
    for rel in sorted(files):
        data = (Path(root) / rel).read_bytes().replace(b"\r\n", b"\n")
        digest.update(rel.encode("utf-8") + b"\0" + str(len(data)).encode("ascii") + b"\0" + data)
    return digest.hexdigest()
