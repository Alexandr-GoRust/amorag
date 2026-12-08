"""Smoke tests."""
import subprocess
import sys
import os


def test_cli_help():
    r = subprocess.run(
        [sys.executable, "-m", "amorag", "--help"],
        capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ""},
    )
    assert r.returncode == 0
    assert "add" in r.stdout
    assert "search" in r.stdout
    assert "count" in r.stdout


def test_count_command():
    r = subprocess.run(
        [sys.executable, "-m", "amorag", "count"],
        capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ""},
    )
    assert r.returncode == 0
    assert "facts" in r.stdout


if __name__ == "__main__":
    test_cli_help()
    print("OK: cli help")
    test_count_command()
    print("OK: count")
