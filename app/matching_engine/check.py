"""python -m app.matching_engine.check [engine]

Runs the contract checks on an engine without starting the website. `engine` is any value
the RESUMEDB_MATCH_ENGINE setting accepts ("builtin", "template", "package.module:MyEngine").
"""
import sys

from .errors import MatchEngineError
from .registry import load_engine
from .testing import run_contract_checks


def main(argv=None) -> int:
    spec = (argv if argv is not None else sys.argv[1:] or ["template"])[0]
    try:
        engine = load_engine(spec)
    except MatchEngineError as exc:
        print(f"FAIL  could not load '{spec}': {exc.message}")
        return 2
    problems = run_contract_checks(engine)
    if problems:
        print(f"FAIL  {engine.display_name} ({engine.engine_id} {engine.version})")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"PASS  {engine.display_name} ({engine.engine_id} {engine.version}) meets the contract")
    return 0


if __name__ == "__main__":
    sys.exit(main())
