"""Command line check:  python -m engine1 "high fever" chills --mode ANY --k 5

Run from the CareIndex folder so that E3's store.py can be imported.
"""

import argparse
import json
import sys
import time

from . import E1Engine, MODES, METHODS


def main(argv=None):
    p = argparse.ArgumentParser(prog="engine1", description="E1 search from the command line")
    p.add_argument("symptoms", nargs="+", help="symptom terms (quote multi-word terms)")
    p.add_argument("--mode", choices=MODES, default="ANY")
    p.add_argument("--method", choices=METHODS, default="bm25")
    p.add_argument("--k", type=int, default=5)
    p.add_argument("--k1", type=float, default=None)
    p.add_argument("--b", type=float, default=None)
    p.add_argument("--db", default=None, help="path of medical.db (default: project root)")
    p.add_argument("--index", default=None, help="optional path of a persistent index file")
    args = p.parse_args(argv)

    sys.path.insert(0, ".")
    e1 = E1Engine(index_path=args.index, db_path=args.db)
    t0 = time.perf_counter()
    e1.start()
    build_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    out = e1.search(args.symptoms, mode=args.mode, method=args.method,
                    k=args.k, k1=args.k1, b=args.b)
    search_ms = (time.perf_counter() - t0) * 1000

    print(json.dumps(out, indent=2))
    print(f"\nindex ready in {build_ms:.1f} ms | search {search_ms:.1f} ms | {e1.info()}",
          file=sys.stderr)


if __name__ == "__main__":
    main()