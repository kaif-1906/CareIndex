"""Engine 1 - query-time term normalisation.

Normalises typed user input and checklist selections (case, spacing,
underscores, hyphens, and synonyms) against the canonical vocabulary and
synonym map produced by Engine 3.
"""

import re


def clean_term(raw):
    """Normalise spacing, case, hyphens, and underscores into canonical key form."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip().lower()
    s = re.sub(r"[\s_\-]+", "_", s)
    return s.strip("_")


class QueryNormalizer:
    """Maps raw user symptom terms to canonical Engine 3 symptom names."""

    def __init__(self, vocabulary, synonyms=None):
        self.vocab = set(vocabulary or ())
        self.synonyms = {}
        for syn, canon in (synonyms or {}).items():
            c_syn = clean_term(syn)
            c_canon = clean_term(canon)
            if c_syn and c_canon in self.vocab:
                self.synonyms[c_syn] = c_canon

    def normalize_one(self, raw):
        """Return canonical symptom name or None if unrecognised."""
        key = clean_term(raw)
        if not key:
            return None
        if key in self.vocab:
            return key
        return self.synonyms.get(key)

    def resolve(self, terms):
        """Return (matched_canonical_names, unknown_raw_terms), preserving order."""
        matched, seen_matched = [], set()
        unknown, seen_unknown = [], set()
        for raw in terms or ():
            canon = self.normalize_one(raw)
            if canon is not None:
                if canon not in seen_matched:
                    seen_matched.add(canon)
                    matched.append(canon)
            else:
                text = raw.strip() if isinstance(raw, str) else str(raw)
                if text and text not in seen_unknown:
                    seen_unknown.add(text)
                    unknown.append(text)
        return matched, unknown
