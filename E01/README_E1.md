# Engine 01 - Index & Ranking (E1)

Owner: E1. Requirements covered: FR2 (normalisation, via E3), FR3, FR4, FR5, FR6, NFR1, NFR4.
Stack: Python 3.10+, standard library only, no internet.

## Stage status

| Stage | Task | Status | Where |
|---|---|---|---|
| 1 | Define E1 responsibilities | Done | this README |
| 2 | Read data from E3 (4 read-only functions) | Done | engine1/store_adapter.py |
| 3 | Build inverted index (postings, df, lengths, avg length) | Done | engine1/index.py |
| 4 | BM25 + TF-IDF scoring, ANY / ALL, top-k, tie-break by ID | Done | engine1/bm25.py, engine1/engine.py |
| 5 | Persistent index (temp file + os.replace + checksum) | Done | InvertedIndex.save / load |
| 6 | Tests | Done | tests/test_engine1.py |
| 7 | Integration with E2 / E4 | Pending team agreement | "Integration contract" below |

## Responsibility

Takes canonical symptoms and returns a ranked list of disease IDs with scores, best first.
It does not store disease details, does not display anything and never writes to medical.db.

## Files

    engine1/__init__.py        public imports
    engine1/engine.py          E1Engine: build / rebuild / load / start / search
    engine1/index.py           InvertedIndex: build, validate, to_bytes / from_bytes, save / load
    engine1/bm25.py            scoring formulas (pure functions)
    engine1/store_adapter.py   the only code that calls E3 (store.py)
    engine1/errors.py          exceptions
    engine1/__main__.py        command line check
    tests/test_engine1.py      unit tests (fake E3) + optional real-E3 test

## Formulas (agree with team: "standard BM25 settings")

    idf(t)      = ln(1 + (N - n + 0.5) / (n + 0.5))      N diseases, n diseases containing t
    score(t,d)  = idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / avgdl))
    k1 = 1.5, b = 0.75 (configurable), tf = 1 (symptom present or not)
    dl = symptoms of disease d, avgdl = mean dl
    TF-IDF mode: idf(t) = ln((1+N)/(1+n)) + 1, score = sum of idf

Ties are broken by disease ID ascending; scores are rounded to 9 decimals so equal scores tie exactly.

## Integration contract

Startup / after the database is rebuilt (E2 calls this):

    e1 = E1Engine(index_path="index.json")   # index_path optional
    e1.start()        # reload saved index if valid, else build from E3
    e1.rebuild()      # returns True/False; on failure the old index keeps serving
    e1.add_ready_listener(callback)          # callback(info) when an index becomes active

Search (E2 passes the user's request to E1; E4 never calls E1 directly):

    out = e1.search(["High Fever", "chills"], mode="ANY", method="bm25", k=10)

    out["ranked"]         [(31, 8.2), (5, 6.9)]   IDs and scores only, best first
    out["results"]        [{"rank", "disease_id", "score", "matched_symptoms"}]   (FR6)
    out["unknown"]        terms E3 did not recognise (for the interface)
    out["message"]        None, or a hint when nothing was recognised / matched
    out["index_version"]  first 12 chars of the index checksum

Nothing matches -> empty list (not an error). Bad input (wrong type, over-long term,
more than 50 terms, bad mode / method / k) -> ValueError. Searching before any index
exists -> IndexNotReadyError.

E2 publishing: `idx = e1.index; data = idx.to_bytes(); idx.checksum` gives the bytes and
checksum to validate and replace atomically; `E1Engine.load(path)` reloads a published file.
`InvertedIndex.save(path)` already does temp file + fsync + os.replace by itself.

## Run

    python -m unittest tests.test_engine1 -v
    python -m engine1 "high fever" chills --mode ANY --k 5     (needs E3's store.py + medical.db)
