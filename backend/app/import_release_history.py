"""Register the reviewed fixed archive snapshot and run its M4 historical replay."""

import argparse
import json
from pathlib import Path

from app.database import session_scope
from app.services.release_history import ReleaseSnapshot, register_archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    snapshot = ReleaseSnapshot.model_validate_json(args.snapshot.read_text(encoding="utf-8"))
    with session_scope() as db, db.begin():
        dataset, backtest = register_archive(db, snapshot)
    print(json.dumps(
        {"dataset": dataset.model_dump(mode="json"), "backtest": backtest.model_dump(mode="json")},
        ensure_ascii=False, indent=2,
    ))


if __name__ == "__main__":
    main()
