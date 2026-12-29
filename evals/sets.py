"""Look after the dev and regression sets (free: LangSmith and history.json only).

    python -m evals.sets status                                   # sizes, graduations due, flaky tests
    python -m evals.sets graduate --unit summary.answer           # every ready dev test -> regression
    python -m evals.sets graduate --unit summary.answer --test <id> [<id> ...]
    python -m evals.sets demote --unit summary.answer --test <id>  # regression -> dev (e.g. a bad seed)
    python -m evals.sets import --from-project sgx-workflow-dev    # one-off: V1's tests -> dev

A dev test is ready to graduate once it has passed every repetition in the last
GRADUATE_AFTER (2) dev checks (`python -m evals.regress --set dev`). Graduating is
your decision: the loop and the dev check only list the tests that are ready.
"""

import argparse

from . import config, datasets


def main() -> None:
    """Command line: status / graduate / demote / import (see the module docstring)."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="each unit's dev and regression tests, graduations due, flaky tests")
    for name, what in (("graduate", "move ready dev tests to the regression set"),
                       ("demote", "move regression tests back to the dev set")):
        s = sub.add_parser(name, help=what)
        s.add_argument("--unit", required=True, choices=sorted(config.REGRESSION_UNITS))
        s.add_argument("--test", nargs="+", required=(name == "demote"),
                       help="test (example) ids; graduate: default every ready test")
    imp = sub.add_parser("import", help="copy another project's tests into this project's dev set")
    imp.add_argument("--from-project", default="sgx-workflow-dev", help="default: V1's project, sgx-workflow-dev")
    args = p.parse_args()

    if args.cmd == "status":
        print("\n".join(datasets.describe_status(datasets.status())))
    elif args.cmd == "graduate":
        moved = datasets.graduate(args.unit, args.test)
        print(f"{args.unit}: {len(moved)} test(s) moved to the regression set" + (f": {', '.join(moved)}" if moved else
              f" (none ready: a test needs to pass every repetition in {config.GRADUATE_AFTER} dev checks in a row)"))
    elif args.cmd == "demote":
        moved = datasets.move(args.unit, args.test, config.DEV)
        print(f"{args.unit}: {len(moved)} test(s) moved to the dev set" + (f": {', '.join(moved)}" if moved else ""))
    else:
        out = datasets.import_project(args.from_project)
        print(f"Copied from {args.from_project} into {config.PROJECT}'s dev sets: "
              + (", ".join(f"{u} {n}" for u, n in out.items()) or "nothing new"))


if __name__ == "__main__":
    main()
