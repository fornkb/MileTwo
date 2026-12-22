"""Counts and seconds from the fault runs. Holds no customer data.

`python -m tests.faults.report` adds up the parts of the last run.
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parents[2] / "private" / "runs" / "faults"


def save(name: str, **numbers: Any) -> None:
    """Printed by pytest -s, and kept in an ignored folder."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    text = json.dumps(numbers, indent=2, sort_keys=True)
    (FOLDER / f"{name}.json").write_text(text + "\n", encoding="utf-8")
    print(f"\n{name}: {json.dumps(numbers, sort_keys=True)}")  # noqa: T201


def main() -> int:
    parts = [json.loads(path.read_text(encoding="utf-8")) for path in FOLDER.glob("t1_part*.json")]
    total: Counter[str] = Counter()
    for part in parts:
        for name, value in part.items():
            if isinstance(value, dict):
                total.update({f"{name}: {key}": count for key, count in value.items()})
            elif name != "seed":
                total[name] += value
    print(f"T1, {len(parts)} parts together:")  # noqa: T201
    for name, value in sorted(total.items()):
        print(f"  {name:<28} {value}")  # noqa: T201
    for path in sorted(FOLDER.glob("*.json")):
        if not path.name.startswith("t1_part"):
            values = json.loads(path.read_text(encoding="utf-8"))
            print(f"{path.stem}: {json.dumps(values)}")  # noqa: T201
    complete = total["bookings"] == total["parcels"] == total["messages"] == 1000
    return 0 if complete and not total["duplicates"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
