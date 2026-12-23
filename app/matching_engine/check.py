"""python -m app.matching_engine.check [engine]

Runs the contract checks on an engine without starting the website. `engine` is any value
the RESUMEDB_MATCH_ENGINE setting accepts ("builtin", "template", "package.module:MyEngine").
"""
import sys

from .errors import MatchEngineError
from .registry import engine_info, load_engine
from .testing import run_contract_checks


def main(argv=None) -> int:
    spec = (argv if argv is not None else sys.argv[1:] or ["template"])[0]
    try:
        engine = load_engine(spec, check=False)
        info = engine_info(engine)
    except MatchEngineError as exc:
        print(f"FAIL  could not load '{spec}': {exc.message}")
        return 2
    problems = run_contract_checks(engine)
    if problems:
        print(f"FAIL  {info.display_name} ({info.engine_id} {info.version})")
        for p in problems:
            print("  - " + p)
        return 1
    print(f"PASS  {info.display_name} ({info.engine_id} {info.version}) meets the contract")
    return 0


if __name__ == "__main__":
    sys.exit(main())
