"""Compile the bot's Python sources to native extension modules (Cython) and remove the sources.

Used when building the image delivered to customers (`Dockerfile`, target `protected`), so a customer's
server holds no readable source code. Usage:

    python scripts/protect.py <project dir> [--keep-sources] [--jobs N]

Every `app/**/*.py` is compiled in place to `<module>.cpython-XY-<arch>.so`; then the `.py` files, the C files
and the build directory are deleted. Modules listed in KEEP stay as source (none by default).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

KEEP: set[str] = set()  # paths relative to the project, e.g. "app/__init__.py"

DIRECTIVES = {
    "language_level": 3,
    "binding": True,  # keeps inspect.signature() working (aiogram passes handler arguments by name)
    "annotation_typing": False,  # annotations are left to the libraries (SQLAlchemy, pydantic)
    "always_allow_keywords": True,
    "embedsignature": False,
    "emit_code_comments": False,  # no source lines copied into the generated C
}


def sources(root: Path) -> list[Path]:
    return sorted(p for p in (root / "app").rglob("*.py") if str(p.relative_to(root)) not in KEEP)


def compile_all(root: Path, jobs: int) -> list[Path]:
    from Cython.Build import cythonize
    from setuptools import Distribution, Extension
    from setuptools.command.build_ext import build_ext

    files = sources(root)
    extensions = []
    for path in files:
        rel = path.relative_to(root).with_suffix("")
        parts = list(rel.parts)
        extensions.append(Extension(".".join(parts), [str(path.relative_to(root))]))
    cwd = Path.cwd()
    os.chdir(root)
    try:
        modules = cythonize(extensions, compiler_directives=DIRECTIVES, nthreads=jobs, quiet=True,
                            build_dir="build/cython")
        dist = Distribution({"ext_modules": modules, "script_name": "protect.py"})
        command = build_ext(dist)
        command.inplace = True
        command.parallel = jobs
        command.build_temp = "build/temp"
        command.ensure_finalized()
        command.run()
    finally:
        os.chdir(cwd)
    return files


def clean(root: Path, files: list[Path]) -> None:
    for path in files:
        built = list(path.parent.glob(path.stem + ".*.so")) + list(path.parent.glob(path.stem + ".*.pyd"))
        if not built:
            raise SystemExit(f"not compiled: {path}")
        path.unlink()
        path.with_suffix(".c").unlink(missing_ok=True)
    for cache in root.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    shutil.rmtree(root / "build", ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--keep-sources", action="store_true")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    args = parser.parse_args()
    root = args.root.resolve()
    files = compile_all(root, args.jobs)
    if not args.keep_sources:
        clean(root, files)
    left = [p for p in (root / "app").rglob("*.py")]
    print(f"compiled {len(files)} modules; {len(left)} source files left", file=sys.stderr)


if __name__ == "__main__":
    main()
