"""Server CLI `scripts/vipbot`: driven through its numeric menus with stub binaries (no real Docker).

`docker`, `curl`, `apt-get` and `systemctl` are replaced by small stub programs on PATH that log
their arguments and print canned output. The update tests use real git with local repositories.
The helpers here are shared with tests/test_install.py.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
VIPBOT = ROOT / "scripts" / "vipbot"
INSTALL = ROOT / "install.sh"

OLD_TOKEN = "123456789:AAEexampleTokenForTestsOnly0123456789"
NEW_TOKEN = "987654321:BBFnewTokenForTheCliTests_abcdefghij-XYZ"
PG_PASSWORD = "pg-secret-0123456789abcdef"
REDIS_PASSWORD = "redis-secret-0123456789abcdef"
SECRET_KEY = Fernet.generate_key().decode()
AI_KEY = "sk-or-v1-" + "a1b2c3d4" * 8

FAKE_DOCKER = r"""#!{python}
import json, os, sys, time

args = sys.argv[1:]
state = os.environ["FAKE_STATE"]
with open(os.path.join(state, "docker.log"), "a") as fh:
    fh.write(json.dumps(args) + "\n")


def fail(msg="Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"):
    sys.stderr.write(msg + "\n")
    sys.exit(1)


if os.environ.get("FAKE_DOCKER_MODE") == "fail":
    fail()
if not args:
    fail("usage")
if args[0] == "compose":
    rest = args[1:]
    while rest and rest[0] in ("--project-directory", "-f"):
        rest = rest[2:]
    cmd, rest = rest[0], rest[1:]
    if os.environ.get("FAKE_COMPOSE_FAIL") == cmd:
        fail("compose " + cmd + " failed")
    if cmd == "version":
        print("2.29.7" if "--short" in rest else "Docker Compose version v2.29.7")
    elif cmd == "ps":
        if "-q" in rest:
            print("cid_bot" if "bot" in rest else "cid_postgres\ncid_redis\ncid_bot\ncid_worker")
        elif any("ExitCode" in a for a in rest):
            print("migrate exited 0\npostgres running 0\nredis running 0\nbot running 0\nworker running 0")
        else:
            print("SERVICE    STATE     STATUS")
            print("bot        running   Up 2 hours")
            print("migrate    exited    Exited (0) 2 hours ago")
            print("postgres   running   Up 2 hours (healthy)")
            print("redis      running   Up 2 hours (healthy)")
            print("worker     running   Up 2 hours")
    elif cmd == "exec":
        i = 0
        while rest[i].startswith("-"):
            i += 2 if rest[i] in ("-e", "--env", "-u", "--user", "-w", "--workdir") else 1
        service, command = rest[i], rest[i + 1:]
        prog = command[0]
        if prog == "pg_dump":
            if os.environ.get("FAKE_PGDUMP_FAIL"):
                fail("pg_dump: error: connection to server on socket failed")
            sys.stdout.write("--\n-- PostgreSQL database dump\n--\n\nCREATE TABLE demo (id integer);\n")
        elif prog == "psql":
            if "-Atc" in command:
                print("8473 kB")
            else:
                with open(os.path.join(state, "restored.sql"), "w") as fh:
                    fh.write(sys.stdin.read())
        elif prog == "redis-cli":
            with open(os.path.join(state, "redis_args.json"), "w") as fh:
                json.dump(command, fh)
            print(int(time.time()) - 12)
        else:
            fail("unexpected exec " + prog)
    elif cmd in ("up", "down", "stop", "start", "build", "restart", "logs", "pull", "rm"):
        pass
    else:
        fail("unknown compose command " + cmd)
elif args[0] == "version":
    print("27.3.1")
elif args[0] == "stats":
    print("NAME                CPU %     MEM USAGE / LIMIT     MEM %     NET I/O         PIDS")
    print("speedvipbot-bot-1   0.52%     95.1MiB / 1.9GiB      4.81%     1.2MB / 900kB   5")
elif args[0] == "pull":
    daemon = os.environ.get("VIPBOT_DOCKER_DAEMON_JSON", "")
    mirrored = bool(daemon) and os.path.exists(daemon) and "registry-mirrors" in open(daemon).read()
    if os.environ.get("FAKE_DOCKER_PULL_FAIL") and not mirrored:
        fail("Error response from daemon: toomanyrequests: You have reached your pull rate limit.")
    print("docker.io/library/hello-world:latest")
elif args[0] in ("image", "info"):
    pass
elif args[0] == "volume":
    sys.exit(1)
elif args[0] == "inspect":
    print("running 0")
else:
    fail("unknown docker command " + args[0])
"""

FAKE_CURL = r"""#!{python}
import json, os, re, sys

argv = sys.argv[1:]
state = os.environ["FAKE_STATE"]
config = sys.stdin.read() if "-K" in argv and argv[argv.index("-K") + 1] == "-" else ""
url = None
headers = []
for line in config.splitlines():
    m = re.match(r'\s*(url|header)\s*=\s*"(.*)"\s*$', line)
    if m and m.group(1) == "url":
        url = m.group(2)
    elif m:
        headers.append(m.group(2))
if url is None:
    url = next((a for a in argv if a.startswith("http")), "")
forms = {}
for i, a in enumerate(argv):
    if a in ("--form-string", "-F"):
        key, _, value = argv[i + 1].partition("=")
        forms[key] = value
with open(os.path.join(state, "curl.log"), "a") as fh:
    fh.write(json.dumps({"argv": argv, "url": url, "headers": headers, "forms": forms}) + "\n")
if os.environ.get("FAKE_CURL_OFFLINE"):
    sys.stderr.write("curl: (7) Failed to connect\n")
    if "-w" in argv:
        sys.stdout.write("\n000")
    sys.exit(7)
code, body = 404, {"ok": False, "description": "Not Found"}
m = re.search(r"/bot([^/]+)/(\w+)$", url)
if m:
    token, method = m.groups()
    bad = [t for t in os.environ.get("FAKE_TG_BAD_TOKENS", "").split(",") if t]
    if token in bad:
        code, body = 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
    elif method == "getMe":
        code, body = 200, {"ok": True, "result": {"id": 1, "is_bot": True, "username": "FakeVipBot"}}
    elif method == "sendDocument":
        blocked = os.environ.get("FAKE_TG_BLOCKED", "").split(",")
        if forms.get("chat_id") in blocked:
            code, body = 403, {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"}
        else:
            code, body = 200, {"ok": True, "result": {"message_id": 7}}
elif url.endswith("/api/v1/key"):
    if os.environ.get("FAKE_OR_BAD"):
        code, body = 401, {"error": {"message": "No auth credentials found", "code": 401}}
    else:
        code, body = 200, {"data": {"label": "sk-or-v1-a1b...", "limit": None}}
sys.stdout.write(json.dumps(body, separators=(",", ":")))
if "-w" in argv:
    sys.stdout.write("\n%d" % code)
"""

LOGGING_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_STATE/{name}.log"
exit 0
"""


def make_stubs(base: Path) -> tuple[Path, Path]:
    """Create the stub bin dir and the state dir (logs) under `base`."""
    stubs = base / "stubs"
    state = base / "state"
    stubs.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    scripts = {
        "docker": FAKE_DOCKER.replace("{python}", sys.executable),
        "curl": FAKE_CURL.replace("{python}", sys.executable),
        "apt-get": LOGGING_STUB.replace("{name}", "apt-get"),
        "systemctl": LOGGING_STUB.replace("{name}", "systemctl"),
    }
    for name, content in scripts.items():
        path = stubs / name
        path.write_text(content)
        path.chmod(0o755)
    return stubs, state


def base_env(base: Path, stubs: Path, state: Path, **extra: str) -> dict[str, str]:
    home = base / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": f"{stubs}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "NO_COLOR": "1",
        "TERM": "dumb",
        "FAKE_STATE": str(state),
        "VIPBOT_ALLOW_NONROOT": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    env.update(extra)
    return env


def docker_calls(state: Path) -> list[list[str]]:
    log = state / "docker.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def curl_calls(state: Path) -> list[dict]:
    log = state / "curl.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def compose_calls(state: Path, project: Path) -> list[list[str]]:
    prefix = ["compose", "--project-directory", str(project), "-f", f"{project}/docker-compose.yml"]
    return [call[len(prefix):] for call in docker_calls(state) if call[: len(prefix)] == prefix]


def env_lines(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value
    return values


def git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    full_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        **(env or {}),
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=full_env, check=True, capture_output=True, text=True
    ).stdout.strip()


# ----------------------------------------------------------------------------- fixtures


class Cli:
    def __init__(self, base: Path, project: Path) -> None:
        self.base = base
        self.project = project
        self.stubs, self.state = make_stubs(base)
        self.env_file = project / ".env"

    def run(self, *args: str, input: str = "", env: dict[str, str] | None = None, script: Path = VIPBOT):
        full_env = base_env(self.base, self.stubs, self.state, VIPBOT_DIR=str(self.project), **(env or {}))
        return subprocess.run(
            ["bash", str(script), *args],
            input=input,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=full_env,
            timeout=120,
        )

    def compose(self) -> list[list[str]]:
        return compose_calls(self.state, self.project)

    def curl(self) -> list[dict]:
        return curl_calls(self.state)

    def env(self) -> dict[str, str]:
        return env_lines(self.env_file.read_text())


def write_project(project: Path) -> None:
    (project / "app").mkdir(parents=True)
    shutil.copy(ROOT / "docker-compose.yml", project / "docker-compose.yml")
    shutil.copy(ROOT / "app" / "__init__.py", project / "app" / "__init__.py")
    shutil.copy(ROOT / ".gitignore", project / ".gitignore")
    values = {
        "BOT_TOKEN": OLD_TOKEN,
        "ADMIN_IDS": "1000",
        "POSTGRES_PASSWORD": PG_PASSWORD,
        "REDIS_PASSWORD": REDIS_PASSWORD,
        "SECRET_KEY": SECRET_KEY,
    }
    lines = []
    for line in (ROOT / ".env.example").read_text().splitlines():
        key = line.partition("=")[0]
        lines.append(f"{key}={values[key]}" if "=" in line and key in values else line)
    lines.append("# custom line kept by vipbot")
    lines.append("export CUSTOM_FLAG=\"keep me\"  ")
    env_file = project / ".env"
    env_file.write_text("\n".join(lines) + "\n")
    env_file.chmod(0o644)


@pytest.fixture
def cli(tmp_path: Path) -> Cli:
    project = tmp_path / "SpeedVipBot"
    write_project(project)
    return Cli(tmp_path, project)


@pytest.fixture
def repo_cli(tmp_path: Path) -> tuple[Cli, Path]:
    """The project is a git clone of a local "origin"; returns (cli, a second clone to push from)."""
    seed = tmp_path / "seed"
    write_project(seed)
    (seed / ".env").unlink()
    git(seed, "init", "-q", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "Initial version")
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    project = tmp_path / "SpeedVipBot"
    git(tmp_path, "clone", "-q", str(origin), str(project))
    shutil.rmtree(project / "app")
    git(project, "checkout", "-q", "--", "app")
    env_src = tmp_path / "envsrc"
    write_project(env_src)
    shutil.copy(env_src / ".env", project / ".env")
    pusher = tmp_path / "pusher"
    git(tmp_path, "clone", "-q", str(origin), str(pusher))
    return Cli(tmp_path, project), pusher


def push_update(pusher: Path, version: str = "1.0.1") -> str:
    init = pusher / "app" / "__init__.py"
    init.write_text(init.read_text().replace('"1.0.0"', f'"{version}"'))
    git(pusher, "commit", "-q", "-am", f"Release {version}")
    git(pusher, "push", "-q", "origin", "HEAD:main")
    return git(pusher, "rev-parse", "HEAD")


# ----------------------------------------------------------------------------- static checks


def test_scripts_parse_with_bash() -> None:
    for script in (VIPBOT, INSTALL):
        subprocess.run(["bash", "-n", str(script)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_scripts_are_shellcheck_clean() -> None:
    result = subprocess.run(["shellcheck", "-x", str(VIPBOT), str(INSTALL)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_scripts_are_executable_and_english_only() -> None:
    for script in (VIPBOT, INSTALL):
        assert os.access(script, os.X_OK), f"{script} must be executable"
        text = script.read_text(encoding="utf-8")
        # The server tools print English only (the bot itself is Persian).
        assert not any("؀" <= ch <= "ۿ" for ch in text.replace("،", "")), script


# ----------------------------------------------------------------------------- menu basics


def test_help_version_and_unknown_command(cli: Cli) -> None:
    result = cli.run("help")
    assert result.returncode == 0
    for word in ("status", "backup [--send]", "update", "logs [service]", "restart", "version"):
        assert word in result.stdout
    assert f"Project directory: {cli.project}" in result.stdout

    result = cli.run("version")
    assert result.returncode == 0
    assert "SpeedVipBot v1.0.0" in result.stdout

    result = cli.run("frobnicate")
    assert result.returncode == 2
    assert "Unknown command: frobnicate" in result.stdout


def test_main_menu_invalid_input_is_reported_and_menu_shown_again(cli: Cli) -> None:
    result = cli.run(input="9\nabc\n\n0\n")
    assert result.returncode == 0, result.stdout
    out = result.stdout
    assert out.count("SpeedVipBot control panel (v1.0.0)") == 4
    assert out.count("Invalid option") == 3
    for item in ("1) System Status", "2) Backup DB", "3) Update Bot", "4) Live Logs", "5) Settings",
                 "6) Uninstall", "0) Exit"):
        assert item in out
    assert "Goodbye." in out


def test_end_of_input_leaves_quietly(cli: Cli) -> None:
    assert cli.run(input="").returncode == 0
    # inside a submenu as well
    result = cli.run(input="5\n")
    assert result.returncode == 0
    assert "Unexpected error" not in result.stdout


def test_missing_installation_is_reported(tmp_path: Path) -> None:
    cli = Cli(tmp_path, tmp_path / "nowhere")
    result = cli.run("status")
    assert result.returncode == 1
    assert "SpeedVipBot was not found" in result.stdout


def test_project_dir_is_found_through_the_symlink(cli: Cli) -> None:
    scripts = cli.project / "scripts"
    scripts.mkdir()
    shutil.copy(VIPBOT, scripts / "vipbot")
    bindir = cli.base / "bin"
    bindir.mkdir()
    (bindir / "vipbot").symlink_to(scripts / "vipbot")
    env = base_env(cli.base, cli.stubs, cli.state)
    result = subprocess.run([str(bindir / "vipbot"), "help"], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    assert f"Project directory: {cli.project}" in result.stdout


# ----------------------------------------------------------------------------- settings


def test_change_token_rewrites_env_and_recreates_containers(cli: Cli) -> None:
    before = cli.env_file.read_text()
    result = cli.run(input=f"5\n1\n{NEW_TOKEN}\n0\n0\n")
    assert result.returncode == 0, result.stdout
    assert "Telegram accepted the token: @FakeVipBot" in result.stdout

    after = cli.env_file.read_text()
    expected = before.replace(f"BOT_TOKEN={OLD_TOKEN}", f"BOT_TOKEN={NEW_TOKEN}")
    assert after == expected  # every other line (comments, export line, spacing) is untouched
    assert stat.S_IMODE(cli.env_file.stat().st_mode) == 0o600
    backup = cli.project / ".env.bak"
    assert backup.read_text() == before
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600

    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()
    assert "restarted with the new settings" in result.stdout
    # the token was checked with getMe, passed through curl's config (not visible in argv)
    [call] = cli.curl()
    assert call["url"] == f"https://api.telegram.org/bot{NEW_TOKEN}/getMe"
    assert not any(NEW_TOKEN in arg for arg in call["argv"])


@pytest.mark.parametrize("bad", ["not-a-token", "12345:short", "abc:AAEexampleTokenForTestsOnly0123456789",
                                 "123456789:AAE example TokenForTestsOnly0123456789"])
def test_invalid_token_is_rejected(cli: Cli, bad: str) -> None:
    before = cli.env_file.read_text()
    result = cli.run(input=f"5\n1\n{bad}\n0\n0\n")
    assert result.returncode == 0
    assert "Invalid token format" in result.stdout
    assert cli.env_file.read_text() == before
    assert not (cli.project / ".env.bak").exists()
    assert not any(c[:1] == ["up"] for c in cli.compose())


def test_token_rejected_by_telegram_can_be_cancelled_or_saved(cli: Cli) -> None:
    env = {"FAKE_TG_BAD_TOKENS": NEW_TOKEN}
    result = cli.run(input=f"5\n1\n{NEW_TOKEN}\n0\n0\n0\n", env=env)
    assert "Telegram rejected this token: Unauthorized" in result.stdout
    assert cli.env()["BOT_TOKEN"] == OLD_TOKEN
    assert not cli.compose()

    result = cli.run(input=f"5\n1\n{NEW_TOKEN}\n1\n0\n0\n", env=env)
    assert cli.env()["BOT_TOKEN"] == NEW_TOKEN
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()


def test_token_saved_when_telegram_is_unreachable(cli: Cli) -> None:
    result = cli.run(input=f"5\n1\n{NEW_TOKEN}\n0\n0\n", env={"FAKE_CURL_OFFLINE": "1"})
    assert "Could not reach the Telegram API" in result.stdout
    assert cli.env()["BOT_TOKEN"] == NEW_TOKEN
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()


def test_empty_token_input_cancels(cli: Cli) -> None:
    before = cli.env_file.read_text()
    result = cli.run(input="5\n1\n\n0\n0\n")
    assert "Cancelled" in result.stdout
    assert cli.env_file.read_text() == before
    assert not cli.compose()


def test_change_admin_ids_validates_and_normalizes(cli: Cli) -> None:
    for bad in ("12a,3", "0", "@admin", ",,"):
        result = cli.run(input=f"5\n2\n{bad}\n0\n0\n")
        assert "Invalid admin IDs" in result.stdout, bad
        assert cli.env()["ADMIN_IDS"] == "1000"
    assert not cli.compose()

    result = cli.run(input="5\n2\n 111, 222 ,111,\n0\n0\n")
    assert result.returncode == 0
    assert cli.env()["ADMIN_IDS"] == "111,222"
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()


def test_ai_key_set_verified_and_disabled(cli: Cli) -> None:
    result = cli.run(input=f"5\n3\n{AI_KEY}\n0\n0\n")
    assert "OpenRouter accepted the key." in result.stdout
    assert cli.env()["OPENROUTER_API_KEY"] == AI_KEY
    [call] = cli.curl()
    assert call["url"] == "https://openrouter.ai/api/v1/key"
    assert call["headers"] == [f"Authorization: Bearer {AI_KEY}"]
    assert not any(AI_KEY in arg for arg in call["argv"])
    assert cli.compose().count(["up", "-d", "--force-recreate", "bot", "worker"]) == 1

    # invalid format
    result = cli.run(input="5\n3\nbad key!\n0\n0\n")
    assert "Invalid key format" in result.stdout
    assert cli.env()["OPENROUTER_API_KEY"] == AI_KEY

    # empty input disables AI support (after a numeric confirmation); "0" keeps the key
    cli.run(input="5\n3\n\n0\n0\n0\n")
    assert cli.env()["OPENROUTER_API_KEY"] == AI_KEY
    result = cli.run(input="5\n3\n\n1\n0\n0\n")
    assert result.returncode == 0
    assert cli.env()["OPENROUTER_API_KEY"] == ""
    assert cli.compose().count(["up", "-d", "--force-recreate", "bot", "worker"]) == 2


def test_ai_key_rejected_by_openrouter_needs_confirmation(cli: Cli) -> None:
    cli.run(input=f"5\n3\n{AI_KEY}\n0\n0\n0\n", env={"FAKE_OR_BAD": "1"})
    assert cli.env()["OPENROUTER_API_KEY"] == ""
    cli.run(input=f"5\n3\n{AI_KEY}\n1\n0\n0\n", env={"FAKE_OR_BAD": "1"})
    assert cli.env()["OPENROUTER_API_KEY"] == AI_KEY


def test_change_ai_model(cli: Cli) -> None:
    result = cli.run(input="5\n4\nnot a model\n0\n0\n")
    assert "Invalid model id" in result.stdout
    assert cli.env()["AI_MODEL"] == "openrouter/auto"
    result = cli.run(input="5\n4\nmeta-llama/llama-3.1-8b-instruct:free\n0\n0\n")
    assert result.returncode == 0
    assert cli.env()["AI_MODEL"] == "meta-llama/llama-3.1-8b-instruct:free"
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()


def test_change_timezone_validates_against_zoneinfo(cli: Cli) -> None:
    zoneinfo = cli.base / "zoneinfo"
    (zoneinfo / "Europe").mkdir(parents=True)
    (zoneinfo / "Europe" / "Berlin").write_bytes(b"TZif2" + b"\0" * 40)
    (zoneinfo / "Europe" / "Fake").write_bytes(b"not a zone file")
    env = {"VIPBOT_ZONEINFO_DIR": str(zoneinfo)}
    for bad in ("Mars/Olympus", "Europe/Fake", "../../etc/passwd", "posix/Europe/Berlin"):
        result = cli.run(input=f"5\n5\n{bad}\n0\n0\n", env=env)
        assert "Unknown timezone" in result.stdout, bad
    assert cli.env()["TIMEZONE"] == "Asia/Tehran"
    assert not cli.compose()

    result = cli.run(input="5\n5\nEurope/Berlin\n0\n0\n", env=env)
    assert result.returncode == 0
    assert cli.env()["TIMEZONE"] == "Europe/Berlin"
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()


def test_show_settings_masks_secrets(cli: Cli) -> None:
    cli.run(input=f"5\n3\n{AI_KEY}\n0\n0\n")
    result = cli.run(input="5\n6\n\n0\n0\n")
    out = result.stdout
    assert result.returncode == 0
    for secret in (OLD_TOKEN, PG_PASSWORD, REDIS_PASSWORD, SECRET_KEY, AI_KEY):
        assert secret not in out
    assert "123456789:********" in out
    assert "ADMIN_IDS:" in out and "1000" in out
    assert "openrouter/auto" in out and "Asia/Tehran" in out
    assert "AI support enabled" in out


def test_settings_submenu_invalid_option(cli: Cli) -> None:
    result = cli.run(input="5\n7\nx\n0\n0\n")
    assert result.stdout.count("Invalid option") == 2
    assert result.stdout.count("1) Change bot token") == 3


# ----------------------------------------------------------------------------- status


def test_status_reports_every_section(cli: Cli) -> None:
    cli.env_file.write_text(cli.env_file.read_text().replace(
        f"REDIS_PASSWORD={REDIS_PASSWORD}", "REDIS_PASSWORD='se$cret pass'"))
    result = cli.run(input="1\n\n0\n")
    out = result.stdout
    assert result.returncode == 0, out
    for heading in ("== Host ==", "== Docker ==", "== Containers ==", "== Resource usage ==", "== Bot =="):
        assert heading in out
    assert "cores | load average" in out and "usage" in out
    assert "Engine:" in out and "27.3.1" in out
    assert "postgres   running" in out
    assert "speedvipbot-bot-1" in out
    assert "Worker:" in out and "alive (last heartbeat" in out
    assert "Database:" in out and "8473 kB" in out
    assert "v1.0.0" in out
    assert "Unexpected error" not in out
    # the Redis password from .env (quoted, with `$` and a space) is passed to redis-cli verbatim
    redis_args = json.loads((cli.state / "redis_args.json").read_text())
    assert redis_args == ["redis-cli", "--no-auth-warning", "-a", "se$cret pass", "-n", "1", "GET",
                          "vipbot:worker:heartbeat"]
    assert ["exec", "-T", "postgres", "psql", "-U", "vipbot", "-d", "vipbot", "-Atc",
            "select pg_size_pretty(pg_database_size(current_database()))"] in cli.compose()


def test_status_survives_docker_errors(cli: Cli) -> None:
    result = cli.run("status", env={"FAKE_DOCKER_MODE": "fail"})
    out = result.stdout
    assert result.returncode == 0, out
    for heading in ("== Host ==", "== Docker ==", "== Containers ==", "== Resource usage ==", "== Bot =="):
        assert heading in out
    assert "not reachable" in out
    assert "Could not list the containers" in out
    assert "unknown (Redis is not reachable)" in out
    assert "unknown (PostgreSQL is not reachable)" in out
    assert "Unexpected error" not in out


# ----------------------------------------------------------------------------- backups


def test_backup_now_creates_gzip_dump(cli: Cli) -> None:
    result = cli.run(input="2\n1\n0\n0\n")
    assert result.returncode == 0, result.stdout
    [backup] = list((cli.project / "backups").glob("vipbot-*.sql.gz"))
    assert backup.name[len("vipbot-"):-len(".sql.gz")].replace("-", "").isdigit()
    assert "PostgreSQL database dump" in gzip.decompress(backup.read_bytes()).decode()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert f"Backup created: {backup}" in result.stdout
    assert ["exec", "-T", "postgres", "pg_dump", "-U", "vipbot", "-d", "vipbot", "--clean", "--if-exists"] \
        in cli.compose()
    assert not list((cli.project / "backups").glob("*.partial"))


def test_backup_subcommand_and_failure(cli: Cli) -> None:
    result = cli.run("backup")
    assert result.returncode == 0
    assert len(list((cli.project / "backups").glob("*.sql.gz"))) == 1

    result = cli.run("backup", env={"FAKE_PGDUMP_FAIL": "1"})
    assert result.returncode == 1
    assert "Backup failed" in result.stdout
    assert "connection to server on socket failed" in result.stdout
    assert len(list((cli.project / "backups").iterdir())) == 1  # no partial file left behind

    # in the menu a failure returns to the submenu
    result = cli.run(input="2\n1\n0\n0\n", env={"FAKE_PGDUMP_FAIL": "1"})
    assert result.returncode == 0
    assert result.stdout.count("1) Create backup now") == 2


def test_backup_sent_to_every_admin(cli: Cli) -> None:
    cli.env_file.write_text(cli.env_file.read_text().replace("ADMIN_IDS=1000", "ADMIN_IDS=1000,2000"))
    result = cli.run(input="2\n2\n0\n0\n", env={"FAKE_TG_BLOCKED": "2000"})
    assert result.returncode == 0, result.stdout
    [backup] = list((cli.project / "backups").glob("vipbot-*.sql.gz"))
    calls = cli.curl()
    assert [c["forms"]["chat_id"] for c in calls] == ["1000", "2000"]
    for call in calls:
        assert call["url"] == f"https://api.telegram.org/bot{OLD_TOKEN}/sendDocument"
        assert call["forms"]["document"] == f"@{backup};filename={backup.name}"
        assert "SpeedVipBot database backup" in call["forms"]["caption"]
        assert "Size:" in call["forms"]["caption"]
        assert not any(OLD_TOKEN in arg for arg in call["argv"])
    assert "Sent to admin 1000." in result.stdout
    assert "Could not send to admin 2000: Forbidden: bot was blocked by the user" in result.stdout


def test_backup_send_honors_custom_bot_api_url(cli: Cli) -> None:
    cli.env_file.write_text(cli.env_file.read_text().replace(
        "TELEGRAM_API_URL=", "TELEGRAM_API_URL=http://tg-local.example:8081/"))
    result = cli.run("backup", "--send")
    assert result.returncode == 0, result.stdout
    [call] = cli.curl()
    assert call["url"] == f"http://tg-local.example:8081/bot{OLD_TOKEN}/sendDocument"


def make_backups(cli: Cli, count: int) -> list[Path]:
    backups = cli.project / "backups"
    backups.mkdir(exist_ok=True)
    files = []
    now = time.time()
    for i in range(count):
        path = backups / f"vipbot-2026010{i + 1}-120000.sql.gz"
        path.write_bytes(gzip.compress(f"-- dump {i}\nSELECT {i};\n".encode()))
        os.utime(path, (now - (count - i) * 3600, now - (count - i) * 3600))
        files.append(path)
    return files  # oldest first


def test_list_backups(cli: Cli) -> None:
    result = cli.run(input="2\n3\n\n0\n0\n")
    assert "No backups found" in result.stdout
    files = make_backups(cli, 3)
    result = cli.run(input="2\n3\n\n0\n0\n")
    out = result.stdout
    assert f" 1) {files[2].name}" in out
    assert f" 3) {files[0].name}" in out


def test_delete_old_backups_keeps_the_newest(cli: Cli) -> None:
    files = make_backups(cli, 5)
    result = cli.run(input="2\n5\nabc\n2\n5\n2\n0\n0\n0\n")  # bad number, then keep 2 but answer No
    assert "Invalid number" in result.stdout
    assert all(f.exists() for f in files)

    result = cli.run(input="2\n5\n2\n1\n0\n0\n")
    assert "Deleted 3 old backup(s); kept the newest 2." in result.stdout
    assert [f.exists() for f in files] == [False, False, False, True, True]

    result = cli.run(input="2\n5\n9\n0\n0\n")
    assert "Nothing to delete" in result.stdout


def test_restore_backup(cli: Cli) -> None:
    files = make_backups(cli, 2)
    # cancel at the confirmation: nothing is stopped
    result = cli.run(input="2\n4\n1\n0\n0\n0\n")
    assert "Restore cancelled" in result.stdout
    assert not cli.compose()

    # invalid pick
    result = cli.run(input="2\n4\n7\n0\n0\n")
    assert "Invalid option" in result.stdout

    result = cli.run(input="2\n4\n1\n1\n0\n0\n")
    assert result.returncode == 0, result.stdout
    assert (cli.state / "restored.sql").read_text() == "-- dump 1\nSELECT 1;\n"
    calls = cli.compose()
    dump = ["exec", "-T", "postgres", "pg_dump", "-U", "vipbot", "-d", "vipbot", "--clean", "--if-exists"]
    stop = ["stop", "bot", "worker"]
    restore = ["exec", "-T", "postgres", "psql", "-U", "vipbot", "-d", "vipbot", "-v", "ON_ERROR_STOP=1",
               "--single-transaction", "-q"]
    start = ["up", "-d", "bot", "worker"]
    assert [c for c in calls if c in (dump, stop, restore, start)] == [dump, stop, restore, start]
    assert list((cli.project / "backups").glob("vipbot-*-pre-restore.sql.gz"))
    assert f"Database restored from {files[1].name}" in result.stdout


def test_restore_refuses_damaged_file(cli: Cli) -> None:
    backups = cli.project / "backups"
    backups.mkdir()
    (backups / "vipbot-20260101-000000.sql.gz").write_bytes(b"garbage")
    result = cli.run(input="2\n4\n1\n0\n0\n")
    assert "is damaged" in result.stdout
    assert not cli.compose()


# ----------------------------------------------------------------------------- logs / restart


def test_live_logs_menu(cli: Cli) -> None:
    result = cli.run(input="4\n1\n2\n3\n4\n5\n6\n8\n0\n0\n")
    assert result.returncode == 0
    logs = [c for c in cli.compose() if c[:1] == ["logs"]]
    base = ["logs", "-f", "--tail=200"]
    assert logs == [base + ["bot"], base + ["worker"], base, base + ["postgres"], base + ["redis"],
                    base + ["migrate"]]
    assert "Invalid option" in result.stdout
    assert "Press Ctrl+C to return to the menu" in result.stdout


def test_logs_and_restart_subcommands(cli: Cli) -> None:
    assert cli.run("logs", "worker").returncode == 0
    assert cli.run("logs").returncode == 0
    result = cli.run("logs", "nginx")
    assert result.returncode == 1
    assert "Unknown service" in result.stdout
    assert cli.run("restart").returncode == 0
    calls = cli.compose()
    assert ["logs", "-f", "--tail=200", "worker"] in calls
    assert ["logs", "-f", "--tail=200"] in calls
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in calls


# ----------------------------------------------------------------------------- uninstall


def test_uninstall_cancel_does_nothing(cli: Cli) -> None:
    before = sorted(p.relative_to(cli.project) for p in cli.project.rglob("*"))
    for answers in ("6\n0\n0\n", "6\n1\n0\n0\n", "6\nx\n0\n0\n"):
        result = cli.run(input=answers)
        assert result.returncode == 0
        assert "Uninstall cancelled. Nothing was changed." in result.stdout
    assert sorted(p.relative_to(cli.project) for p in cli.project.rglob("*")) == before
    assert not cli.compose()


def test_uninstall_keeps_backups(cli: Cli) -> None:
    make_backups(cli, 2)
    bindir = cli.base / "bin"
    bindir.mkdir()
    (bindir / "vipbot").symlink_to(VIPBOT)
    keep = cli.base / "kept-backups"
    env = {"VIPBOT_BIN_DIR": str(bindir), "VIPBOT_BACKUP_KEEP_DIR": str(keep)}
    result = cli.run(input="6\n1\n1\n", env=env)
    assert result.returncode == 0, result.stdout
    assert "SpeedVipBot has been uninstalled." in result.stdout
    assert ["down", "-v", "--rmi", "local", "--remove-orphans"] in cli.compose()
    assert ["image", "rm", "speedvipbot:latest"] in docker_calls(cli.state)
    assert not cli.project.exists()
    assert not (bindir / "vipbot").is_symlink()
    kept = sorted(p.name for p in keep.iterdir())
    assert len(kept) == 3 and any(name.endswith("-final.sql.gz") for name in kept)


def test_uninstall_delete_backups(cli: Cli) -> None:
    make_backups(cli, 1)
    keep = cli.base / "kept-backups"
    result = cli.run(input="6\n1\n2\n", env={"VIPBOT_BACKUP_KEEP_DIR": str(keep),
                                             "VIPBOT_BIN_DIR": str(cli.base / "nobin")})
    assert result.returncode == 0, result.stdout
    assert not cli.project.exists()
    assert not keep.exists()


def test_uninstall_aborts_when_docker_fails(cli: Cli) -> None:
    result = cli.run(input="6\n1\n2\n0\n", env={"FAKE_COMPOSE_FAIL": "down"})
    assert "Could not remove the containers" in result.stdout
    assert (cli.project / ".env").exists()


# ----------------------------------------------------------------------------- update (real git)


def test_update_installs_new_commits(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    result = cli.run(input="3\n1\n0\n")
    out = result.stdout
    assert result.returncode == 0, out
    assert "1 new commit(s) available on origin/main" in out
    assert "Release 1.0.1" in out
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert "SpeedVipBot is now v1.0.1" in out
    calls = cli.compose()
    assert ["build", "--pull"] in calls and ["up", "-d"] in calls
    assert calls.index(["build", "--pull"]) < calls.index(["up", "-d"])
    assert ["image", "prune", "-f"] in docker_calls(cli.state)
    assert list((cli.project / "backups").glob("vipbot-*-pre-update.sql.gz"))
    assert git(cli.project, "status", "--porcelain") == ""  # .env and backups/ are ignored


def test_update_can_be_cancelled(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    old_head = git(cli.project, "rev-parse", "HEAD")
    push_update(pusher)
    result = cli.run(input="3\n0\n0\n")
    assert "Update cancelled" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == old_head
    assert not cli.compose()


def test_update_without_new_commits(repo_cli: tuple[Cli, Path]) -> None:
    cli, _ = repo_cli
    result = cli.run(input="3\n0\n0\n")
    assert "already up to date" in result.stdout
    assert not cli.compose()
    result = cli.run(input="3\n1\n0\n")
    assert ["build", "--pull"] in cli.compose()


def test_update_with_local_changes_offers_stash(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    compose_file = cli.project / "docker-compose.yml"
    compose_file.write_text(compose_file.read_text() + "# local edit\n")

    result = cli.run(input="3\n0\n0\n")
    assert "changed locally" in result.stdout and "docker-compose.yml" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") != new_head

    # no git identity is configured for root on a fresh server: stashing must still work
    result = cli.run(input="3\n1\n1\n0\n")
    assert result.returncode == 0, result.stdout
    assert "Local changes stashed" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert "vipbot update" in git(cli.project, "stash", "list")


def test_update_subcommand_is_non_interactive(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    result = cli.run("update")
    assert result.returncode == 0, result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert ["up", "-d"] in cli.compose()

    # local changes are never stashed without asking
    push_update(pusher, "1.0.2")
    (cli.project / "docker-compose.yml").write_text("changed\n")
    result = cli.run("update")
    assert result.returncode == 1
    assert "Run vipbot interactively" in result.stdout


def test_update_outside_git_checkout(cli: Cli) -> None:
    result = cli.run("update")
    assert result.returncode == 1
    assert "not a git checkout" in result.stdout
