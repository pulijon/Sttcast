"""Índice de estadísticas de la base de datos de transcripciones.

Ejecutar con: python tests/test_stats_index.py
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "db"))

from sttcastdb import STATS_INDEX_NAME, SttcastDB  # noqa: E402


class StatsIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "test.db")

    def open(self, **kwargs):
        db = SttcastDB(self.path, **kwargs)
        self.addCleanup(db.close)
        return db

    def has_index(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name=?",
                                (STATS_INDEX_NAME,)).fetchone()[0] == 1
        finally:
            conn.close()

    def fill(self, db):
        db.conn.executescript("""
            INSERT INTO episode(id, epname, epdate) VALUES
                (1, 'ep1', '2026-01-10'), (2, 'ep2', '2026-02-10'), (3, 'ep3', '2026-03-10');
            INSERT INTO speakertag(id, tag) VALUES (1, 'Ana'), (2, 'Luis');
            INSERT INTO speakerintervention(tagid, episodeid, start, end, content) VALUES
                (1, 1, 0, 10, 'a'), (2, 1, 10, 15, 'b'), (1, 2, 0, 20, 'c'),
                (2, 3, 0, 40, 'd'), (2, 2, NULL, NULL, 'e');
        """)

    def test_new_database_has_index(self):
        self.open(create_if_not_exists=True)
        self.assertTrue(self.has_index())

    def test_existing_database_gets_index_and_same_results(self):
        db = self.open(create_if_not_exists=True)
        self.fill(db)
        db.conn.execute(f"DROP INDEX {STATS_INDEX_NAME}")
        db.conn.commit()
        periods = ((None, None), ("2026-01-01", "2026-02-28"), ("2030-01-01", None))
        before = [db.get_general_stats(*p) for p in periods]
        db.close()
        self.assertFalse(self.has_index())
        db = self.open()
        self.assertTrue(self.has_index())
        self.assertEqual(before, [db.get_general_stats(*p) for p in periods])
        self.assertEqual(before[1]["total_episodes"], 2)
        self.assertEqual(before[1]["total_duration"], 35)

    def test_statistics_do_not_read_the_table(self):
        db = self.open(create_if_not_exists=True)
        queries = []
        db.conn.set_trace_callback(queries.append)
        db.get_general_stats("2026-01-01", "2026-02-28")
        db.conn.set_trace_callback(None)
        queries = [q for q in queries if "speakerintervention" in q]
        self.assertEqual(len(queries), 2)
        for query in queries:
            plan = " ".join(row[3] for row in db.conn.execute("EXPLAIN QUERY PLAN " + query))
            self.assertIn(f"COVERING INDEX {STATS_INDEX_NAME}", plan)

    def test_locked_database_still_opens(self):
        db = self.open(create_if_not_exists=True)
        self.fill(db)
        db.conn.execute(f"DROP INDEX {STATS_INDEX_NAME}")
        db.conn.commit()
        blocker = sqlite3.connect(self.path)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")
        db = self.open(wal=False, timeout=0.1)
        self.assertEqual(db.get_general_stats()["total_episodes"], 3)
        self.assertFalse(self.has_index())


if __name__ == "__main__":
    unittest.main()
