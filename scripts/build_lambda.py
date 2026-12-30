"""Build the Lambda deployment package: build/lambda.zip

    python scripts/build_lambda.py

The zip contains the app's core modules (no GUI) plus the packages from
requirements-lambda.txt, downloaded as Linux wheels so the package works on AWS
even when you build it on Windows. boto3 is already included in the Lambda
runtime, so it isn't bundled.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
PKG = BUILD / "lambda"
ZIP = BUILD / "lambda.zip"
PYTHON_VERSION = "3.13"           # keep in sync with `runtime` in infra/lambda.tf
PLATFORM = "manylinux2014_x86_64"  # keep in sync with `architectures` in infra/lambda.tf

CORE_MODULES = [
    "lambda_handler.py", "service.py", "storage.py", "prices.py",
    "analysis.py", "emailer.py", "helsinki_tz.py",
]


def main() -> None:
    shutil.rmtree(PKG, ignore_errors=True)
    PKG.mkdir(parents=True)

    print("Installing dependencies for Lambda (Linux, Python %s)…" % PYTHON_VERSION)
    subprocess.check_call([
        sys.executable, "-m", "pip", "install", "--quiet",
        "-r", str(ROOT / "requirements-lambda.txt"),
        "--target", str(PKG),
        "--platform", PLATFORM, "--implementation", "cp",
        "--python-version", PYTHON_VERSION, "--only-binary=:all:",
        "--upgrade",
    ])

    for name in CORE_MODULES:
        shutil.copy2(ROOT / name, PKG / name)

    if ZIP.exists():
        ZIP.unlink()
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(PKG.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                zf.write(path, path.relative_to(PKG).as_posix())
    print(f"Built {ZIP.relative_to(ROOT)} ({ZIP.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
