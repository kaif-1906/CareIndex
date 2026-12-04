"""Engine 1 - scoring maths (BM25 and TF-IDF).

Pure functions, no I/O, so they can be checked by hand against a spreadsheet
(requirement FR4: worked example reproduced within 0.001).

Formulas (each disease is a "document", each symptom name a "term"):

    N      = number of diseases in the index
    n(t)   = number of diseases that contain symptom t
    dl(d)  = number of distinct symptoms of disease d
    avgdl  = mean of dl(d) over all diseases
    tf     = 1 for every (symptom, disease) pair that exists
             (a symptom is either present or absent)

BM25 (Lucene / "plus one" IDF, never negative even when a symptom is in
more than half of the diseases, which happens in this dataset):

    idf(t)       = ln( 1 + (N - n + 0.5) / (n + 0.5) )
    score(t, d)  = idf(t) * tf * (k1 + 1) / ( tf + k1 * (1 - b + b * dl/avgdl) )
    score(q, d)  = sum of score(t, d) over the query symptoms t that d has

TF-IDF (comparison mode):

    idf(t)       = ln( (1 + N) / (1 + n) ) + 1
    score(q, d)  = sum of tf * idf(t)
"""

import math

DEFAULT_K1 = 1.5
DEFAULT_B = 0.75


def check_params(k1, b):
    """Validate BM25 parameters. Raises ValueError on bad values."""
    if isinstance(k1, bool) or not isinstance(k1, (int, float)) or k1 < 0:
        raise ValueError("k1 must be a number >= 0")
    if isinstance(b, bool) or not isinstance(b, (int, float)) or not 0 <= b <= 1:
        raise ValueError("b must be a number between 0 and 1")


def bm25_idf(n_docs, doc_freq):
    """Inverse document frequency: rarer symptoms get a larger value."""
    return math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))


def bm25_term_score(idf, tf, doc_len, avg_len, k1=DEFAULT_K1, b=DEFAULT_B):
    """BM25 contribution of one symptom to one disease."""
    if avg_len <= 0:
        return 0.0
    norm = k1 * (1.0 - b + b * doc_len / avg_len)
    denom = tf + norm
    if denom == 0:
        return 0.0
    return idf * tf * (k1 + 1.0) / denom


def tfidf_idf(n_docs, doc_freq):
    """Smoothed IDF used by the TF-IDF comparison mode."""
    return math.log((1.0 + n_docs) / (1.0 + doc_freq)) + 1.0


def tfidf_term_score(idf, tf):
    return tf * idf
