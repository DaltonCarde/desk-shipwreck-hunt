"""Run every offline self-test (or just the ones you name) and say which passed.

  python tests/run_all.py                  # all of them
  python tests/run_all.py hunt check_hits  # just test_hunt.py and test_check_hits.py

Each test runs on its own from the project folder, so it can import the scripts and find data\\ like a hunt does.
Nothing here touches the internet. Exits with an error code if any test fails (GitHub uses that for the badge).
"""
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def main(names):
    tests = sorted(HERE.glob("test_*.py"))
    if names:
        wanted = {n if n.startswith("test_") else f"test_{n}" for n in (Path(n).stem for n in names)}
        tests = [t for t in tests if t.stem in wanted]
        if missing := wanted - {t.stem for t in tests}:
            sys.exit(f"No such test: {', '.join(sorted(missing))}")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(HERE)]), "MPLBACKEND": "Agg"}
    failed = []
    for t in tests:
        start = time.time()
        r = subprocess.run([sys.executable, str(t)], cwd=ROOT, env=env, capture_output=True, text=True)
        ok = r.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {t.stem}  ({time.time() - start:.0f} s)", flush=True)
        if not ok:
            failed.append(t.stem)
            print("\n".join((r.stdout + r.stderr).strip().splitlines()[-25:]), "\n", flush=True)
    print(f"\n{len(tests) - len(failed)} of {len(tests)} tests passed." + (f" FAILED: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
