import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .main import create_app

OPENAPI_PATH = Path(__file__).resolve().parents[2] / "openapi.json"


def render() -> str:
    app = create_app(Settings(database_url="sqlite:///./openapi-export.db"))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def _normalise(text: str) -> str:
    return json.dumps(json.loads(text), indent=2, sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m reservation_api.export_openapi")
    parser.add_argument("--check", action="store_true", help="fail if the file on disk is stale")
    parser.add_argument("--output", type=Path, default=OPENAPI_PATH)
    args = parser.parse_args(argv)

    generated = render()
    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.exists() else ""
        if not current or _normalise(current) != _normalise(generated):
            print(f"{args.output} is out of date; regenerate it without --check", file=sys.stderr)
            return 1
        return 0
    args.output.write_text(generated, encoding="utf-8")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
