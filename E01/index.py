"""Engine 1 - the inverted index (symptom -> posting list of diseases).

Build steps (matches the E1 briefing):
  1. read diseases           (ids + names from E3)
  2. read symptoms           (one E3 call per disease)
  3. record postings         (symptom -> [(disease_id, tf), ...])
  4. compute statistics      (N, document lengths, average length, doc freq)
  5. validate                (internal consistency)
BM25 scores themselves are computed at query time from these statistics, so
k1 and b stay configurable (FR4) and the cost is tiny (<= ~40 diseases).

The index lives in memory. It can also be serialised (to_bytes / save) so E2
can write and publish it atomically (FR3, FR9) and E1 can reload it (load).
"""

import hashlib
import json
import os
import tempfile

from . import store_adapter
from .errors import IndexBuildError, IndexCorruptError
from .normalizer import QueryNormalizer

FORMAT_VERSION = 1


class InvertedIndex:
    """Immutable-by-convention index. Build a new one instead of mutating."""

    def __init__(self, names, doc_len, postings, warnings=None, vocabulary=None, synonyms=None):
        # names:    {disease_id: name}
        # doc_len:  {disease_id: number of distinct symptoms}
        # postings: {symptom_name: [(disease_id, tf), ...]} sorted by disease_id
        self.names = dict(names)
        self.doc_len = dict(doc_len)
        self.postings = {t: [(d, tf) for d, tf in p] for t, p in postings.items()}
        self.warnings = list(warnings or [])
        vocab_set = set(vocabulary) if vocabulary is not None else set(self.postings.keys())
        vocab_set.update(self.postings.keys())
        self.vocabulary = sorted(vocab_set)
        self.synonyms = dict(synonyms or {})
        self._normalizer = QueryNormalizer(self.vocabulary, self.synonyms)
        self.n_docs = len(self.doc_len)
        total = sum(self.doc_len.values())
        self.avg_len = (total / self.n_docs) if self.n_docs else 0.0
        self._checksum = None

    # ------------------------------------------------------------------ build
    @classmethod
    def build_from_store(cls, store):
        """Read everything from E3 (read-only) and build a fresh index."""
        try:
            diseases = store_adapter.list_diseases(store)
        except Exception as exc:
            raise IndexBuildError(f"could not read disease list from E3: {exc}") from exc
        if not diseases:
            raise IndexBuildError("E3 returned no diseases")

        names, doc_len, postings, warnings = {}, {}, {}, []
        for disease_id, name in diseases:
            try:
                symptoms = store_adapter.disease_symptom_names(store, disease_id)
            except Exception as exc:
                raise IndexBuildError(
                    f"could not read symptoms of disease {disease_id}: {exc}"
                ) from exc
            names[disease_id] = name
            doc_len[disease_id] = len(symptoms)
            if not symptoms:
                warnings.append(f"disease {disease_id} has no symptoms; it can never match")
            for sym in symptoms:
                postings.setdefault(sym, []).append((disease_id, 1))

        for plist in postings.values():
            plist.sort(key=lambda p: p[0])

        try:
            vocabulary, synonyms = store_adapter.load_vocabulary(store)
        except Exception as exc:
            raise IndexBuildError(f"could not read vocabulary from E3: {exc}") from exc

        index = cls(names, doc_len, postings, warnings, vocabulary=vocabulary, synonyms=synonyms)
        index.validate()
        return index

    # --------------------------------------------------------------- queries
    def normalize_terms(self, terms):
        return self._normalizer.resolve(terms)
    def doc_freq(self, symptom):
        return len(self.postings.get(symptom, ()))

    def has_symptom(self, symptom):
        return symptom in self.postings

    def symptoms(self):
        return sorted(self.postings)

    def disease_ids(self):
        return sorted(self.doc_len)

    # ------------------------------------------------------------ validation
    def validate(self):
        """Raise IndexBuildError / IndexCorruptError-style problems early."""
        if self.n_docs == 0:
            raise IndexBuildError("index has no diseases")
        if not self.postings:
            raise IndexBuildError("index has no symptoms")
        if self.avg_len <= 0:
            raise IndexBuildError("average disease length is zero")

        counted = {d: 0 for d in self.doc_len}
        for symptom, plist in self.postings.items():
            if not plist:
                raise IndexBuildError(f"empty posting list for {symptom!r}")
            seen = set()
            for disease_id, tf in plist:
                if disease_id not in counted:
                    raise IndexBuildError(
                        f"posting of {symptom!r} points to unknown disease {disease_id!r}"
                    )
                if disease_id in seen:
                    raise IndexBuildError(f"duplicate posting {symptom!r}/{disease_id!r}")
                if tf < 1:
                    raise IndexBuildError(f"bad term frequency for {symptom!r}/{disease_id!r}")
                seen.add(disease_id)
                counted[disease_id] += 1
        for disease_id, length in self.doc_len.items():
            if counted[disease_id] != length:
                raise IndexBuildError(
                    f"disease {disease_id!r}: length {length} != postings {counted[disease_id]}"
                )

    # --------------------------------------------------------- serialisation
    def _payload(self):
        return {
            "format": FORMAT_VERSION,
            "n_docs": self.n_docs,
            "n_symptoms": len(self.postings),
            "avg_len": self.avg_len,
            "names": {str(d): n for d, n in sorted(self.names.items())},
            "doc_len": {str(d): l for d, l in sorted(self.doc_len.items())},
            "postings": {
                t: [[d, tf] for d, tf in p] for t, p in sorted(self.postings.items())
            },
            "vocabulary": list(self.vocabulary),
            "synonyms": {k: v for k, v in sorted(self.synonyms.items())},
        }

    @staticmethod
    def _canonical_json(payload):
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @property
    def checksum(self):
        """SHA-256 of the canonical content; same data -> same checksum."""
        if self._checksum is None:
            text = self._canonical_json(self._payload())
            self._checksum = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return self._checksum

    @property
    def version(self):
        return self.checksum[:12]

    def to_bytes(self):
        """Serialise for E2 to write/publish. Includes the checksum."""
        payload = self._payload()
        doc = {"checksum": self.checksum, "payload": payload}
        return json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")

    @classmethod
    def from_bytes(cls, data):
        try:
            doc = json.loads(data.decode("utf-8"))
            payload, stored = doc["payload"], doc["checksum"]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise IndexCorruptError(f"index file unreadable: {exc}") from exc

        text = cls._canonical_json(payload)
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != stored:
            raise IndexCorruptError("checksum mismatch")
        if payload.get("format") != FORMAT_VERSION:
            raise IndexCorruptError(f"unsupported index format {payload.get('format')!r}")

        try:
            # JSON object keys are strings; disease ids are ints in the database.
            # Recover the original type from the postings (stored as JSON values).
            id_lookup = {}
            for plist in payload["postings"].values():
                for d, _tf in plist:
                    id_lookup[str(d)] = d
            for key in payload["doc_len"]:
                id_lookup.setdefault(key, _guess_id(key))

            names = {id_lookup[k]: v for k, v in payload["names"].items()}
            doc_len = {id_lookup[k]: v for k, v in payload["doc_len"].items()}
            postings = {t: [(d, tf) for d, tf in p] for t, p in payload["postings"].items()}
            vocabulary = payload.get("vocabulary")
            synonyms = payload.get("synonyms")
            index = cls(names, doc_len, postings, vocabulary=vocabulary, synonyms=synonyms)
            index.validate()
        except (KeyError, TypeError, ValueError, IndexBuildError) as exc:
            raise IndexCorruptError(f"index content inconsistent: {exc}") from exc

        if index.n_docs != payload.get("n_docs"):
            raise IndexCorruptError("record count mismatch")
        if "n_symptoms" in payload and len(index.postings) != payload.get("n_symptoms"):
            raise IndexCorruptError("symptom count mismatch")
        return index

    def save(self, path):
        """Write to a temp file in the same folder, fsync, then os.replace.

        Readers see the old file or the new file, never a partial one.
        """
        path = os.fspath(path)
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".index-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(self.to_bytes())
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path):
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            raise IndexCorruptError(f"cannot read index file: {exc}") from exc
        return cls.from_bytes(data)


def _guess_id(key):
    """Disease ids are integers in medical.db; fall back to the string."""
    try:
        return int(key)
    except ValueError:
        return key
