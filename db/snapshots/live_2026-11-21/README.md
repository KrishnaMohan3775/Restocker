# Live database snapshot — 2026-11-21

**Read-only reference. Do not edit any file in this folder.**

Exact `SHOW CREATE …` output from the live `restocker` database
(MySQL 8.0.37), captured with read-only statements on 2026-11-21.
Nothing in the live database was changed to produce it.

| Folder | Contents |
|---|---|
| `database/` | `SHOW CREATE DATABASE restocker` |
| `tables/` | 8 tables (`SHOW CREATE TABLE`, including `AUTO_INCREMENT` counters) |
| `views/` | 4 views (`SHOW CREATE VIEW`, MySQL canonical form) |
| `procedures/` | 7 stored procedures (`SHOW CREATE PROCEDURE`) |
| `triggers/` | 3 triggers (`SQL Original Statement` of `SHOW CREATE TRIGGER`) |
| `events/` | 1 event (`SHOW CREATE EVENT`) |
| `manifest.json` | capture time, server version, `event_scheduler`, SHA-256 of every file, and per-object `sql_mode`, `character_set_client`, `collation_connection`, database collation, event schedule |

Files are stored byte-for-byte as the server returned them (UTF-8, LF line
endings, `DEFINER=root@localhost`). `.gitattributes` marks this folder
`-text` so Git never rewrites line endings; verify integrity with the
SHA-256 values in `manifest.json`.

## Relationship to the working files

The working files in `db/` (`schema.sql`, `views.sql`, `procedures.sql`,
`triggers.sql`, `events.sql`) are the portable form of this snapshot:
no `USE`, no `DEFINER`, no `AUTO_INCREMENT` counters, readable view SQL,
`DROP … IF EXISTS` for re-runs, and a relative event `STARTS`.

On 2026-11-21 they were rebuilt into the scratch database
`restocker_verify` and compared against this snapshot (normalizing only
`DEFINER`, `AUTO_INCREMENT`, the event `STARTS` timestamp and line endings):
all 23 objects matched, including `sql_mode` and character-set metadata.
