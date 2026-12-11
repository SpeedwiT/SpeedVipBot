"""One-line installer `install.sh`, run against stub docker/apt-get/systemctl/curl binaries.

The repository is cloned from a local copy of this checkout (with the working-tree versions of the
installer, the CLI, docker-compose.yml and .env.example committed), so no network is needed.
Root-only steps use the test-only overrides documented at the top of install.sh.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from tests.test_cli import INSTALL, ROOT, base_env, compose_calls, curl_calls, docker_calls, env_lines, git, make_stubs

TOKEN = "123456789:AAEexampleTokenForTestsOnly0123456789"
TOKEN2 = "555555555:CCGanotherTokenForInstallerTests_0123"
EXAMPLE_KEYS = [line.split("=", 1)[0] for line in (ROOT / ".env.example").read_text().splitlines()
                if "=" in line and not line.startswith("#")]


@pytest.fixture(scope="module")
def source_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    src = tmp_path_factory.mktemp("src") / "SpeedVipBot"
    subprocess.run(["git", "clone", "-q", str(ROOT), str(src)], check=True)
    for rel in ("install.sh", "scripts/SpeediT", ".env.example", "docker-compose.yml", ".gitignore"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, src / rel)
    git(src, "add", "-A")
    git(src, "commit", "-q", "--allow-empty", "-m", "Working tree for installer tests")
    git(src, "branch", "-q", "-f", "dev")
    return src


class Installer:
    def __init__(self, base: Path, repo: Path) -> None:
        self.base = base
        self.repo = repo
        self.dir = base / "opt" / "SpeedVipBot"
        self.bin = base / "bin"
        self.stubs, self.state = make_stubs(base)
        self.env_file = self.dir / ".env"

    def run(self, *args: str, env: dict[str, str] | None = None, stdin: str = "") -> subprocess.CompletedProcess:
        full_env = base_env(
            self.base, self.stubs, self.state,
            VIPBOT_REPO=str(self.repo),
            VIPBOT_DIR=str(self.dir),
            VIPBOT_BIN_DIR=str(self.bin),
            VIPBOT_NONINTERACTIVE="1",
            VIPBOT_SKIP_DOCKER_INSTALL="1",
            VIPBOT_SKIP_START="1",
            VIPBOT_DOCKER_DAEMON_JSON=str(self.base / "docker" / "daemon.json"),
            BOT_TOKEN=TOKEN,
            ADMIN_IDS="1000, 2000",
        )
        for key, value in (env or {}).items():
            if value is None:
                full_env.pop(key, None)
            else:
                full_env[key] = value
        return subprocess.run(["bash", str(INSTALL), *args], input=stdin, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, env=full_env, timeout=300)

    def env(self) -> dict[str, str]:
        return env_lines(self.env_file.read_text())

    def compose(self) -> list[list[str]]:
        return compose_calls(self.state, self.dir)


@pytest.fixture
def installer(tmp_path: Path, source_repo: Path) -> Installer:
    return Installer(tmp_path, source_repo)


def test_noninteractive_install_creates_a_complete_env(installer: Installer) -> None:
    result = installer.run()
    out = result.stdout
    assert result.returncode == 0, out
    env = installer.env()
    assert sorted(env) == sorted(EXAMPLE_KEYS)
    assert env["BOT_TOKEN"] == TOKEN
    assert env["ADMIN_IDS"] == "1000,2000"
    assert env["OPENROUTER_API_KEY"] == ""
    assert env["AI_MODEL"] == "openrouter/auto" and env["TIMEZONE"] == "Asia/Tehran"
    for key in ("POSTGRES_PASSWORD", "REDIS_PASSWORD"):
        assert len(env[key]) == 48 and all(c in "0123456789abcdef" for c in env[key]), key
    assert env["POSTGRES_PASSWORD"] != env["REDIS_PASSWORD"]
    assert len(base64.urlsafe_b64decode(env["SECRET_KEY"])) == 32
    Fernet(env["SECRET_KEY"].encode())  # a valid Fernet key
    assert stat.S_IMODE(installer.env_file.stat().st_mode) == 0o600

    backups = installer.dir / "backups"
    assert backups.is_dir() and stat.S_IMODE(backups.stat().st_mode) == 0o750
    if os.geteuid() == 0:
        assert backups.stat().st_uid == 1000

    link = installer.bin / "SpeediT"
    assert link.is_symlink() and link.resolve() == (installer.dir / "scripts" / "SpeediT").resolve()
    assert os.access(link, os.X_OK)

    apt = (installer.state / "apt-get.log").read_text()
    assert "update" in apt and "install -y --no-install-recommends ca-certificates curl git openssl gzip" in apt
    assert ["pull", "-q", "hello-world"] in docker_calls(installer.state)
    assert not installer.compose()  # VIPBOT_SKIP_START
    [getme] = curl_calls(installer.state)
    assert getme["url"] == f"https://api.telegram.org/bot{TOKEN}/getMe"
    assert not any(TOKEN in arg for arg in getme["argv"])
    assert "Telegram accepted the token: @FakeVipBot" in out
    assert "SpeedVipBot is installed" in out and "https://t.me/FakeVipBot" in out
    assert "outside Iran" in out
    assert str(installer.env_file) in out

    # the installed CLI finds its project through the symlink
    cli_env = base_env(installer.base, installer.stubs, installer.state)
    version = subprocess.run([str(link), "version"], capture_output=True, text=True, env=cli_env)
    assert version.returncode == 0 and "SpeedVipBot v" in version.stdout


def test_rerun_keeps_secrets_and_updates_given_values(installer: Installer) -> None:
    assert installer.run(env={"OPENROUTER_API_KEY": "sk-or-v1-" + "f" * 64}).returncode == 0
    first = installer.env()
    with installer.env_file.open("a") as fh:
        fh.write("# my own note\nCUSTOM_SETTING=1\n")

    result = installer.run(env={"BOT_TOKEN": TOKEN2, "ADMIN_IDS": None, "OPENROUTER_API_KEY": None})
    assert result.returncode == 0, result.stdout
    second = installer.env()
    for key in ("POSTGRES_PASSWORD", "REDIS_PASSWORD", "SECRET_KEY", "ADMIN_IDS", "OPENROUTER_API_KEY"):
        assert second[key] == first[key], key
    assert second["BOT_TOKEN"] == TOKEN2
    text = installer.env_file.read_text()
    assert "# my own note" in text and "CUSTOM_SETTING=1" in text
    assert (installer.dir / ".env.bak").exists()
    assert "existing secrets are kept" in result.stdout

    # without any values the existing ones are reused
    third = installer.run(env={"BOT_TOKEN": None, "ADMIN_IDS": None})
    assert third.returncode == 0, third.stdout
    assert installer.env() == second


def test_rerun_adds_new_settings_from_the_example(installer: Installer) -> None:
    assert installer.run().returncode == 0
    lines = [line for line in installer.env_file.read_text().splitlines() if not line.startswith("LOG_LEVEL=")]
    installer.env_file.write_text("\n".join(lines) + "\n")
    result = installer.run()
    assert "Added the new setting LOG_LEVEL." in result.stdout
    assert installer.env()["LOG_LEVEL"] == "INFO"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"BOT_TOKEN": None}, "BOT_TOKEN is required"),
        ({"BOT_TOKEN": "not-a-token"}, "Invalid bot token"),
        ({"FAKE_TG_BAD_TOKENS": TOKEN}, "Telegram rejected this token: Unauthorized"),
        ({"ADMIN_IDS": None}, "ADMIN_IDS is required"),
        ({"ADMIN_IDS": "12a"}, "Invalid admin IDs"),
    ],
)
def test_noninteractive_validation_errors(installer: Installer, env: dict, message: str) -> None:
    result = installer.run(env=env)
    assert result.returncode == 1
    assert message in result.stdout
    assert "Unexpected" not in result.stdout


def test_unreachable_telegram_only_warns(installer: Installer) -> None:
    result = installer.run(env={"FAKE_CURL_OFFLINE": "1"})
    assert result.returncode == 0, result.stdout
    assert "Could not reach api.telegram.org" in result.stdout
    assert installer.env()["BOT_TOKEN"] == TOKEN


def test_interactive_prompts_come_from_the_terminal_not_stdin(installer: Installer) -> None:
    answers = installer.base / "answers.txt"
    answers.write_text(f"bad-token\n{TOKEN2}\n12x\n 777 ,888\nshort\nsk-or-v1-{'b' * 64}\n")
    script = INSTALL.read_text()
    # simulate `curl ... | bash`: the script itself arrives on stdin
    full_env = base_env(installer.base, installer.stubs, installer.state,
                        VIPBOT_REPO=str(installer.repo), VIPBOT_DIR=str(installer.dir),
                        VIPBOT_BIN_DIR=str(installer.bin), VIPBOT_SKIP_DOCKER_INSTALL="1",
                        VIPBOT_SKIP_START="1", VIPBOT_TTY=str(answers))
    result = subprocess.run(["bash"], input=script, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, env=full_env, timeout=300)
    out = result.stdout
    assert result.returncode == 0, out
    assert "Invalid bot token (input)" in out
    assert "Invalid admin IDs (input)" in out
    assert "does not look like an API key" in out
    env = installer.env()
    assert env["BOT_TOKEN"] == TOKEN2
    assert env["ADMIN_IDS"] == "777,888"
    assert env["OPENROUTER_API_KEY"] == "sk-or-v1-" + "b" * 64


def test_docker_hub_blocked_configures_a_mirror(installer: Installer) -> None:
    daemon = installer.base / "docker" / "daemon.json"
    daemon.parent.mkdir()
    daemon.write_text('{"log-driver": "json-file"}\n')
    result = installer.run(env={"FAKE_DOCKER_PULL_FAIL": "1"})
    out = result.stdout
    assert result.returncode == 0, out
    assert "Docker Hub is not reachable" in out
    config = json.loads(daemon.read_text())
    assert config == {"log-driver": "json-file", "registry-mirrors": ["https://mirror.gcr.io"]}
    assert "restart docker" in (installer.state / "systemctl.log").read_text()
    assert "through the mirror" in out
    assert list(daemon.parent.glob("daemon.json.bak.*"))

    # a second run does not add the mirror twice
    result = installer.run(env={"FAKE_DOCKER_PULL_FAIL": "1"})
    assert json.loads(daemon.read_text())["registry-mirrors"] == ["https://mirror.gcr.io"]


def test_start_builds_and_waits_for_the_bot(installer: Installer) -> None:
    result = installer.run(env={"VIPBOT_SKIP_START": None, "VIPBOT_WAIT_INTERVAL": "0"})
    out = result.stdout
    assert result.returncode == 0, out
    assert ["up", "-d", "--build"] in installer.compose()
    assert "Database migrations completed." in out
    assert "SpeedVipBot is running." in out
    assert "Status:     running" in out


def test_start_failure_shows_the_logs(installer: Installer) -> None:
    result = installer.run(env={"VIPBOT_SKIP_START": None, "VIPBOT_WAIT_INTERVAL": "0", "FAKE_COMPOSE_FAIL": "up"})
    assert result.returncode == 1
    assert ["logs", "--no-color", "--tail=60", "migrate", "bot"] in installer.compose()
    assert "Common causes" in result.stdout
    assert (installer.bin / "SpeediT").is_symlink()  # the CLI is installed before the start


def test_crashing_bot_is_reported(installer: Installer) -> None:
    result = installer.run(env={"VIPBOT_SKIP_START": None, "VIPBOT_WAIT_INTERVAL": "0", "FAKE_BOT_CRASH": "1"})
    assert result.returncode == 1
    assert "The bot container stopped or restarted (restarting 3)" in result.stdout
    assert "Common causes" in result.stdout


def test_branch_option_and_existing_foreign_directory(installer: Installer) -> None:
    result = installer.run("--branch", "dev")
    assert result.returncode == 0, result.stdout
    assert git(installer.dir, "rev-parse", "--abbrev-ref", "HEAD") == "dev"

    other = installer.base / "other"
    other.mkdir()
    (other / "file.txt").write_text("not ours")
    result = installer.run("--dir", str(other))
    assert result.returncode == 1
    assert "is not a SpeedVipBot checkout" in result.stdout

    result = installer.run("--bogus")
    assert result.returncode == 1 and "Unknown option: --bogus" in result.stdout
    help_result = installer.run("--help")
    assert help_result.returncode == 0 and "--non-interactive" in help_result.stdout


def test_installer_is_english_only() -> None:
    text = INSTALL.read_text(encoding="utf-8").replace("،", "")
    assert not any("؀" <= ch <= "ۿ" for ch in text)
