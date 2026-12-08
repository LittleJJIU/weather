import argparse
import json
from datetime import datetime
from pathlib import Path

from evaluation.core.config import load_config
from evaluation.core.reporting import write_comparison
from evaluation.regression import compare as compare_regression
from evaluation.evaluators import MODULES
from evaluation.runners.runner import failed_case_ids, run_evaluation


ROOT = Path(__file__).resolve().parent


def _items(value):
    return tuple(item for item in (value or "").split(",") if item)


def parser():
    root = argparse.ArgumentParser(prog="python -m evaluation")
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--module", default="all", help="all or comma-separated capability names")
    run.add_argument("--dataset", default="all", help="dataset path, directory, or all")
    run.add_argument("--mode", choices=("mock", "hybrid", "live"))
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--category", default="")
    run.add_argument("--tags", default="")
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--ablation", action="append", default=[])
    run.add_argument("--failed-from", type=Path)
    run.add_argument("--output", type=Path)
    run.add_argument("--allow-live", action="store_true")
    compare = commands.add_parser("compare")
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--absolute-threshold", type=float, default=0.0)
    compare.add_argument("--relative-threshold", type=float, default=0.0)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == "compare":
        result = compare_regression(args.baseline, args.candidate, {
            "absolute": args.absolute_threshold, "relative": args.relative_threshold})
        write_comparison(args.output, result)
        print(args.output)
        return 0
    modules = _items(args.module)
    if any(name != "all" and name not in MODULES for name in modules):
        raise SystemExit("unknown module")
    config = load_config(args.config, mode=args.mode, ablations=args.ablation)
    if config["mode"] == "live" and not args.allow_live:
        raise SystemExit("live evaluation requires --allow-live")
    if args.repeat < 1:
        raise SystemExit("--repeat must be positive")
    case_ids = failed_case_ids(args.failed_from) if args.failed_from else ()
    output = args.output or ROOT / "results/runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_evaluation(args.dataset, config, output, modules=modules,
                   categories=_items(args.category), tags=_items(args.tags),
                   repeats=args.repeat, case_ids=case_ids)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
