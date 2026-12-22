"""Run every test suite.

Needs a Python with aiohttp and PyYAML, e.g. a ComfyUI venv:
    <StabilityMatrix>/Data/Packages/ComfyUI/venv/Scripts/python.exe tests/run_all.py
The JavaScript tests need Node 20+ on PATH.

Throwaway files go into tests/out/run (ignored by git), not this PC's temp folder, and the suites
see none of this PC's own settings: the temp, app-data and home folders are pointed there for
them, unless they already point inside tests/out. A suite that runs longer than its time limit
(SMF_TEST_TIMEOUT seconds, 900 by default) counts as failed.
"""
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
RUN = os.path.join(OUT, "run")
TIMEOUT = float(os.environ.get("SMF_TEST_TIMEOUT") or 900)
SLOW = {"test_ui.py": 2.0}  # the browser scenes get twice the limit
# a real key must never reach a test run (the plugin reads both), nor this PC's list of extra addresses
NOT_FOR_TESTS = ("CIVITAI_API_KEY", "HF_TOKEN", "SMF_ALLOWED_HOSTS")
TEMP = ("TEMP", "TMP", "TMPDIR")
HOME = {"APPDATA": "appdata", "LOCALAPPDATA": "localappdata", "USERPROFILE": "home", "HOME": "home"}


def inside(path: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), OUT]) == OUT
    except ValueError:  # another drive
        return False


env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")  # test names use → and ✓
for k in NOT_FOR_TESTS:
    env.pop(k, None)
ours = not all(inside(env.get(k) or "") for k in ("TEMP", "TMP")) if os.name == "nt" else not inside(env.get("TMPDIR") or "")
if ours:  # (a run that set its own folders inside tests/out keeps them)
    for k in TEMP:
        env[k] = os.path.join(RUN, "tmp")
    os.makedirs(env["TEMP"], exist_ok=True)
browser_env = dict(env)  # the browser test: Edge needs the real profile folders, so only its temp folder moves
for k, sub in HOME.items():
    if not inside(env.get(k) or ""):
        env[k] = os.path.join(RUN, sub)
        os.makedirs(env[k], exist_ok=True)

failed, skipped = [], []


def run(cmd: list, name: str, e: dict) -> None:
    limit = TIMEOUT * SLOW.get(name, 1.0)
    try:
        r = subprocess.run(cmd, cwd=HERE, env=e, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=limit)
    except subprocess.TimeoutExpired:
        print(f"FAIL {name}: no end after {limit:.0f} s, stopped")
        failed.append(name)
        return
    lines = (r.stdout + r.stderr).strip().splitlines()
    fails = [l for l in lines if l.startswith("FAIL ")]
    passed = sum(l.startswith("PASS") for l in lines)
    skips = [l for l in lines if l.startswith("SKIP")]
    if r.returncode == 0 and not passed and skips:  # nothing ran: not the same as "ok"
        print(f"skip {name}: {skips[0][5:].strip()}")
        skipped.append(name)
        return
    print(f"{'ok  ' if r.returncode == 0 else 'FAIL'} {name}: {passed} passed, {len(fails)} failed")
    for l in fails + ([l for l in lines[-15:] if "Error" in l or "Traceback" in l] if r.returncode else []):
        print("     ", l)
    if r.returncode and not fails:
        for l in lines[-10:]:
            print("     ", l)
    if r.returncode and os.environ.get("CI"):  # GitHub: the whole output, to see why
        for l in lines[-60:]:
            print("      |", l)
    if r.returncode:
        failed.append(name)


for t in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
    name = os.path.basename(t)
    run([sys.executable, t], name, browser_env if name == "test_ui.py" else env)

node = shutil.which("node")
for t in sorted(glob.glob(os.path.join(HERE, "test_*.mjs"))):
    name = os.path.basename(t)
    if not node:
        print(f"skip {name}: node not found")
        skipped.append(name)
        continue
    run([node, t], name, env)

if not node and os.environ.get("CI"):  # on GitHub a missing Node is a broken setup, not a reason to skip
    failed.append("the JavaScript suites (node not found)")
if ours and not failed:
    shutil.rmtree(os.path.join(RUN, "tmp"), ignore_errors=True)  # only the folder this run made for itself
note = f" ({len(skipped)} skipped: {', '.join(skipped)})" if skipped else ""
print(f"\nALL SUITES PASSED{note}" if not failed else f"\nFAILED: {', '.join(failed)}{note}")
sys.exit(1 if failed else 0)
