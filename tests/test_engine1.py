"""Unit and shared-vocabulary normalisation tests for Engine 1 (E01)."""

import json
import os
import sqlite3
import tempfile
import unittest
from E01 import E1Engine, IndexCorruptError, InvertedIndex
import loader as e3_loader
from normalize import normalize_symptom
from store import KnowledgeStore

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_DB = os.path.join(PROJECT_ROOT, "medical.db")
REAL_DATA = os.path.join(PROJECT_ROOT, "data")
class FakeStore:
    def __init__(self):
        self._diseases = {1: "Malaria", 2: "Dengue", 3: "Flu"}
        self._symptoms = {
            1: ["high_fever", "chills", "headache"],
            2: ["high_fever", "joint_pain", "skin_rash"],
            3: ["chills", "headache", "cough"],
        }
        self._vocab = ["chills", "cough", "headache", "high_fever", "joint_pain", "skin_rash"]
        self._synonyms = {"high_temperature": "high_fever", "rash": "skin_rash"}

    def list_diseases(self):
        return [{"disease_id": k, "name": v} for k, v in self._diseases.items()]

    def get_disease_symptoms(self, disease_id):
        return list(self._symptoms[disease_id])

    def get_vocabulary(self):
        return {"symptoms": list(self._vocab), "synonyms": dict(self._synonyms)}


class Engine1CoreTests(unittest.TestCase):
    def setUp(self):
        self.engine = E1Engine(store=FakeStore())
        self.engine.build()

    def test_any_and_all_modes(self):
        any_out = self.engine.search(["high_fever", "joint_pain"], mode="ANY")
        self.assertEqual([r[0] for r in any_out["ranked"]], [2, 1])

        all_out = self.engine.search(["high_fever", "joint_pain"], mode="ALL")
        self.assertEqual([r[0] for r in all_out["ranked"]], [2])

    def test_tfidf_comparison_and_tie_break_by_id(self):
        # Diseases 1 and 3 both have chills + headache with equal doc_len=3.
        out_bm25 = self.engine.search(["chills", "headache"], mode="ALL", method="bm25")
        self.assertEqual([r[0] for r in out_bm25["ranked"]], [1, 3])
        self.assertEqual(out_bm25["ranked"][0][1], out_bm25["ranked"][1][1])

        out_tfidf = self.engine.search(["chills", "headache"], mode="ALL", method="tfidf")
        self.assertEqual([r[0] for r in out_tfidf["ranked"]], [1, 3])

    def test_top_k_and_unknown_terms(self):
        out = self.engine.search(["high_fever", "nonexistent_term"], k=1)
        self.assertEqual(len(out["results"]), 1)
        self.assertEqual(out["unknown"], ["nonexistent_term"])

    def test_checksum_detects_corruption(self):
        raw = self.engine.index.to_bytes()
        doc = json.loads(raw.decode("utf-8"))
        doc["payload"]["n_docs"] = 999
        tampered = json.dumps(doc).encode("utf-8")
        with self.assertRaises(IndexCorruptError):
            InvertedIndex.from_bytes(tampered)

    def test_save_and_reload_persists_vocabulary_and_synonyms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "index.db")
            self.engine.index.save(path)
            reloaded = E1Engine(index_path=path)
            reloaded.load(path)
            # Search works without a store attached (purely from persisted index).
            out = reloaded.search(["high temperature", "Chills"], mode="ALL")
            self.assertEqual([r[0] for r in out["ranked"]], [1])
            self.assertEqual(out["query_terms"], ["chills", "high_fever"])


class SharedVocabularyNormalisationTests(unittest.TestCase):
    def test_load_time_and_query_time_normalisation_share_canonical_term(self):
        """'High Fever', 'high_fever', and 'high temperature' map to 'high_fever' in E3 and E1."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "medical.db")
            e3_loader.build(REAL_DATA, db_path)

            # 1. Check Engine 3 load-time normalisation stored canonical + synonym in medical.db
            conn = sqlite3.connect(db_path)
            try:
                canon_set = {r[0] for r in conn.execute("SELECT symptom_name FROM SYMPTOM").fetchall()}
                syn_map = dict(
                    conn.execute(
                        "SELECT syn.synonym_text, s.symptom_name "
                        "FROM SYNONYM syn JOIN SYMPTOM s ON s.symptom_id = syn.symptom_id"
                    ).fetchall()
                )
            finally:
                conn.close()

            def e3_load_resolve(raw):
                key = normalize_symptom(raw)
                return key if key in canon_set else syn_map.get(key)

            for raw in ("High Fever", "high_fever", "high temperature"):
                self.assertEqual(e3_load_resolve(raw), "high_fever")

            # 2. Check Engine 1 query-time normalisation uses that exact vocabulary from medical.db
            store = KnowledgeStore(db_path)
            e1 = E1Engine(store=store)
            e1.build(save=False)

            for raw in ("High Fever", "high_fever", "high temperature"):
                out = e1.search([raw], mode="ANY", k=5)
                self.assertEqual(out["query_terms"], ["high_fever"], msg=f"failed for {raw!r}")
                self.assertEqual(out["unknown"], [])
                self.assertTrue(out["results"])

            # Verify identical ranking for all three spellings
            r1 = e1.search(["High Fever"], k=5)["ranked"]
            r2 = e1.search(["high_fever"], k=5)["ranked"]
            r3 = e1.search(["high temperature"], k=5)["ranked"]
            self.assertEqual(r1, r2)
            self.assertEqual(r2, r3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
