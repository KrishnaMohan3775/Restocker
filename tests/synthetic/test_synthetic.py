"""Tests for the synthetic data generator (small configurations, new databases).

Usage (repository root):
    backend/.venv/Scripts/python.exe -I tests/synthetic/test_synthetic.py restocker_synthetic_t1

Creates <base>_a, _b, _c, _x, _f and _k (each must not exist; nothing is
ever dropped). Uses only unittest.
"""
import json
import sys
import threading
import unittest
from unittest import mock
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "synthetic"))

import db as syndb  # noqa: E402
import generate as generate_module  # noqa: E402
from config import GENERATOR_VERSION, SimConfig  # noqa: E402
from generate import generate  # noqa: E402

BASE = None
SMALL = SimConfig(seed=7, start_date=date(2025, 3, 1), days=40, scale=1.0,
                  product_ids=(1, 2, 5, 8, 9, 13, 19, 22), ngo_count=6)
RESULTS = {}


def quiet(*_args, **_kwargs):
    pass


class TestSynthetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for suffix in ("_a", "_b", "_c", "_x", "_f", "_k"):
            if syndb.database_exists(BASE + suffix):
                raise unittest.SkipTest(f"{BASE + suffix} already exists; choose a new base name")
        RESULTS["a"] = generate(BASE + "_a", SMALL, log=quiet)
        RESULTS["b"] = generate(BASE + "_b", SMALL, log=quiet)

    def db(self, suffix):
        return syndb.SynDB(BASE + suffix)

    def test_01_name_safety(self):
        for bad in ("restocker", "restocker_test", "restocker_test_9", "restocker_verify", "other_db", ""):
            with self.subTest(name=bad):
                with self.assertRaises(syndb.SafetyError):
                    syndb.check_name(bad)
        self.assertEqual(syndb.check_name("restocker_synthetic_ok"), "restocker_synthetic_ok")

    def test_02_generation_valid(self):
        result = RESULTS["a"]
        self.assertEqual(result["status"], "COMPLETE")
        failed = [c["check"] for c in result["checks"] if not c["passed"]]
        self.assertEqual(failed, [])
        self.assertGreater(result["counts"]["sale_lines"], 0)
        self.assertEqual(result["counts"]["daily_demand_rows"], SMALL.days * len(SMALL.product_ids))

    def test_03_reproducible(self):
        self.assertEqual(RESULTS["a"]["content_hash"], RESULTS["b"]["content_hash"])
        self.assertEqual(RESULTS["a"]["counts"], RESULTS["b"]["counts"])

    def test_04_rerun_no_duplicates(self):
        db = self.db("_a")
        before = db.q("SELECT (SELECT COUNT(*) FROM sale), (SELECT COUNT(*) FROM inventory_batch), "
                      "(SELECT COUNT(*) FROM donation), (SELECT COUNT(*) FROM synthetic_daily_demand)")
        db.close()
        self.assertEqual(generate(BASE + "_a", SMALL, log=quiet)["status"], "UNCHANGED")
        db = self.db("_a")
        after = db.q("SELECT (SELECT COUNT(*) FROM sale), (SELECT COUNT(*) FROM inventory_batch), "
                     "(SELECT COUNT(*) FROM donation), (SELECT COUNT(*) FROM synthetic_daily_demand)")
        import validate
        self.assertEqual(validate.content_hash(db), RESULTS["a"]["content_hash"])
        db.close()
        self.assertEqual(before, after)

    def test_05_different_config_refused(self):
        other = SimConfig(seed=8, start_date=SMALL.start_date, days=SMALL.days,
                          product_ids=SMALL.product_ids, ngo_count=SMALL.ngo_count)
        with self.assertRaises(syndb.SafetyError):
            generate(BASE + "_a", other, log=quiet)

    def test_06_different_seed_differs(self):
        other = SimConfig(seed=8, start_date=SMALL.start_date, days=SMALL.days,
                          product_ids=SMALL.product_ids, ngo_count=SMALL.ngo_count)
        result = generate(BASE + "_c", other, log=quiet)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertNotEqual(result["content_hash"], RESULTS["a"]["content_hash"])

    def test_07_non_owned_database_refused(self):
        syndb.create_database(BASE + "_x")            # empty, no generator metadata
        with self.assertRaises(syndb.SafetyError):
            generate(BASE + "_x", SMALL, log=quiet)
        db = self.db("_x")
        tables = db.q("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()")[0][0]
        db.close()
        self.assertEqual(tables, 0)                     # nothing written

    def test_08_procedures_used_simulated_clock(self):
        db = self.db("_a")
        lo, hi = db.q("SELECT MIN(DATE(sale_date)), MAX(DATE(sale_date)) FROM sale")[0]
        changes = db.q("SELECT MIN(DATE(changed_at)), MAX(DATE(changed_at)) FROM price_change")[0]
        db.close()
        end = date.fromordinal(SMALL.start_date.toordinal() + SMALL.days - 1)
        self.assertTrue(SMALL.start_date <= lo <= hi <= end, (lo, hi))
        if changes[0] is not None:
            self.assertTrue(SMALL.start_date <= changes[0] <= changes[1] <= end, changes)

    def test_09_labels_recompute_from_transactions(self):
        db = self.db("_a")
        mismatches = db.q("""
            SELECT COUNT(*) FROM synthetic_batch_outcome o
            LEFT JOIN (SELECT batch_id, SUM(qty) q FROM sale GROUP BY batch_id) s ON s.batch_id = o.batch_id
            WHERE o.unsold_risk_label IS NOT NULL
              AND o.unsold_risk_label <> (o.qty_received - COALESCE(s.q, 0) > 0)""")[0][0]
        open_labelled = db.q("SELECT COUNT(*) FROM synthetic_batch_outcome WHERE is_final = 0 "
                             "AND unsold_risk_label IS NOT NULL")[0][0]
        nonperishable_labelled = db.q("SELECT COUNT(*) FROM synthetic_batch_outcome WHERE is_perishable = 0 "
                                      "AND unsold_risk_label IS NOT NULL")[0][0]
        db.close()
        self.assertEqual((mismatches, open_labelled, nonperishable_labelled), (0, 0, 0))

    # ------------------------------------------------------------ v1.1
    def test_10_failed_build_leaves_marked_database_and_original_error(self):
        name = BASE + "_f"
        with mock.patch.object(generate_module, "build_schema", side_effect=RuntimeError("simulated build failure")):
            with self.assertRaises(RuntimeError) as caught:
                generate(name, SMALL, log=quiet)
        self.assertEqual(str(caught.exception), "simulated build failure")   # original error, not masked
        db = self.db("_f")
        generator, status, error = db.q("SELECT generator, status, error FROM synthetic_generation_meta")[0]
        db.close()
        self.assertEqual((generator, status), ("restocker-synthetic", "FAILED"))
        self.assertIn("simulated build failure", error)
        with self.assertRaises(syndb.SafetyError) as refused:
            generate(name, SMALL, log=quiet)                  # marked, incomplete -> refused, not reused
        self.assertIn("incomplete", str(refused.exception))

    def test_11_concurrent_creation_fails_safely(self):
        name, results, barrier = BASE + "_k", [], threading.Barrier(2)

        def worker():
            barrier.wait()
            try:
                results.append(generate(name, SMALL, log=quiet)["status"])
            except syndb.SafetyError as error:
                results.append(f"REFUSED: {error}")
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r.split(":")[0] for r in results), ["COMPLETE", "REFUSED"], results)
        db = self.db("_k")
        meta_rows = db.q("SELECT COUNT(*) FROM synthetic_generation_meta")[0][0]
        db.close()
        self.assertEqual(meta_rows, 1)

    def test_12_outcome_columns_and_snapshots_point_in_time(self):
        db = self.db("_a")
        version = db.q("SELECT generator_version FROM synthetic_generation_meta")[0][0]
        bad_outcomes = db.q("""SELECT COUNT(*) FROM synthetic_batch_outcome WHERE
            qty_received <> qty_sold + qty_donated + qty_expired_unsold + qty_remaining_end
            OR qty_not_sold <> qty_received - qty_sold
            OR (waste_label IS NOT NULL AND waste_label <> (qty_expired_unsold > 0))""")[0][0]
        snapshots = db.q("SELECT COUNT(*) FROM synthetic_batch_daily_snapshot")[0][0]
        # remaining stock in a snapshot must equal received - sales before it - pickups before it
        bad_snapshots = db.q("""SELECT COUNT(*) FROM synthetic_batch_daily_snapshot s
            WHERE s.qty_remaining <> s.qty_received
              - (SELECT COALESCE(SUM(x.qty), 0) FROM sale x WHERE x.batch_id = s.batch_id AND x.sale_date < s.snapshot_at)
              - (SELECT COALESCE(SUM(d.picked_up_qty), 0) FROM donation d WHERE d.batch_id = s.batch_id
                 AND d.status = 'PICKED_UP' AND d.picked_up_at < s.snapshot_at)""")[0][0]
        future_rows = db.q("""SELECT COUNT(*) FROM synthetic_batch_daily_snapshot s JOIN inventory_batch b USING (batch_id)
                              WHERE b.received_date > s.snapshot_date""")[0][0]
        db.close()
        self.assertEqual(version, GENERATOR_VERSION)
        self.assertGreater(snapshots, 0)
        self.assertEqual((bad_outcomes, bad_snapshots, future_rows), (0, 0, 0))

    # ------------------------------------------------------------ v1.2 provenance
    def test_13_fingerprint_deterministic_and_recorded(self):
        import provenance
        first, second = provenance.source_fingerprint(), provenance.source_fingerprint()
        self.assertEqual(first, second)
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        db = self.db("_a")
        start, end, files = db.q("SELECT source_fingerprint, source_fingerprint_end, source_files FROM synthetic_generation_meta")[0]
        db.close()
        self.assertEqual((start, end), (first, first))           # recorded at start and end of the run
        self.assertEqual(files, json.dumps(sorted(provenance.SOURCE_FILES)))
        checks = {c["check"].split(" ", 1)[0]: c for c in RESULTS["a"]["checks"]}
        self.assertEqual((checks["26"]["status"], checks["27"]["status"]), ("PASS", "PASS"))
        self.assertTrue(all(c["kind"] in ("invariant", "consistency") for c in checks.values()))

    def test_14_fingerprint_changes_with_source_not_with_line_endings(self):
        import shutil
        import tempfile
        import provenance
        with tempfile.TemporaryDirectory() as tmp:
            for rel in provenance.SOURCE_FILES:
                target = Path(tmp) / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / rel, target)
            base = provenance.source_fingerprint(tmp)
            self.assertEqual(base, provenance.source_fingerprint())   # copy == repository
            demand = Path(tmp) / "synthetic/demand.py"
            text = demand.read_bytes().replace(b"\r\n", b"\n")
            demand.write_bytes(text.replace(b"\n", b"\r\n"))           # CRLF checkout: unchanged
            self.assertEqual(provenance.source_fingerprint(tmp), base)
            demand.write_bytes(text + b"# one changed line\n")         # any content change: different
            self.assertNotEqual(provenance.source_fingerprint(tmp), base)
            demand.write_bytes(text)
            (Path(tmp) / "db/views.sql").write_bytes((REPO / "db/views.sql").read_bytes() + b"\n-- x\n")
            self.assertNotEqual(provenance.source_fingerprint(tmp), base)   # SQL build files are covered too


def main():
    global BASE
    if len(sys.argv) < 2 or not sys.argv[1].startswith("restocker_synthetic"):
        sys.exit("usage: test_synthetic.py <new base name starting with restocker_synthetic>")
    BASE = sys.argv[1]
    syndb.check_name(BASE)
    unittest.main(module=__name__, argv=[sys.argv[0], "-v"] + sys.argv[2:], exit=True)


if __name__ == "__main__":
    main()
