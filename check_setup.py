"""
check_setup.py
Run this after Step 0 to verify all required tools are installed.

Usage:
    python check_setup.py
"""

import shutil
import subprocess
import sys


CHECKS = [
    ("python",  ["python", "--version"]),
    ("ffmpeg",  ["ffmpeg", "-version"]),
]

OPTIONAL = [
    ("piper",   ["piper", "--version"]),
]


def run(cmd: list[str]) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10
        )
        first_line = (result.stdout or result.stderr or "").splitlines()[0]
        return result.returncode == 0, first_line
    except FileNotFoundError:
        return False, "not found"
    except Exception as e:
        return False, str(e)


def main():
    print("\n── Required tools ──────────────────────────────────────")
    all_ok = True
    for name, cmd in CHECKS:
        ok, msg = run(cmd)
        status = "✅" if ok else "❌"
        print(f"  {status}  {name:10s}  {msg}")
        if not ok:
            all_ok = False

    print("\n── Optional tools ──────────────────────────────────────")
    for name, cmd in OPTIONAL:
        ok, msg = run(cmd)
        status = "✅" if ok else "⚠️ "
        print(f"  {status}  {name:10s}  {msg}")

    print("\n── Python packages ─────────────────────────────────────")
    packages = [
        "dotenv", "yaml", "apscheduler", "telegram",
        "googleapiclient", "scenedetect", "moviepy",
        "PIL", "edge_tts", "praw", "fastapi", "groq",
    ]
    for pkg in packages:
        try:
            __import__(pkg)
            print(f"  ✅  {pkg}")
        except ImportError:
            print(f"  ❌  {pkg}  (run: pip install -r requirements.txt)")
            all_ok = False

    print()
    if all_ok:
        print("✅  All checks passed. Ready to move to Step 1!\n")
    else:
        print("❌  Some checks failed. Fix the issues above first.\n")
        sys.exit(1)


if __name__ == "__main__":
    main()

