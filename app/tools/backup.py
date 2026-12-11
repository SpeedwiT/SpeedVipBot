"""Backup command-line tool (English output), used by the `SpeediT` server CLI.

    python -m app.tools.backup create [--source cli] [--send]   last line: "OK <absolute path> <size bytes>"
    python -m app.tools.backup list                             "name<TAB>size<TAB>created_iso", newest first
    python -m app.tools.backup inspect <file>                   human summary; exit 2 if invalid
    python -m app.tools.backup restore <file> --yes             full restore; prints per-table counts
    python -m app.tools.backup prune --keep N                   deletes older files, prints them
    python -m app.tools.backup auto [--enable|--disable] [--interval HOURS] [--keep N] [--send on|off]

Exit codes: 0 success, 1 error, 2 invalid/corrupt backup. Paths may be absolute or relative to
BACKUP_DIR (default /app/backups).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from typing import Any

from app.config import Settings
from app.services import backup as svc

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INVALID = 2

SOURCES = ("cli", "bot", "auto")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # usage errors -> exit 1 (2 means "invalid backup")
        self.print_usage(sys.stderr)
        print(f"Error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m app.tools.backup", description="SpeedVipBot backups")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    create = sub.add_parser("create", help="create a backup now")
    create.add_argument("--source", default="cli", choices=SOURCES)
    create.add_argument("--send", action="store_true", help="send the file to the backup destination on Telegram")

    sub.add_parser("list", help="list backup files, newest first")

    inspect = sub.add_parser("inspect", help="validate a backup file and show its summary")
    inspect.add_argument("file")

    restore = sub.add_parser("restore", help="replace ALL data with a backup")
    restore.add_argument("file")
    restore.add_argument("--yes", action="store_true", help="confirm that all current data is replaced")

    prune = sub.add_parser("prune", help="delete older backup files")
    prune.add_argument("--keep", type=int, required=True)

    auto = sub.add_parser("auto", help="show or change the automatic-backup settings")
    toggle = auto.add_mutually_exclusive_group()
    toggle.add_argument("--enable", action="store_true")
    toggle.add_argument("--disable", action="store_true")
    auto.add_argument("--interval", type=int, metavar="HOURS")
    auto.add_argument("--keep", type=int)
    auto.add_argument("--send", choices=("on", "off"))
    return parser


def _out(line: str = "") -> None:
    print(line, flush=True)


def _err(line: str) -> None:
    print(f"Error: {line}", file=sys.stderr, flush=True)


async def _open_app(config: Settings) -> Any:
    from redis.asyncio import Redis

    from app.core.context import build_app
    from app.db.session import create_engine, create_session_factory

    engine = create_engine(config)
    redis = Redis.from_url(config.redis_url())
    app = build_app(config, create_session_factory(engine), redis, queue=None)
    return app, engine


async def _close_app(app: Any, engine: Any) -> None:
    await app.close()
    try:
        await app.redis.aclose()
    except Exception:
        pass
    await engine.dispose()


def _print_manifest(manifest: svc.Manifest) -> None:
    _out(f"File:            {manifest.path}")
    _out(f"Size:            {manifest.size} bytes ({svc.human_size(manifest.size)})")
    _out(f"Created (UTC):   {manifest.created_at.isoformat()}")
    _out(f"Source:          {manifest.source}")
    _out(f"Bot version:     {manifest.app_version}")
    _out(f"Schema revision: {manifest.alembic_revision}")
    _out(f"Format version:  {manifest.format_version}")
    _out(f"Key fingerprint: {manifest.key_fingerprint}")
    _out(f"Total rows:      {manifest.rows}")
    width = max((len(name) for name in manifest.tables), default=5)
    for name, rows in manifest.tables.items():
        _out(f"  {name:<{width}}  {rows}")
    _out("This file is confidential (it contains the encryption key); do not share it.")


async def _create(config: Settings, args: argparse.Namespace) -> int:
    app, engine = await _open_app(config)
    try:
        info = await svc.create_backup(app, source=args.source)
        _out(f"Backup created: {info.name} ({svc.human_size(info.size)}, {info.rows} rows)")
        if args.send:
            from app.bot_setup import create_bot
            from app.jobs.backup import deliver

            bot = create_bot(app)
            try:
                result = await deliver(app, bot, info, await svc.destination_chats(app))
            finally:
                await bot.session.close()
            if result.too_big:
                _out("Not sent: the file is larger than the Telegram upload limit (kept on the server).")
            else:
                _out(f"Sent to {len(result.sent_to)} chat(s); failed: {len(result.failed)}.")
        _out(f"OK {info.path.resolve()} {info.size}")
        return EXIT_OK
    finally:
        await _close_app(app, engine)


def _list(config: Settings) -> int:
    for item in svc.list_backups(config.backup_dir):
        _out(f"{item.name}\t{item.size}\t{item.created_at.isoformat()}")
    return EXIT_OK


def _inspect(config: Settings, args: argparse.Namespace) -> int:
    manifest = svc.inspect_backup_sync(svc.resolve_path(config.backup_dir, args.file))
    _out("Valid SpeedVipBot backup.")
    _print_manifest(manifest)
    return EXIT_OK


async def _restore(config: Settings, args: argparse.Namespace) -> int:
    if not args.yes:
        _err("restore replaces ALL current data; add --yes to confirm")
        return EXIT_ERROR
    path = svc.resolve_path(config.backup_dir, args.file)
    app, engine = await _open_app(config)
    try:
        report = await svc.restore_backup(app, path, progress=lambda step: _out(f"... {step}"))
    finally:
        await _close_app(app, engine)
    _out(f"Restored {path.name} (created {report.manifest.created_at.isoformat()}) in {report.seconds}s")
    width = max((len(name) for name in report.tables), default=5)
    for name, rows in report.tables.items():
        _out(f"  {name:<{width}}  {rows}")
    _out(f"Total rows: {report.rows}")
    if report.reencrypted or report.reencrypt_failed:
        _out(f"Secrets re-encrypted with the current key: {report.reencrypted} (failed: {report.reencrypt_failed})")
    if report.safety_backup:
        _out(f"Safety backup of the previous data: {report.safety_backup.name}")
    _out("OK")
    return EXIT_OK


def _prune(config: Settings, args: argparse.Namespace) -> int:
    if args.keep < 1:
        _err("--keep must be at least 1")
        return EXIT_ERROR
    deleted = svc.prune(config.backup_dir, args.keep)
    for path in deleted:
        _out(f"Deleted {path.name}")
    _out(f"Deleted {len(deleted)} file(s); kept the newest {args.keep}.")
    return EXIT_OK


async def _auto(config: Settings, args: argparse.Namespace) -> int:
    from app.services.settings import K

    if args.interval is not None and not 1 <= args.interval <= 168:
        _err("--interval must be between 1 and 168 hours")
        return EXIT_ERROR
    if args.keep is not None and not 1 <= args.keep <= 100:
        _err("--keep must be between 1 and 100")
        return EXIT_ERROR
    app, engine = await _open_app(config)
    try:
        changed = False
        if args.enable or args.disable:
            await app.settings.set(K.BACKUP_AUTO_ENABLED, bool(args.enable))
            changed = True
        if args.interval is not None:
            await app.settings.set(K.BACKUP_INTERVAL_HOURS, args.interval)
            changed = True
        if args.keep is not None:
            await app.settings.set(K.BACKUP_KEEP, args.keep)
            changed = True
        if args.send is not None:
            await app.settings.set(K.BACKUP_SEND, args.send == "on")
            changed = True
        values = await app.settings.get_many(
            K.BACKUP_AUTO_ENABLED, K.BACKUP_INTERVAL_HOURS, K.BACKUP_KEEP, K.BACKUP_SEND, K.BACKUP_CHAT_ID, K.BACKUP_LAST_AT
        )
    finally:
        await _close_app(app, engine)
    if changed:
        _out("Automatic-backup settings updated.")
    _out(f"enabled: {'yes' if values[K.BACKUP_AUTO_ENABLED] else 'no'}")
    _out(f"interval_hours: {values[K.BACKUP_INTERVAL_HOURS]}")
    _out(f"keep: {values[K.BACKUP_KEEP]}")
    _out(f"send: {'on' if values[K.BACKUP_SEND] else 'off'}")
    _out(f"destination: {values[K.BACKUP_CHAT_ID] or 'admins'}")
    _out(f"last_backup: {values[K.BACKUP_LAST_AT] or 'never'}")
    return EXIT_OK


async def run(argv: Sequence[str], config: Settings) -> int:
    """Run one command (async entry point, also used by tests inside a running event loop)."""
    try:
        args = build_parser().parse_args(list(argv))
    except SystemExit as exc:  # --help or a usage error
        return int(exc.code or 0)
    try:
        if args.command == "create":
            return await _create(config, args)
        if args.command == "list":
            return _list(config)
        if args.command == "inspect":
            return _inspect(config, args)
        if args.command == "restore":
            return await _restore(config, args)
        if args.command == "prune":
            return _prune(config, args)
        if args.command == "auto":
            return await _auto(config, args)
    except svc.BackupError as exc:
        _err(exc.english)
        return EXIT_INVALID if exc.invalid else EXIT_ERROR
    except Exception as exc:  # database/Redis down, permissions, ...
        logging.getLogger(__name__).debug("backup tool failed", exc_info=True)
        _err(f"{type(exc).__name__}: {exc}")
        return EXIT_ERROR
    return EXIT_ERROR  # pragma: no cover


def main(argv: Sequence[str] | None = None, *, config: Settings | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    if config is None:
        try:
            from app.config import get_settings

            config = get_settings()
        except Exception as exc:
            _err(f"invalid configuration (.env): {exc}")
            return EXIT_ERROR
    return asyncio.run(run(sys.argv[1:] if argv is None else argv, config))


if __name__ == "__main__":
    sys.exit(main())
