"""Server CLI `scripts/SpeediT`: driven through its numeric menus with stub binaries (no real Docker).

`docker`, `curl`, `apt-get` and `systemctl` are replaced by small stub programs on PATH that log
their arguments and print canned output. The fake `docker` also emulates the app's backup tool
(`python -m app.tools.backup ...` run with `compose exec`/`compose run`) on the project's backups
directory. The update tests use real git with local repositories (origin + clone).
The helpers here are shared with tests/test_install.py.
"""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
VIPBOT = ROOT / "scripts" / "SpeediT"
INSTALL = ROOT / "install.sh"

OLD_TOKEN = "123456789:AAEexampleTokenForTestsOnly0123456789"
NEW_TOKEN = "987654321:BBFnewTokenForTheCliTests_abcdefghij-XYZ"
PG_PASSWORD = "pg-secret-0123456789abcdef"
REDIS_PASSWORD = "redis-secret-0123456789abcdef"
SECRET_KEY = Fernet.generate_key().decode()
AI_KEY = "sk-or-v1-" + "a1b2c3d4" * 8
TOOL = ["python", "-m", "app.tools.backup"]

FAKE_DOCKER = r"""#!{python}
import datetime, io, json, os, sys, tarfile, time

args = sys.argv[1:]
state = os.environ["FAKE_STATE"]
with open(os.path.join(state, "docker.log"), "a") as fh:
    fh.write(json.dumps(args) + "\n")


def fail(msg="Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"):
    sys.stderr.write(msg + "\n")
    sys.exit(1)


def fail_once(cmd):
    if os.environ.get("FAKE_COMPOSE_FAIL") == cmd:
        fail("compose " + cmd + " failed")
    if os.environ.get("FAKE_COMPOSE_FAIL_ONCE") == cmd:
        marker = os.path.join(state, "failed-once-" + cmd)
        if not os.path.exists(marker):
            open(marker, "w").close()
            fail("compose " + cmd + " failed")


def tool(via, project, argv):
    backups = os.path.join(project, "backups")
    with open(os.path.join(state, "tool.log"), "a") as fh:
        fh.write(json.dumps({"via": via, "args": argv}) + "\n")
    if os.environ.get("FAKE_TOOL_FAIL") == argv[0]:
        fail("Error: database is not reachable")
    host = lambda p: os.path.join(backups, os.path.basename(p))
    cmd = argv[0]
    if cmd == "create":
        os.makedirs(backups, exist_ok=True)
        now = int(time.time())
        while True:
            name = "speedvipbot-backup-%s.tar.gz" % time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
            if not os.path.exists(os.path.join(backups, name)):
                break
            now += 1
        manifest = json.dumps({"format": "speedvipbot-backup", "source": "cli"}).encode()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("manifest.json")
            info.size = len(manifest)
            tar.addfile(info, io.BytesIO(manifest))
        with open(os.path.join(backups, name), "wb") as fh:
            fh.write(buf.getvalue())
        print("Backing up 12 tables ...")
        if "--send" in argv:
            print("Sent to 1 chat(s).")
        print("OK /app/backups/%s %d" % (name, len(buf.getvalue())))
    elif cmd == "inspect":
        try:
            with tarfile.open(host(argv[1])) as tar:
                manifest = json.load(tar.extractfile("manifest.json"))
            assert manifest["format"] == "speedvipbot-backup"
        except Exception:
            print("Invalid backup: this is not a SpeedVipBot backup file.")
            sys.exit(2)
        print("SpeedVipBot backup " + os.path.basename(argv[1]))
        print("Created: 2026-10-20T10:00:00+00:00 | app 1.0.0 | users: 42")
    elif cmd == "restore":
        assert argv[2:] == ["--yes"], argv
        with open(os.path.join(state, "restored.txt"), "a") as fh:
            fh.write(argv[1] + "\n")
        print("Restore complete: 12 tables, 1234 rows.")
    elif cmd == "prune":
        keep = int(argv[argv.index("--keep") + 1])
        files = sorted((f for f in os.listdir(backups) if f.startswith("speedvipbot-backup-")), reverse=True)
        for name in files[keep:]:
            os.remove(os.path.join(backups, name))
            print("Deleted " + name)
    elif cmd == "auto":
        path = os.path.join(state, "auto.json")
        conf = json.load(open(path)) if os.path.exists(path) else {"enabled": True, "interval": 24, "keep": 10, "send": "on"}
        rest = argv[1:]
        for i, a in enumerate(rest):
            if a == "--enable": conf["enabled"] = True
            if a == "--disable": conf["enabled"] = False
            if a == "--interval": conf["interval"] = int(rest[i + 1])
            if a == "--keep": conf["keep"] = int(rest[i + 1])
            if a == "--send": conf["send"] = rest[i + 1]
        json.dump(conf, open(path, "w"))
        print("Automatic backups: %s | every %sh | keep %s | send to Telegram: %s" % (
            "enabled" if conf["enabled"] else "disabled", conf["interval"], conf["keep"], conf["send"]))
    elif cmd == "list":
        pass
    else:
        fail("unknown tool command")


if os.environ.get("FAKE_DOCKER_MODE") == "fail":
    fail()
if not args:
    fail("usage")
if args[0] == "compose":
    rest = args[1:]
    project = ""
    while rest and rest[0] in ("--project-directory", "-f"):
        if rest[0] == "--project-directory":
            project = rest[1]
        rest = rest[2:]
    cmd, rest = rest[0], rest[1:]
    fail_once(cmd)
    if cmd == "version":
        print("2.29.7" if "--short" in rest else "Docker Compose version v2.29.7")
    elif cmd == "ps":
        crash = os.environ.get("FAKE_BOT_CRASH")
        if "-q" in rest:
            if "--status" in rest and os.environ.get("FAKE_BOT_STOPPED"):
                pass
            elif "bot" in rest:
                print("cid_bot")
            else:
                print("cid_postgres\ncid_redis\ncid_bot\ncid_worker")
        elif any("ExitCode" in a for a in rest):
            print("migrate exited 0\npostgres running 0\nredis running 0")
            print("bot restarting 1" if crash else "bot running 0")
            print("worker running 0")
        else:
            print("SERVICE    STATE     STATUS")
            print("bot        running   Up 2 hours")
            print("migrate    exited    Exited (0) 2 hours ago")
            print("postgres   running   Up 2 hours (healthy)")
            print("redis      running   Up 2 hours (healthy)")
            print("worker     running   Up 2 hours")
    elif cmd in ("exec", "run"):
        i = 0
        while rest[i].startswith("-"):
            i += 2 if rest[i] in ("-e", "--env", "-u", "--user", "-w", "--workdir") else 1
        service, command = rest[i], rest[i + 1:]
        prog = command[0]
        if command[:3] == ["python", "-m", "app.tools.backup"]:
            tool(cmd, project, command[3:])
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
    print("restarting 3" if os.environ.get("FAKE_BOT_CRASH") else "running 0")
else:
    fail("unknown docker command " + args[0])
"""

FAKE_CURL = r"""#!{python}
import json, os, re, shutil, sys

argv = sys.argv[1:]
state = os.environ["FAKE_STATE"]
config = sys.stdin.read() if "-K" in argv and argv[argv.index("-K") + 1] == "-" else ""
url = None
headers = []
config_bad = []
for line in config.splitlines():
    if not line.strip() or line.lstrip().startswith("#"):
        continue
    m = re.match(r'\s*(url|header)\s*=\s*"(.*)"\s*$', line)
    if m and m.group(1) == "url":
        url = m.group(2)
    elif m:
        headers.append(m.group(2))
    else:
        config_bad.append(line.strip())  # a malformed -K line (real curl would error)
if url is None:
    url = next((a for a in argv if a.startswith("http")), "")
forms = {}
for i, a in enumerate(argv):
    if a in ("--form-string", "-F"):
        key, _, value = argv[i + 1].partition("=")
        forms[key] = value
with open(os.path.join(state, "curl.log"), "a") as fh:
    fh.write(json.dumps({"argv": argv, "url": url, "headers": headers, "forms": forms, "config_bad": config_bad}) + "\n")
if os.environ.get("FAKE_CURL_OFFLINE") or "dead" in url:
    sys.stderr.write("curl: (7) Failed to connect\n")
    if "-w" in argv:
        sys.stdout.write("\n000")
    sys.exit(7)
if "-o" in argv:  # download
    target = argv[argv.index("-o") + 1]
    if "missing" in url:
        sys.stderr.write("curl: (22) The requested URL returned error: 404\n")
        sys.exit(22)
    shutil.copy(os.environ["FAKE_DOWNLOAD_FILE"], target)
    sys.exit(0)
code, body = 404, {"ok": False, "description": "Not Found"}
m = re.search(r"/bot([^/]+)/(\w+)$", url)
if m:
    token, method = m.groups()
    bad = [t for t in os.environ.get("FAKE_TG_BAD_TOKENS", "").split(",") if t]
    if token in bad:
        code, body = 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
    elif method == "getMe":
        code, body = 200, {"ok": True, "result": {"id": 1, "is_bot": True, "username": "FakeVipBot"}}
elif url.endswith("/api/v1/version"):
    code, body = 200, {"ok": True, "build": os.environ.get("FAKE_PKG_BUILD", "newbuild0001")}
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
        "VIPBOT_WAIT_INTERVAL": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "VIPBOT_SKIP_AGENT": "1",
        "VIPBOT_ALLOW_UNLICENSED": "1",
    }
    env.update(extra)
    return env


def read_jsonl(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def docker_calls(state: Path) -> list[list[str]]:
    return read_jsonl(state / "docker.log")


def curl_calls(state: Path) -> list[dict]:
    return read_jsonl(state / "curl.log")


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


def make_tool_backup(path: Path, valid: bool = True) -> Path:
    """A file in the app backup format as far as the fake tool checks it (tar.gz with a manifest)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not valid:
        path.write_bytes(gzip.compress(b"this is not a backup"))
        return path
    manifest = json.dumps({"format": "speedvipbot-backup"}).encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
    path.write_bytes(buf.getvalue())
    return path


# ----------------------------------------------------------------------------- fixtures


class Cli:
    def __init__(self, base: Path, project: Path) -> None:
        self.base = base
        self.project = project
        self.backups = project / "backups"
        self.stubs, self.state = make_stubs(base)
        self.env_file = project / ".env"

    def run(self, *args: str, input: str = "", env: dict[str, str] | None = None, script: Path = VIPBOT):
        # Never touch the real /usr/local/bin/SpeediT from tests (update re-links the CLI).
        env = {"VIPBOT_BIN_DIR": str(self.base / "bin-default"), **(env or {})}
        full_env = base_env(self.base, self.stubs, self.state, VIPBOT_DIR=str(self.project), **env)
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

    def tool(self) -> list[dict]:
        return read_jsonl(self.state / "tool.log")

    def tool_args(self) -> list[list[str]]:
        return [c["args"] for c in self.tool()]

    def curl(self) -> list[dict]:
        return curl_calls(self.state)

    def env(self) -> dict[str, str]:
        return env_lines(self.env_file.read_text())

    def set_env(self, key: str, value: str) -> None:
        with self.env_file.open("a") as fh:
            fh.write(f"{key}={value}\n")

    def restored(self) -> list[str]:
        path = self.state / "restored.txt"
        return path.read_text().split() if path.exists() else []


def write_project(project: Path) -> None:
    (project / "app").mkdir(parents=True)
    (project / "migrations" / "versions").mkdir(parents=True)
    (project / "migrations" / "versions" / "0001_initial.py").write_text("revision = '0001'\n")
    (project / "scripts").mkdir()
    shutil.copy(VIPBOT, project / "scripts" / "SpeediT")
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
    lines.append("# custom line kept by SpeediT")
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
    shutil.copy(seed / ".gitignore", project / ".gitignore")
    env_src = tmp_path / "envsrc"
    write_project(env_src)
    shutil.copy(env_src / ".env", project / ".env")
    pusher = tmp_path / "pusher"
    git(tmp_path, "clone", "-q", str(origin), str(pusher))
    return Cli(tmp_path, project), pusher


def push_update(pusher: Path, version: str = "1.0.1", migration: bool = False) -> str:
    init = pusher / "app" / "__init__.py"
    init.write_text(re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', init.read_text()))
    if migration:
        (pusher / "migrations" / "versions" / f"{version.replace('.', '_')}.py").write_text("revision = 'x'\n")
    git(pusher, "add", "-A")
    git(pusher, "commit", "-q", "-m", f"Release {version}")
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
    for word in ("status", "backup [send]", "restore <file> [--yes]", "import <path|url>", "update [--yes]",
                 "logs [service]", "restart", "version"):
        assert word in result.stdout
    assert f"Project directory: {cli.project}" in result.stdout

    result = cli.run("version")
    assert result.returncode == 0
    assert "SpeedVipBot v1.2.0" in result.stdout

    result = cli.run("frobnicate")
    assert result.returncode == 2
    assert "Unknown command: frobnicate" in result.stdout


def test_main_menu_invalid_input_is_reported_and_menu_shown_again(cli: Cli) -> None:
    result = cli.run(input="9\nabc\n\n0\n")
    assert result.returncode == 0, result.stdout
    out = result.stdout
    assert out.count("SpeedVipBot control panel (v1.2.0)") == 4
    assert out.count("Invalid option") == 3
    for item in ("1) System Status", "2) Backup & Restore", "3) Update Bot", "4) Live Logs", "5) Settings",
                 "6) Restart Bot", "7) Uninstall", "0) Exit"):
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
    bindir = cli.base / "bin"
    bindir.mkdir()
    (bindir / "SpeediT").symlink_to(scripts / "SpeediT")
    env = base_env(cli.base, cli.stubs, cli.state)
    result = subprocess.run([str(bindir / "SpeediT"), "help"], capture_output=True, text=True, env=env)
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
    result = cli.run(input="5\n9\nx\n0\n0\n")
    assert result.stdout.count("Invalid option") == 2
    assert result.stdout.count("1) Change bot token") == 3


# ----------------------------------------------------------------------------- status




# ----------------------------------------------------------------------------- status


def test_status_reports_every_section(cli: Cli) -> None:
    cli.env_file.write_text(cli.env_file.read_text().replace(
        f"REDIS_PASSWORD={REDIS_PASSWORD}", "REDIS_PASSWORD='se$cret pass'"))
    make_tool_backup(cli.backups / "speedvipbot-backup-20261020-100000.tar.gz")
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
    assert "v1.2.0" in out
    assert "Backups:" in out and "speedvipbot-backup-20261020-100000.tar.gz" in out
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


# ----------------------------------------------------------------------------- backup & restore

BACKUP_MENU = ["1) Create backup now", "2) Create backup and send to Telegram", "3) List backups",
               "4) Restore a backup", "5) Import a backup file", "6) Automatic backups",
               "7) Delete old backups", "0) Back"]


def backups_in(cli: Cli, pattern: str = "speedvipbot-backup-*.tar.gz") -> list[Path]:
    return sorted(cli.backups.glob(pattern))


def test_backup_menu_and_create_with_the_app_tool(cli: Cli) -> None:
    result = cli.run(input="2\n9\n1\n0\n0\n")
    out = result.stdout
    assert result.returncode == 0, out
    for item in BACKUP_MENU:
        assert item in out
    assert "Invalid option" in out
    [backup] = backups_in(cli)
    assert f"Backup created: {backup}" in out
    assert "OK /app/backups" not in out  # the machine-readable line is not shown
    # the bot runs: the tool is executed in it as the app user
    assert ["exec", "-T", "-u", "vipbot", "bot", *TOOL, "create", "--source", "cli"] in cli.compose()
    assert stat.S_IMODE(cli.backups.stat().st_mode) == 0o750


def test_backup_runs_one_off_container_when_the_bot_is_stopped(cli: Cli) -> None:
    result = cli.run("backup", env={"FAKE_BOT_STOPPED": "1"})
    assert result.returncode == 0, result.stdout
    calls = cli.compose()
    up = ["up", "-d", "--wait", "postgres", "redis"]
    run = ["run", "--rm", "--no-deps", "-T", "bot", *TOOL, "create", "--source", "cli"]
    assert up in calls and run in calls and calls.index(up) < calls.index(run)
    assert len(backups_in(cli)) == 1


def test_backup_send_and_failure(cli: Cli) -> None:
    result = cli.run(input="2\n2\n0\n0\n")
    assert "Sent to 1 chat(s)." in result.stdout
    assert cli.tool_args() == [["create", "--source", "cli", "--send"]]
    assert cli.run("backup", "send").returncode == 0
    assert cli.tool_args()[-1] == ["create", "--source", "cli", "--send"]

    result = cli.run("backup", env={"FAKE_TOOL_FAIL": "create"})
    assert result.returncode == 1
    assert "Creating the backup failed" in result.stdout
    assert "database is not reachable" in result.stdout
    # in the menu a failure returns to the submenu
    result = cli.run(input="2\n1\n0\n0\n", env={"FAKE_TOOL_FAIL": "create"})
    assert result.returncode == 0
    assert result.stdout.count("1) Create backup now") == 2
    assert "Unexpected error" not in result.stdout


def test_list_backups_shows_full_and_old_dumps(cli: Cli) -> None:
    result = cli.run(input="2\n3\n\n0\n0\n")
    assert "No backups found" in result.stdout
    old = cli.backups / "kara-20250101-000000.sql.gz"
    cli.backups.mkdir()
    old.write_bytes(gzip.compress(b"-- PostgreSQL database dump\n"))
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    full = make_tool_backup(cli.backups / "speedvipbot-backup-20261020-100000.tar.gz")
    (cli.backups / "notes.txt").write_text("ignored")
    result = cli.run(input="2\n3\n\n0\n0\n")
    out = result.stdout
    assert f" 1) {full.name}" in out and "full backup" in out
    assert f" 2) {old.name}" in out and "old SQL dump" in out
    assert "notes.txt" not in out


def test_restore_full_backup(cli: Cli) -> None:
    older = make_tool_backup(cli.backups / "speedvipbot-backup-20261001-100000.tar.gz")
    os.utime(older, (time.time() - 7200, time.time() - 7200))
    newest = make_tool_backup(cli.backups / "speedvipbot-backup-20261020-100000.tar.gz")

    # cancel at the confirmation: nothing is stopped or restored
    result = cli.run(input="2\n4\n2\n0\n0\n0\n")
    assert "Restore cancelled" in result.stdout
    assert "SpeedVipBot backup speedvipbot-backup-20261001-100000.tar.gz" in result.stdout  # inspect output
    assert ["stop", "bot", "worker"] not in cli.compose()
    assert cli.restored() == []

    result = cli.run(input="2\n4\n7\n0\n0\n")
    assert "Invalid option" in result.stdout

    result = cli.run(input="2\n4\n1\n1\n0\n0\n")
    out = result.stdout
    assert result.returncode == 0, out
    assert "REPLACES ALL current data" in out
    assert cli.restored() == [f"/app/backups/{newest.name}"]
    calls = cli.compose()
    safety = ["exec", "-T", "-u", "vipbot", "bot", *TOOL, "create", "--source", "cli"]
    stop = ["stop", "bot", "worker"]
    db_up = ["up", "-d", "--wait", "postgres", "redis"]
    restore = ["run", "--rm", "--no-deps", "-T", "bot", *TOOL, "restore", f"/app/backups/{newest.name}", "--yes"]
    start = ["up", "-d", "bot", "worker"]
    assert [c for c in calls if c in (safety, stop, db_up, restore, start)] == [safety, stop, db_up, restore, start]
    assert "Safety backup: speedvipbot-backup-" in out
    assert len(backups_in(cli)) == 3
    assert "The data was restored" in out


def test_restore_refuses_invalid_backup(cli: Cli) -> None:
    make_tool_backup(cli.backups / "speedvipbot-backup-20261020-100000.tar.gz", valid=False)
    result = cli.run(input="2\n4\n1\n0\n0\n")
    assert "Invalid backup" in result.stdout
    assert "is not a valid backup; it cannot be restored" in result.stdout
    assert ["stop", "bot", "worker"] not in cli.compose()


def test_restore_old_sql_dump(cli: Cli) -> None:
    dump = "--\n-- PostgreSQL database dump\n--\nSELECT 1;\n"
    (cli.backups).mkdir()
    (cli.backups / "kara-20250101-000000.sql.gz").write_bytes(gzip.compress(dump.encode()))
    result = cli.run("restore", "kara-20250101-000000.sql.gz", "--yes")
    assert result.returncode == 0, result.stdout
    assert (cli.state / "restored.sql").read_text() == dump
    assert ["exec", "-T", "postgres", "psql", "-U", "vipbot", "-d", "vipbot", "-v", "ON_ERROR_STOP=1",
            "--single-transaction", "-q"] in cli.compose()
    assert ["up", "-d", "bot", "worker"] in cli.compose()


def test_restore_subcommand_imports_files_from_elsewhere(cli: Cli) -> None:
    outside = make_tool_backup(cli.base / "downloads" / "backup from telegram.tar.gz")
    result = cli.run("restore", str(outside), "--yes")
    assert result.returncode == 0, result.stdout
    [restored] = cli.restored()
    assert restored.startswith("/app/backups/speedvipbot-backup-")
    assert (cli.backups / Path(restored).name).exists()
    assert outside.exists()  # the original file is copied, not moved

    result = cli.run("restore", "nope.tar.gz", "--yes")
    assert result.returncode == 1
    assert "Backup not found" in result.stdout


def test_import_from_path_then_not_now(cli: Cli) -> None:
    src = make_tool_backup(cli.base / "my backup (1).tar.gz")
    result = cli.run(input=f"2\n5\n1\n{src}\n0\n0\n0\n")
    out = result.stdout
    assert result.returncode == 0, out
    [imported] = backups_in(cli)
    assert f"Imported as {imported}" in out
    assert "The backup is valid. Restore it now?" in out
    assert stat.S_IMODE(imported.stat().st_mode) == 0o600
    if os.geteuid() == 0:
        assert imported.stat().st_uid == 1000
    assert ["inspect", f"/app/backups/{imported.name}"] in cli.tool_args()
    assert cli.restored() == []

    # a standard name is kept; importing the same file again never overwrites it
    std = make_tool_backup(cli.base / "speedvipbot-backup-20260101-010101.tar.gz")
    assert cli.run("import", str(std)).returncode == 0
    assert (cli.backups / std.name).exists()
    result = cli.run("import", str(std))
    assert result.returncode == 0
    assert len(backups_in(cli)) == 3
    assert "Restore it with: SpeediT restore speedvipbot-backup-" in result.stdout


def test_import_invalid_file_is_deleted(cli: Cli) -> None:
    bad = make_tool_backup(cli.base / "fake.tar.gz", valid=False)
    result = cli.run(input=f"2\n5\n1\n{bad}\n0\n0\n")
    assert "not a valid SpeedVipBot backup" in result.stdout
    assert backups_in(cli) == []
    junk = cli.base / "photo.jpg"
    junk.write_bytes(b"\xff\xd8\xff not a backup")
    result = cli.run("import", str(junk))
    assert result.returncode == 2
    assert "not a SpeedVipBot backup" in result.stdout
    assert [p for p in cli.backups.iterdir()] == []
    result = cli.run("import", str(cli.base / "missing.tar.gz"))
    assert result.returncode == 1
    assert "File not found" in result.stdout


def test_import_from_url_and_restore_now(cli: Cli) -> None:
    download = make_tool_backup(cli.base / "dl" / "file.bin")
    url = "https://files.example.com/b/speedvipbot-backup-20261021-111111.tar.gz?token=SECRET"
    result = cli.run(input=f"2\n5\n2\n{url}\n1\n1\n0\n0\n", env={"FAKE_DOWNLOAD_FILE": str(download)})
    out = result.stdout
    assert result.returncode == 0, out
    assert (cli.backups / "speedvipbot-backup-20261021-111111.tar.gz").exists()
    assert "/app/backups/speedvipbot-backup-20261021-111111.tar.gz" in cli.restored()
    [dl] = [c for c in cli.curl() if "-o" in c["argv"]]
    assert dl["url"] == url
    assert not any("SECRET" in a for a in dl["argv"])  # the URL is passed through curl's config

    # a link without a file name: the type is detected from the content
    result = cli.run("import", "https://drive.example.com/download?id=42", env={"FAKE_DOWNLOAD_FILE": str(download)})
    assert result.returncode == 0, result.stdout
    assert len(backups_in(cli)) == 3  # two imports + the safety backup of the restore

    result = cli.run("import", "https://files.example.com/missing.tar.gz")
    assert result.returncode == 1
    assert "The download failed" in result.stdout
    result = cli.run("import", "https://bad url/x")
    assert result.returncode == 1
    assert "Invalid URL" in result.stdout
    assert not list(cli.backups.glob(".import-*"))


def test_import_old_sql_dump_keeps_a_safe_name(cli: Cli) -> None:
    dump = cli.base / "old db.sql.gz"
    dump.write_bytes(gzip.compress(b"--\n-- PostgreSQL database dump\n--\n"))
    assert cli.run("import", str(dump)).returncode == 0
    assert cli.run("import", str(dump)).returncode == 0
    names = sorted(p.name for p in cli.backups.glob("*.sql.gz"))
    assert names[0].startswith("old_db-") and names[1] == "old_db.sql.gz"


def test_automatic_backup_settings(cli: Cli) -> None:
    answers = "2\n6\n2\n3\n999\n3\n6\n4\n5\n5\n2\n1\n0\n0\n0\n"
    result = cli.run(input=answers)
    out = result.stdout
    assert result.returncode == 0, out
    assert ["auto"] in cli.tool_args()
    for args in (["auto", "--disable"], ["auto", "--interval", "6"], ["auto", "--keep", "5"],
                 ["auto", "--send", "off"], ["auto", "--enable"]):
        assert args in cli.tool_args(), args
    assert ["auto", "--interval", "999"] not in cli.tool_args()
    assert "Invalid number: enter a value from 1 to 168." in out
    assert "Automatic backups: enabled | every 6h | keep 5 | send to Telegram: off" in out


def test_delete_old_backups_with_the_tool(cli: Cli) -> None:
    for day in range(1, 5):
        make_tool_backup(cli.backups / f"speedvipbot-backup-2026100{day}-100000.tar.gz")
    result = cli.run(input="2\n7\nabc\n7\n2\n0\n0\n0\n")  # bad number; then keep 2 but answer No
    assert "Invalid number" in result.stdout
    assert len(backups_in(cli)) == 4
    result = cli.run(input="2\n7\n2\n1\n0\n0\n")
    assert ["prune", "--keep", "2"] in cli.tool_args()
    assert [p.name for p in backups_in(cli)] == ["speedvipbot-backup-20261003-100000.tar.gz",
                                                 "speedvipbot-backup-20261004-100000.tar.gz"]
    result = cli.run(input="2\n7\n9\n0\n0\n")
    assert "Nothing to delete" in result.stdout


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


def test_restart_from_the_menu(cli: Cli) -> None:
    result = cli.run(input="6\n0\n")
    assert result.returncode == 0, result.stdout
    assert "The bot and the worker were restarted." in result.stdout
    assert ["up", "-d", "--force-recreate", "bot", "worker"] in cli.compose()
    failed = cli.run(input="6\n0\n", env={"FAKE_COMPOSE_FAIL": "up"})
    assert "Restarting the containers failed" in failed.stdout


# ----------------------------------------------------------------------------- uninstall


def test_uninstall_cancel_does_nothing(cli: Cli) -> None:
    before = sorted(p.relative_to(cli.project) for p in cli.project.rglob("*"))
    for answers in ("7\n0\n0\n", "7\n1\n0\n0\n", "7\nx\n0\n0\n"):
        result = cli.run(input=answers)
        assert result.returncode == 0
        assert "Uninstall cancelled. Nothing was changed." in result.stdout
    assert sorted(p.relative_to(cli.project) for p in cli.project.rglob("*")) == before
    assert not cli.compose()


def test_uninstall_keeps_backups(cli: Cli) -> None:
    make_tool_backup(cli.backups / "speedvipbot-backup-20261001-100000.tar.gz")
    bindir = cli.base / "bin"
    bindir.mkdir()
    (bindir / "SpeediT").symlink_to(VIPBOT)
    keep = cli.base / "kept-backups"
    env = {"VIPBOT_BIN_DIR": str(bindir), "VIPBOT_BACKUP_KEEP_DIR": str(keep)}
    result = cli.run(input="7\n1\n1\n", env=env)
    assert result.returncode == 0, result.stdout
    assert "SpeedVipBot has been uninstalled." in result.stdout
    assert ["down", "-v", "--rmi", "local", "--remove-orphans"] in cli.compose()
    assert ["image", "rm", "speedvipbot:latest"] in docker_calls(cli.state)
    assert not cli.project.exists()
    assert not (bindir / "SpeediT").is_symlink()
    kept = sorted(p.name for p in keep.iterdir())
    assert len(kept) == 2  # the old backup + the final one


def test_uninstall_delete_backups(cli: Cli) -> None:
    make_tool_backup(cli.backups / "speedvipbot-backup-20261001-100000.tar.gz")
    keep = cli.base / "kept-backups"
    result = cli.run(input="7\n1\n2\n", env={"VIPBOT_BACKUP_KEEP_DIR": str(keep),
                                             "VIPBOT_BIN_DIR": str(cli.base / "nobin")})
    assert result.returncode == 0, result.stdout
    assert not cli.project.exists()
    assert not keep.exists()


def test_uninstall_aborts_when_docker_fails(cli: Cli) -> None:
    result = cli.run(input="7\n1\n2\n0\n", env={"FAKE_COMPOSE_FAIL": "down"})
    assert "Could not remove the containers" in result.stdout
    assert (cli.project / ".env").exists()


# ----------------------------------------------------------------------------- update (real git)


def test_update_installs_new_commits_and_restarts_the_cli(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    bindir = cli.base / "bin"
    new_head = push_update(pusher)
    result = cli.run(input="3\n1\n0\n", env={"VIPBOT_BIN_DIR": str(bindir)})
    out = result.stdout
    assert result.returncode == 0, out
    assert "Installed version: v1.2.0" in out
    assert "1 new commit(s) on origin/main" in out and "Release 1.0.1" in out
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert "SpeedVipBot updated: v1.2.0" in out and "-> v1.0.1" in out
    calls = cli.compose()
    backup = ["exec", "-T", "-u", "vipbot", "bot", *TOOL, "create", "--source", "cli"]
    order = [backup, ["build"], ["up", "-d", "--remove-orphans"]]
    assert [c for c in calls if c in order] == order
    assert ["image", "prune", "-f"] in docker_calls(cli.state)
    assert "The bot and the worker are running." in out
    # the CLI symlink is re-installed and the updated CLI is started again
    assert (bindir / "SpeediT").resolve() == (cli.project / "scripts" / "SpeediT").resolve()
    assert "Restarting SpeediT with the updated version" in out
    assert out.count("SpeedVipBot control panel (v1.0.1)") == 1
    assert git(cli.project, "status", "--porcelain") == ""  # .env and backups/ are ignored


def test_update_can_be_cancelled(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    old_head = git(cli.project, "rev-parse", "HEAD")
    push_update(pusher)
    result = cli.run(input="3\n0\n0\n")
    assert "Update cancelled" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == old_head
    assert not cli.compose()


def test_update_when_already_up_to_date(repo_cli: tuple[Cli, Path]) -> None:
    cli, _ = repo_cli
    result = cli.run(input="3\n0\n0\n")
    assert "Already up to date" in result.stdout
    assert "1) Rebuild anyway" in result.stdout
    assert not cli.compose()
    result = cli.run(input="3\n1\n0\n")
    # Routine rebuilds skip --pull so they stay fast (Docker still pulls any missing base image).
    assert ["build"] in cli.compose()
    assert ["build", "--pull"] not in cli.compose()
    assert "Rebuilt and restarted v1.2.0." in result.stdout
    assert cli.run("update", "--yes").returncode == 0


def test_update_pull_base_refreshes_docker_base_images(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    push_update(pusher)
    cli.run("update", "--yes", "--pull-base")
    assert ["build", "--pull"] in cli.compose()


def test_update_with_local_changes_stash_or_discard(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    push_update(pusher)
    compose_file = cli.project / "docker-compose.yml"
    original = compose_file.read_text()
    compose_file.write_text(original + "# local edit\n")

    result = cli.run(input="3\n0\n0\n")
    assert "changed locally" in result.stdout and "docker-compose.yml" in result.stdout
    assert "1) Stash and continue" in result.stdout and "2) Discard local changes" in result.stdout
    assert "Update cancelled" in result.stdout

    # no git identity is configured for root on a fresh server: stashing must still work
    result = cli.run(input="3\n1\n1\n0\n")
    assert result.returncode == 0, result.stdout
    assert "Local changes stashed" in result.stdout
    assert "SpeediT update" in git(cli.project, "stash", "list")
    assert "1.0.1" in (cli.project / "app" / "__init__.py").read_text()

    push_update(pusher, "1.0.2")
    compose_file.write_text("broken\n")
    result = cli.run(input="3\n2\n1\n0\n")
    assert "Local changes discarded." in result.stdout
    assert compose_file.read_text() == original
    assert "1.0.2" in (cli.project / "app" / "__init__.py").read_text()


def test_update_diverged_history_can_be_reset(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    (cli.project / "local.txt").write_text("local commit\n")
    git(cli.project, "add", "local.txt")
    git(cli.project, "commit", "-q", "-m", "Local hack")
    result = cli.run(input="3\n1\n0\n0\n")
    assert "has diverged" in result.stdout
    assert "Update cancelled" in result.stdout
    result = cli.run(input="3\n1\n1\n0\n")
    assert result.returncode == 0, result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head


def test_update_failure_rolls_back(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    old_head = git(cli.project, "rev-parse", "HEAD")
    push_update(pusher)
    result = cli.run(input="3\n1\n1\n0\n", env={"FAKE_COMPOSE_FAIL_ONCE": "build"})
    out = result.stdout
    assert "The Docker build failed" in out
    assert "Rolling back to commit" in out
    assert git(cli.project, "rev-parse", "HEAD") == old_head
    assert "Rolled back to v1.2.0" in out
    assert "Restarting SpeediT" not in out
    assert cli.restored() == []  # no migrations ran: no database restore offered


def test_update_failure_after_migrations_offers_the_pre_update_backup(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    old_head = git(cli.project, "rev-parse", "HEAD")
    push_update(pusher, migration=True)
    result = cli.run(input="3\n1\n1\n1\n0\n", env={"FAKE_BOT_CRASH": "1"})
    out = result.stdout
    assert "do not stay up" in out
    assert "Last log lines" in out
    assert ["logs", "--no-color", "--tail=40", "migrate", "bot", "worker"] in cli.compose()
    assert git(cli.project, "rev-parse", "HEAD") == old_head
    [pre_update] = [a for a in cli.tool_args() if a[0] == "create"]
    assert "changed the database structure" in out
    [restored] = cli.restored()
    assert restored.startswith("/app/backups/speedvipbot-backup-")


def test_update_failure_can_keep_the_new_version(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    result = cli.run(input="3\n1\n0\n0\n", env={"FAKE_BOT_CRASH": "1"})
    assert "The new version was kept" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head


def test_update_subcommand(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    new_head = push_update(pusher)
    result = cli.run("update", "--yes")
    assert result.returncode == 0, result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert ["up", "-d", "--remove-orphans"] in cli.compose()
    assert "Restarting SpeediT" not in result.stdout

    # --yes stashes local changes (never discards them) and rolls back automatically on failure
    push_update(pusher, "1.0.2")
    (cli.project / "docker-compose.yml").write_text("changed\n")
    result = cli.run("update", "--yes", env={"FAKE_COMPOSE_FAIL_ONCE": "build"})
    assert result.returncode == 1
    assert "Local changes stashed" in result.stdout
    assert git(cli.project, "rev-parse", "HEAD") == new_head

    # without --yes the questions are read from stdin
    result = cli.run("update", input="0\n")
    assert "Update cancelled" in result.stdout


def test_update_outside_git_checkout(cli: Cli) -> None:
    result = cli.run("update", "--yes")
    assert result.returncode == 1
    assert "not a git checkout" in result.stdout


# ----------------------------------------------------------------------------- updater agent (in-bot updates)


def _agent_request(cli: Cli, action: str, request_id: str = "req1") -> None:
    control = cli.project / "control"
    control.mkdir(exist_ok=True)
    (control / "request.json").write_text(json.dumps({"id": request_id, "action": action, "by": 1000}))


def _agent_status(cli: Cli) -> dict:
    return json.loads((cli.project / "control" / "status.json").read_text())


def test_agent_checks_and_installs_updates(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    old_head = git(cli.project, "rev-parse", "--short", "HEAD")
    new_head = push_update(pusher)
    _agent_request(cli, "check")
    result = cli.run("agent")
    assert result.returncode == 0, result.stdout
    status = _agent_status(cli)
    assert (status["id"], status["action"], status["state"], status["mode"]) == ("req1", "check", "done", "git")
    assert status["current"] == old_head and status["latest"] == new_head[:7]
    assert "Release 1.0.1" in status["changes"]
    assert not (cli.project / "control" / "request.json").exists()

    _agent_request(cli, "update", "req2")
    result = cli.run("agent")
    assert result.returncode == 0, result.stdout
    status = _agent_status(cli)
    assert (status["id"], status["action"], status["state"]) == ("req2", "update", "done")
    assert git(cli.project, "rev-parse", "HEAD") == new_head
    assert "SpeedVipBot updated" in (cli.project / "control" / "update.log").read_text()


def test_agent_reports_a_failed_update(repo_cli: tuple[Cli, Path]) -> None:
    cli, pusher = repo_cli
    push_update(pusher)
    _agent_request(cli, "update")
    cli.run("agent", env={"FAKE_COMPOSE_FAIL_ONCE": "build"})
    status = _agent_status(cli)
    assert status["state"] == "failed" and status["message"]


def test_agent_ignores_missing_or_bad_requests(cli: Cli) -> None:
    assert cli.run("agent").returncode == 0
    assert not (cli.project / "control" / "status.json").exists()
    (cli.project / "control").mkdir(exist_ok=True)
    (cli.project / "control" / "request.json").write_text('{"id": "../../x", "action": "update"}')
    assert cli.run("agent").returncode == 0
    assert not (cli.project / "control" / "status.json").exists()


def test_package_mode_update_up_to_date(cli: Cli) -> None:
    """A licensed customer (package install) checks the license server and is already current."""
    (cli.project / ".install-mode").write_text("package\n")
    (cli.project / "BUILD").write_text("samebuild01\n")
    cli.set_env("LICENSE_SERVER", "http://lic.test:8787")
    cli.set_env("LICENSE_CODE", "SVL-abc")
    result = cli.run("update", "--yes", env={"FAKE_PKG_BUILD": "samebuild01"})
    assert result.returncode == 0 and "Already up to date" in result.stdout


def test_git_install_switches_to_license_updates_when_repo_is_unreachable(repo_cli: tuple[Cli, Path]) -> None:
    """A bot first installed from the (now private) GitHub can no longer fetch; with a license server and
    code in .env it switches itself to license-based updates."""
    cli, _ = repo_cli
    git(cli.project, "remote", "set-url", "origin", "http://127.0.0.1:1/nope.git")  # unreachable
    cli.set_env("LICENSE_SERVER", "http://lic.test:8787")
    cli.set_env("LICENSE_CODE", "SVL-abc")
    result = cli.run("update", "--yes", env={"FAKE_PKG_BUILD": "newbuild0001", "FAKE_DOWNLOAD_FILE": ""})
    assert "license-based updates" in result.stdout
    assert (cli.project / ".install-mode").read_text().strip() == "package"
    assert not (cli.project / ".git").exists()


def test_update_uses_github_token_for_private_repo(repo_cli: tuple[Cli, Path]) -> None:
    """With GITHUB_TOKEN in .env, git commands carry an Authorization header so a private repo can be
    fetched. (The local file origin ignores it, so the update still succeeds.)"""
    cli, pusher = repo_cli
    cli.set_env("GITHUB_TOKEN", "ghp_secrettoken123")
    version = push_update(pusher)
    result = cli.run("update", "--yes")
    assert result.returncode == 0
    assert git(cli.project, "rev-parse", "HEAD") == git(pusher, "rev-parse", "HEAD")
    # the token configures an auth header (git stores it only per-command, never in .git/config)
    assert "extraheader" not in (cli.project / ".git" / "config").read_text()


def test_package_update_follows_a_moved_server(cli: Cli) -> None:
    """When .env's LICENSE_SERVER is unreachable, the updater tries the addresses the bot learned
    (control/servers.json), so updates keep working after the seller moves the license server."""
    (cli.project / ".install-mode").write_text("package\n")
    (cli.project / "BUILD").write_text("samebuild01\n")
    cli.set_env("LICENSE_SERVER", "http://old-dead-ip:8787")
    cli.set_env("LICENSE_CODE", "SVL-abc")
    control = cli.project / "control"
    control.mkdir(exist_ok=True)
    (control / "servers.json").write_text('{"servers": ["http://new-server:8787"]}')
    result = cli.run("update", "--yes", env={"FAKE_PKG_BUILD": "samebuild01"})
    assert result.returncode == 0 and "Already up to date" in result.stdout
    # it reached the learned address after the dead one
    versions = [c for c in cli.curl() if c["url"].endswith("/api/v1/version")]
    assert any("new-server" in c["url"] for c in versions)


def test_package_version_request_is_well_formed(cli: Cli) -> None:
    """Regression: the license-server POST must be a valid curl call (the bug passed '--max-time' as the
    -K config block, so every package-mode update failed with HTTP 000)."""
    (cli.project / ".install-mode").write_text("package\n")
    (cli.project / "BUILD").write_text("samebuild01\n")
    cli.set_env("LICENSE_SERVER", "http://lic.test:8787")
    cli.set_env("LICENSE_CODE", "SVL-abc")
    result = cli.run("update", "--yes", env={"FAKE_PKG_BUILD": "samebuild01"})
    assert result.returncode == 0 and "Already up to date" in result.stdout
    version = [c for c in cli.curl() if c["url"].endswith("/api/v1/version")]
    assert version, "no request reached /api/v1/version"
    assert not version[0]["config_bad"], f"malformed curl config: {version[0]['config_bad']}"
    assert any("--data" in a for a in version[0]["argv"])
