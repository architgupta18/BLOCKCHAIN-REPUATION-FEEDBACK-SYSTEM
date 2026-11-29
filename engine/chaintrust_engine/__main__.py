"""Run the attack simulator from the command line.

    python -m chaintrust_engine --seeds 30 --out results.json
    python -m chaintrust_engine --experiment sybil --seeds 5
"""

import argparse
import json
import sys
import time

from . import simulator


def main(argv=None):
    ap = argparse.ArgumentParser(description="ChainTrust attack simulator")
    ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--experiment", choices=["all", "sybil", "collusion", "whitewash", "clean", "stress"], default="all")
    ap.add_argument("--out", default=None, help="write JSON results to this file")
    args = ap.parse_args(argv)

    t0 = time.time()
    log = lambda m: print(f"[{time.time() - t0:6.1f}s] {m}", file=sys.stderr)
    if args.experiment == "all":
        res = simulator.run_all(args.seeds, progress=log)
    else:
        res = getattr(simulator, f"run_{args.experiment}")(args.seeds, progress=log)

    text = json.dumps(res, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
        log(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
