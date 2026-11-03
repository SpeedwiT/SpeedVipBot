"""Import another selling bot's backup into this bot (users, wallet balances, reseller panels).

    python -m app.tools.import_bot <file> [--dry-run]

`<file>` is a plain PostgreSQL dump (`*.sql`, the COPY form) or a SQLite file (`*.db`/`*.sqlite3`).
A custom-format PostgreSQL dump (`*.dump`, found inside the source's `*.tar.gz`) is converted to
plain SQL by the `vipbot import-bot` server command before it is passed here (the bot image ships no
pg client). `--dry-run` parses and reports the counts without writing anything.

Exit codes: 0 success, 1 error, 2 unrecognised/unsupported backup.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.config import Settings
from app.services import botimport as imp

EXIT_OK, EXIT_ERROR, EXIT_INVALID = 0, 1, 2


def _out(line: str = "") -> None:
    print(line, flush=True)


def _err(line: str) -> None:
    print(f"Error: {line}", file=sys.stderr, flush=True)


def _read_sqlite(path: Path) -> dict[str, list[dict]]:
    import sqlite3

    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        tables: dict[str, list[dict]] = {}
        for name in names:
            rows = con.execute(f'SELECT * FROM "{name}"').fetchall()  # noqa: S608 (name from sqlite_master)
            tables[name] = [dict(r) for r in rows]
        return tables
    finally:
        con.close()


def _load_tables(path: Path) -> dict[str, list[dict]]:
    suffix = path.suffix.lower()
    if suffix in (".sqlite3", ".sqlite", ".db"):
        return _read_sqlite(path)
    if suffix in (".sql", ".dump", ".txt"):
        return imp.parse_copy_dump(path.read_text(encoding="utf-8", errors="replace"))
    # unknown extension: try SQL text, then sqlite
    try:
        return imp.parse_copy_dump(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return _read_sqlite(path)


async def _open_app(config: Settings) -> Any:
    from redis.asyncio import Redis

    from app.core.context import build_app
    from app.db.session import create_engine, create_session_factory

    engine = create_engine(config)
    redis = Redis.from_url(config.redis_url())
    app = build_app(config, create_session_factory(engine), redis, queue=None)
    return app, engine


async def run(argv: Sequence[str], config: Settings) -> int:
    args = list(argv)
    dry = "--dry-run" in args
    positional = [a for a in args if not a.startswith("-")]
    if not positional:
        _err("usage: python -m app.tools.import_bot <file> [--dry-run]")
        return EXIT_ERROR
    path = Path(positional[0])
    if not path.is_file():
        _err(f"file not found: {path}")
        return EXIT_ERROR
    try:
        tables = _load_tables(path)
    except Exception as exc:
        _err(f"could not read the backup: {type(exc).__name__}: {exc}")
        return EXIT_INVALID
    if not imp.looks_like_reseller_bot(tables):
        _err("unrecognised backup: expected a reseller-selling bot (tables 'users' + 'reseller_panels').")
        _out("Tables found: " + ", ".join(sorted(tables)))
        return EXIT_INVALID
    _out(f"Source tables: users={len(tables.get('users', []))}, wallets={len(tables.get('wallets', []))}, "
         f"reseller_panels={len(tables.get('reseller_panels', []))}")
    app, engine = await _open_app(config)
    try:
        async with app.session_factory() as session:
            report = await imp.import_backup_tables(session, app, tables)
            if dry:
                await session.rollback()
                _out("DRY RUN — nothing was written.")
            else:
                await session.commit()
        _out(report.summary())
        _out("OK")
        return EXIT_OK
    except ValueError as exc:
        _err(str(exc))
        return EXIT_INVALID
    except Exception as exc:
        logging.getLogger(__name__).debug("import failed", exc_info=True)
        _err(f"{type(exc).__name__}: {exc}")
        return EXIT_ERROR
    finally:
        await app.close()
        try:
            await app.redis.aclose()
        except Exception:
            pass
        await engine.dispose()


def main(argv: Sequence[str] | None = None, *, config: Settings | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    if config is None:
        from app.config import get_settings
        config = get_settings()
    return asyncio.run(run(sys.argv[1:] if argv is None else argv, config))


if __name__ == "__main__":
    sys.exit(main())
