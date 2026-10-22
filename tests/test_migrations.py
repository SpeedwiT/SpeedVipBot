"""Alembic migrations: the Boolean rule, a clean upgrade/downgrade, and no drift from the models."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.base import Base

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "migrations" / "versions"
MIGRATION_DB = os.getenv("TEST_MIGRATION_DB", "vipbot_mig")


def _is_boolean_type(node: ast.AST) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return isinstance(target, ast.Attribute) and target.attr == "Boolean" or (
        isinstance(target, ast.Name) and target.id == "Boolean"
    )


def _default_ok(node: ast.AST) -> bool:
    """Only sa.text("TRUE") / sa.text("FALSE") (any case) are allowed for booleans."""
    if not (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "text"):
        return False
    return (
        len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and str(node.args[0].value).strip().upper() in {"TRUE", "FALSE"}
    )


def test_boolean_server_defaults_use_true_false():
    files = sorted(VERSIONS.glob("*.py"))
    assert files, "no migration files"
    problems: list[str] = []
    for file in files:
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            name = getattr(call.func, "attr", getattr(call.func, "id", ""))
            if name not in {"Column", "add_column", "alter_column"}:
                continue
            typed_boolean = any(_is_boolean_type(arg) for arg in call.args) or any(
                kw.arg in {"type_", "existing_type"} and _is_boolean_type(kw.value) for kw in call.keywords
            )
            if name == "add_column":
                typed_boolean = any(
                    isinstance(arg, ast.Call) and any(_is_boolean_type(a) for a in arg.args) for arg in call.args
                ) or typed_boolean
            if not typed_boolean:
                continue
            for kw in call.keywords:
                if kw.arg == "server_default" and not _default_ok(kw.value):
                    problems.append(f"{file.name}:{call.lineno}: {ast.unparse(kw.value)}")
            for arg in call.args:  # Column(..., server_default=...) nested in add_column
                if isinstance(arg, ast.Call):
                    for kw in arg.keywords:
                        if kw.arg == "server_default" and not _default_ok(kw.value):
                            problems.append(f"{file.name}:{arg.lineno}: {ast.unparse(kw.value)}")
    assert not problems, "Boolean server_default must be sa.text('TRUE'/'FALSE'):\n" + "\n".join(problems)


def _env(config) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        POSTGRES_HOST=config.postgres_host,
        POSTGRES_PORT=str(config.postgres_port),
        POSTGRES_USER=config.postgres_user,
        POSTGRES_PASSWORD=config.postgres_password.get_secret_value(),
        POSTGRES_DB=MIGRATION_DB,
    )
    return env


def _alembic(config, *args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=ROOT, env=_env(config), capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def _recreate_database(config) -> None:
    conn = await asyncpg.connect(
        host=config.postgres_host,
        port=config.postgres_port,
        user=config.postgres_user,
        password=config.postgres_password.get_secret_value(),
        database=config.postgres_db,
    )
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{MIGRATION_DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{MIGRATION_DB}"')
    finally:
        await conn.close()


async def test_upgrade_downgrade_and_no_drift(config):
    try:
        await _recreate_database(config)
    except (asyncpg.InsufficientPrivilegeError, OSError) as exc:  # pragma: no cover
        pytest.skip(f"cannot create a scratch database: {exc}")
    _alembic(config, "upgrade", "head")

    url = config.database_url.set(database=MIGRATION_DB)
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:

            def diff(sync_conn):
                context = MigrationContext.configure(sync_conn, opts={"compare_type": True})
                return compare_metadata(context, Base.metadata)

            changes = await conn.run_sync(diff)
    finally:
        await engine.dispose()
    assert changes == [], f"models and migrations differ: {changes}"

    _alembic(config, "downgrade", "base")
    _alembic(config, "upgrade", "head")
