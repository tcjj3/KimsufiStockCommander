from __future__ import annotations

import inspect
import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / "tests").glob("test_*.py"))

CHILD = r"""
import inspect
import runpy
import sys
from pathlib import Path

path = Path(sys.argv[1])
ns = runpy.run_path(str(path), run_name="__regression_discovery__")
found = []
for name, value in sorted(ns.items()):
    if not name.startswith("test_") or not callable(value):
        continue
    sig = inspect.signature(value)
    required = [
        p for p in sig.parameters.values()
        if p.default is inspect._empty
        and p.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    ]
    if required:
        raise AssertionError(
            f"{path.name}:{name} has required parameters and cannot be executed "
            f"by the standalone regression harness: {required}"
        )
    found.append(name)
    value()

print(f"discovered functions OK: {path.name} ({len(found)} test_* functions)")
"""

def main() -> int:
    failures: list[str] = []
    for path in FILES:
        print(f"=== discovered {path.name} ===", flush=True)
        proc = subprocess.run(
            [sys.executable, "-c", CHILD, str(path)],
            cwd=ROOT,
            text=True,
        )
        if proc.returncode != 0:
            failures.append(path.name)
    if failures:
        raise SystemExit("Discovered-function regressions failed: " + ", ".join(failures))
    print(f"discovered-function regression sweep: OK ({len(FILES)} files)")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
