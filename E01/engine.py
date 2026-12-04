"""Engine 1 - Index & Ranking: the public engine object.

    from engine1 import E1Engine
    e1 = E1Engine()            # uses E3's store.py
    e1.build()                 # startup / after a database rebuild
    out = e1.search(["High Fever", "chills"])
    out["ranked"]              # [(31, 8.2), (5, 6.9), ...]   IDs and scores only
    out["unknown"]             # terms E3 did not recognise (for the interface)

Rules from the briefing that this module enforces:
  * only IDs and scores are ranked output; no names / symptoms / medical text
    (the per-result "matched_symptoms" are canonical symptom names taken from
    the index, i.e. the query terms that hit - required by FR6)
  * nothing matches -> empty list, never an error
  * E1 calls E3 at build time and to resolve typed terms; scoring itself uses
    only the in-memory index
  * E1 never writes to medical.db and never changes disease IDs
  * deterministic: ties are ordered by disease ID (NFR4)
"""

import threading

from . import bm25, store_adapter
from .errors import E1Error, IndexNotReadyError
from .index import InvertedIndex

MODES = ("ANY", "ALL")
METHODS = ("bm25", "tfidf")
MAX_TERMS = 50          # defensive cap on one query
MAX_TERM_LENGTH = 100   # defensive cap on one typed term
DEFAULT_K = 10
_SCORE_DECIMALS = 9     # rounding makes equal scores tie exactly (NFR4)

MSG_NO_SYMPTOM = "No recognised symptoms. Enter at least one known symptom."
MSG_NO_MATCH = "No possible matches found for these symptoms."


class E1Engine:
    def __init__(self, store=None, k1=bm25.DEFAULT_K1, b=bm25.DEFAULT_B, index_path=None,
                 db_path=None):
        bm25.check_params(k1, b)
        self._store = store
        self.db_path = db_path        # only used when store is not given
        self.k1 = k1
        self.b = b
        self.index_path = index_path
        self._index = None
        self._lock = threading.Lock()          # serialises builds/swaps
        self._listeners = []
        self.last_error = None

    # ------------------------------------------------------------- lifecycle
    @property
    def store(self):
        if self._store is None:
            self._store = store_adapter.default_store(self.db_path)
        return self._store

    @property
    def ready(self):
        return self._index is not None

    @property
    def index(self):
        return self._index

    def info(self):
        idx = self._index
        if idx is None:
            return {"ready": False}
        return {
            "ready": True,
            "version": idx.version,
            "checksum": idx.checksum,
            "n_diseases": idx.n_docs,
            "n_symptoms": len(idx.postings),
            "n_synonyms": len(idx.synonyms),
            "avg_symptoms_per_disease": idx.avg_len,
            "warnings": list(idx.warnings),
        }

    def add_ready_listener(self, callback):
        """callback(info_dict) is called every time a new index becomes active.

        E2 uses this to learn that "the index is ready".
        """
        self._listeners.append(callback)

    def _activate(self, index):
        self._index = index          # single reference assignment = atomic swap
        self.last_error = None
        info = self.info()
        for cb in list(self._listeners):
            try:
                cb(info)
            except Exception:        # a bad listener must not break the engine
                pass
        return info

    def build(self, save=True):
        """Read E3, build a new index, validate it, then make it active.

        If anything fails the exception propagates and the PREVIOUS index
        (if any) keeps serving searches.
        """
        with self._lock:
            new_index = InvertedIndex.build_from_store(self.store)
            if save and self.index_path:
                new_index.save(self.index_path)
            return self._activate(new_index)

    def rebuild(self):
        """Safe variant of build() for "database changed" events from E2.

        Returns True on success. On failure returns False, records
        `last_error`, and the old index stays active.
        """
        try:
            self.build()
            return True
        except E1Error as exc:
            self.last_error = str(exc)
            return False
        except Exception as exc:     # unexpected E3 problem: still keep serving
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False

    def load(self, path=None):
        """Load a saved index file (persistent index, FR3) and make it active."""
        path = path or self.index_path
        if not path:
            raise ValueError("no index path given")
        with self._lock:
            return self._activate(InvertedIndex.load(path))

    def start(self):
        """Startup helper: reload the saved index if valid, otherwise build."""
        if self.index_path:
            try:
                return self.load(self.index_path)
            except E1Error:
                pass
        return self.build()

    # ---------------------------------------------------------------- search
    def search(self, symptoms, mode="ANY", method="bm25", k=DEFAULT_K, k1=None, b=None):
        """Full search: normalise terms via E1's loaded vocabulary/synonyms, then rank."""
        terms = self._clean_terms(symptoms)
        self._check_options(mode, method, k, k1, b)
        index = self._require_index()
        if not terms:
            return self._empty(mode, method, k, [], [], MSG_NO_SYMPTOM, index)

        matched, unknown = index.normalize_terms(terms)
        return self._rank(index, matched, unknown, mode, method, k, k1, b)

    def search_canonical(self, canonical, mode="ANY", method="bm25", k=DEFAULT_K,
                         k1=None, b=None, unknown=()):
        """Rank symptoms that are ALREADY canonical (no E3 call at all)."""
        terms = self._clean_terms(canonical)
        self._check_options(mode, method, k, k1, b)
        index = self._require_index()
        seen, matched = set(), []
        for t in terms:
            if t not in seen:
                seen.add(t)
                matched.append(t)
        return self._rank(index, matched, list(unknown), mode, method, k, k1, b)

    def rank_ids(self, symptoms, **options):
        """Just the briefing's return value: [(disease_id, score), ...]."""
        return self.search(symptoms, **options)["ranked"]

    # -------------------------------------------------------------- internals
    def _require_index(self):
        index = self._index      # read once: a concurrent swap cannot split a search
        if index is None:
            raise IndexNotReadyError("index not built yet; call build() or load()")
        return index

    @staticmethod
    def _clean_terms(symptoms):
        if isinstance(symptoms, str):
            symptoms = symptoms.split(",")
        if not isinstance(symptoms, (list, tuple, set, frozenset)):
            raise ValueError("symptoms must be a list of strings (or one comma-separated string)")
        out = []
        for item in symptoms:
            if not isinstance(item, str):
                raise ValueError("every symptom must be a string")
            item = item.strip()
            if not item:
                continue
            if len(item) > MAX_TERM_LENGTH:
                raise ValueError(f"symptom longer than {MAX_TERM_LENGTH} characters")
            out.append(item)
        if len(out) > MAX_TERMS:
            raise ValueError(f"too many symptoms (max {MAX_TERMS})")
        return out

    @staticmethod
    def _check_options(mode, method, k, k1, b):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if method not in METHODS:
            raise ValueError(f"method must be one of {METHODS}")
        if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
            raise ValueError("k must be a positive integer (or None for all)")
        # k1 / b are validated in _rank once merged with the engine defaults

    def _empty(self, mode, method, k, query_terms, unknown, message, index):
        return {
            "ranked": [],
            "results": [],
            "unknown": list(unknown),
            "query_terms": list(query_terms),
            "mode": mode,
            "method": method,
            "k": k,
            "index_version": index.version,
            "message": message,
        }

    def _rank(self, index, matched, unknown, mode, method, k, k1, b):
        k1 = self.k1 if k1 is None else k1
        b = self.b if b is None else b
        bm25.check_params(k1, b)

        query = sorted(set(matched))           # fixed order -> reproducible floats
        if not query:
            return self._empty(mode, method, k, matched, unknown, MSG_NO_SYMPTOM, index)

        # --- candidate selection: Boolean logic over posting lists (FR5)
        doc_sets = [set(d for d, _ in index.postings.get(t, ())) for t in query]
        if mode == "ALL":
            candidates = set.intersection(*doc_sets)
        else:
            candidates = set.union(*doc_sets)
        if not candidates:
            return self._empty(mode, method, k, query, unknown, MSG_NO_MATCH, index)

        # --- scoring (FR4)
        scores = {d: 0.0 for d in candidates}
        hits = {d: [] for d in candidates}
        for t in query:
            plist = index.postings.get(t)
            if not plist:
                continue
            n = len(plist)
            if method == "bm25":
                idf = bm25.bm25_idf(index.n_docs, n)
            else:
                idf = bm25.tfidf_idf(index.n_docs, n)
            for d, tf in plist:
                if d not in scores:
                    continue
                if method == "bm25":
                    s = bm25.bm25_term_score(idf, tf, index.doc_len[d], index.avg_len, k1, b)
                else:
                    s = bm25.tfidf_term_score(idf, tf)
                scores[d] += s
                hits[d].append(t)

        # --- sort: score descending, ties by disease id ascending (NFR4)
        rounded = {d: round(s, _SCORE_DECIMALS) for d, s in scores.items()}
        order = sorted(candidates, key=lambda d: (-rounded[d], d))
        if k is not None:
            order = order[:k]

        ranked = [(d, rounded[d]) for d in order]
        results = [
            {"rank": i, "disease_id": d, "score": rounded[d], "matched_symptoms": hits[d]}
            for i, d in enumerate(order, start=1)
        ]
        return {
            "ranked": ranked,
            "results": results,
            "unknown": list(unknown),
            "query_terms": query,
            "mode": mode,
            "method": method,
            "k": k,
            "index_version": index.version,
            "message": None,
        }