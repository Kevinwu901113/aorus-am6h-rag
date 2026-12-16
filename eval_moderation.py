"""Run the local paired benchmark or audit a previous run without loading models."""
import argparse
from pathlib import Path

from evaltools.capture import ROOT, capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", type=Path, help="new results directory, Windows or Linux with NVIDIA CUDA")
    mode.add_argument("--check", type=Path, help="offline replay, defaults to reports/conservative/paired")
    parser.add_argument("--holdout", type=Path, help="use a separate on-only JSONL under eval_v2")
    parser.add_argument("--smoke", action="store_true", help="first scheduled case only")
    parser.add_argument("--write", action="store_true", help="update summary.json and metrics.csv on replay")
    args = parser.parse_args()
    if not args.run and (args.smoke or args.holdout):
        parser.error("--smoke and --holdout require --run")
    folder = args.run or args.check or ROOT / "reports/conservative/paired"
    if args.run:
        capture(folder, args.holdout, args.smoke)
    from evaltools.metrics import replay
    replay(folder, write=bool(args.run or args.write))


if __name__ == "__main__":
    main()
