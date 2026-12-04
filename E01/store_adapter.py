"""Engine 1 - the ONLY place that talks to Engine 3.

E1 uses exactly four read-only functions from store.py:

    get_disease_summaries(ids)   -> every disease id + name
    get_disease_symptoms(id)     -> symptoms of one disease (canonical names)
    resolve_symptoms(terms)      -> {"matched": [...], "unknown": [...]}
    get_disease(id)              -> details (only for checking, never used here)

E1 never writes to medical.db and never invents symptom names.

The helpers below accept the usual return shapes (list of dicts, dict with a
"symptoms" key, plain strings, tuples) so a small change in E3's return
format does not break E1.
"""

import inspect
import os

from .errors import StoreError


def default_store(db_path=None):
    """Create E3's KnowledgeStore on medical.db (direct call, no network).

    store.py exposes a KnowledgeStore(db_path) class; its methods are the
    read-only functions E1 uses. db_path defaults to E03/medical.db in the
    project root.
    """
    store = None
    try:
        from E03 import store as e3_store
        store = e3_store
    except ImportError:
        try:
            import store as e3_store
            store = e3_store
        except ImportError as exc:  # pragma: no cover - depends on project layout
            raise StoreError(
                "Cannot import E3's store.py. Run from the CareIndex project root "
                "or pass store=<object> explicitly."
            ) from exc
    cls = getattr(store, "KnowledgeStore", None)
    if cls is None:        # store.py with plain module-level functions
        return store
    if db_path is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidate = os.path.join(root, "E03", "medical.db")
        db_path = candidate if os.path.exists(candidate) else os.path.join(root, "medical.db")
    if not os.path.exists(db_path):
        raise StoreError(f"medical.db not found at {db_path}")
    return cls(db_path)


def _pick(item, *keys):
    for key in keys:
        if isinstance(item, dict) and key in item and item[key] is not None:
            return item[key]
    return None


def _symptom_name(item):
    """Canonical symptom name from a string or a dict."""
    if isinstance(item, str):
        name = item
    else:
        name = _pick(item, "symptom_name", "canonical", "canonical_name", "name")
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def _rows_to_pairs(rows):
    if isinstance(rows, dict):  # {"diseases": [...]} or {id: name}
        if "diseases" in rows:
            rows = rows["diseases"]
        else:
            rows = [{"disease_id": k, "name": v} for k, v in rows.items()]
    out = {}
    for row in rows or []:
        if isinstance(row, dict):
            did = _pick(row, "disease_id", "id")
            name = _pick(row, "name", "disease_name")
        else:  # (id, name) tuple/list
            did, name = row[0], (row[1] if len(row) > 1 else None)
        if did is None:
            raise StoreError("get_disease_summaries returned a row without an id")
        out[did] = "" if name is None else str(name)
    return out


# Used only if get_disease_summaries refuses "give me everything".
_PROBE_LIMIT = 1000


def list_diseases(store):
    """Return [(disease_id, name), ...] for every disease, sorted by id."""
    direct_fn = getattr(store, "list_diseases", None)
    if callable(direct_fn):
        return sorted(_rows_to_pairs(direct_fn()).items(), key=lambda kv: kv[0])

    fn = store.get_disease_summaries
    try:
        required = [
            p for p in inspect.signature(fn).parameters.values()
            if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
    except (TypeError, ValueError):  # builtins / C functions
        required = []

    out, first_error = {}, None
    try:
        out = _rows_to_pairs(fn(None) if required else fn())
    except Exception as exc:
        first_error = exc

    if not out:   # fallback 1: ask for a whole id range in one call
        try:
            out = _rows_to_pairs(fn(list(range(1, _PROBE_LIMIT + 1))))
        except Exception as exc:
            first_error = first_error or exc

    if not out:   # fallback 2: one id at a time; give up after 100 misses in a row
        misses = 0
        for i in range(1, _PROBE_LIMIT + 1):
            try:
                out.update(_rows_to_pairs(fn([i])))
                misses = 0
            except Exception as exc:
                first_error = first_error or exc
                misses += 1
                if misses >= 100:
                    break

    if not out and first_error is not None:
        raise first_error
    return sorted(out.items(), key=lambda kv: kv[0])


def disease_symptom_names(store, disease_id):
    """Distinct canonical symptom names of one disease (as returned by E3)."""
    rows = store.get_disease_symptoms(disease_id)
    if isinstance(rows, dict):
        rows = rows.get("symptoms", [])
    names = []
    seen = set()
    for item in rows or []:
        name = _symptom_name(item)
        if name is not None and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def resolve(store, terms):
    """Ask E3 to convert typed terms to canonical names.

    Returns (matched_names, unknown_terms), both lists of str, order kept,
    duplicates removed.
    """
    res = store.resolve_symptoms(list(terms))
    if isinstance(res, dict):
        matched_raw = res.get("matched", [])
        unknown_raw = res.get("unknown", [])
    else:
        matched_raw, unknown_raw = res

    matched, seen = [], set()
    for item in matched_raw or []:
        name = _symptom_name(item)
        if name is not None and name not in seen:
            seen.add(name)
            matched.append(name)

    unknown, seen = [], set()
    for item in unknown_raw or []:
        text = item if isinstance(item, str) else _pick(item, "term", "name")
        if isinstance(text, str) and text not in seen:
            seen.add(text)
            unknown.append(text)
    return matched, unknown


def load_vocabulary(store):
    """Fetch canonical symptom names and synonym map from E3 if exposed."""
    vocab_fn = getattr(store, "get_vocabulary", None)
    if callable(vocab_fn):
        raw = vocab_fn()
        symptoms = [s for s in (_symptom_name(x) for x in raw.get("symptoms", [])) if s]
        synonyms = {
            str(k): str(v)
            for k, v in (raw.get("synonyms") or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        return sorted(set(symptoms)), synonyms
    list_fn = getattr(store, "list_symptoms", None)
    if callable(list_fn):
        symptoms = [s for s in (_symptom_name(x) for x in list_fn()) if s]
        return sorted(set(symptoms)), {}
    return None, {}