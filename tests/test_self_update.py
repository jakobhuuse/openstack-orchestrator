from typer.testing import CliRunner

from openstack_orchestrator import config
from openstack_orchestrator.cli import app
from openstack_orchestrator.self_update import cli as self_update_cli
from openstack_orchestrator.self_update import updater as up

CLUSTER_ENV = """\
# ===================== EDIT BEFORE LAUNCHING =====================

# Application credential for this project.
OS_AUTH_URL=https://keystone.example:5000
OS_REGION_NAME=RegionOne
OS_APP_CRED_ID=abc123
OS_APP_CRED_SECRET=s3cr3t

# Names compute nodes <CLUSTER_NAME>-compute-N.
CLUSTER_NAME=cp

# The published package providing the `cluster` command.
CLUSTER_PACKAGE=openstack-orchestrator==1.0.0
"""


def test_rewrite_env_line_changes_only_the_target():
    out = config.rewrite_env_line(CLUSTER_ENV, "CLUSTER_PACKAGE", "openstack-orchestrator==1.2.0")
    assert "CLUSTER_PACKAGE=openstack-orchestrator==1.2.0" in out
    assert "CLUSTER_PACKAGE=openstack-orchestrator==1.0.0" not in out


def test_rewrite_env_line_preserves_the_credential_and_comments():
    """This file is the only copy of the application credential."""
    out = config.rewrite_env_line(CLUSTER_ENV, "CLUSTER_PACKAGE", "openstack-orchestrator==1.2.0")
    for line in (
        "OS_APP_CRED_SECRET=s3cr3t",
        "OS_APP_CRED_ID=abc123",
        "OS_AUTH_URL=https://keystone.example:5000",
        "CLUSTER_NAME=cp",
        "# ===================== EDIT BEFORE LAUNCHING =====================",
        "# The published package providing the `cluster` command.",
    ):
        assert line in out, line
    # No line is lost or duplicated.
    assert len(out.splitlines()) == len(CLUSTER_ENV.splitlines())


def test_rewrite_env_line_keeps_indentation():
    """cluster.env is nested inside cloud-config YAML before cloud-init writes it."""
    out = config.rewrite_env_line("      CLUSTER_NAME=cp\n", "CLUSTER_NAME", "hpc")
    assert out == "      CLUSTER_NAME=hpc\n"


def test_rewrite_env_line_appends_a_missing_key():
    out = config.rewrite_env_line("CLUSTER_NAME=cp\n", "CLUSTER_PACKAGE", "pkg==1.0.0")
    assert "CLUSTER_NAME=cp" in out
    assert out.rstrip().endswith("CLUSTER_PACKAGE=pkg==1.0.0")


def test_rewrite_env_line_ignores_a_commented_out_key():
    """A commented pin is documentation, not the setting in force."""
    text = "# CLUSTER_PACKAGE=pkg==0.1.0\nCLUSTER_PACKAGE=pkg==1.0.0\n"
    out = config.rewrite_env_line(text, "CLUSTER_PACKAGE", "pkg==2.0.0")
    assert "# CLUSTER_PACKAGE=pkg==0.1.0" in out
    assert "CLUSTER_PACKAGE=pkg==2.0.0" in out


def test_set_env_value_is_atomic_and_stays_private(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text(CLUSTER_ENV)
    env_file.chmod(0o600)
    monkeypatch.setattr(config, "ENV_FILE", env_file)

    config.set_env_value("CLUSTER_PACKAGE", "openstack-orchestrator==1.2.0")

    assert "openstack-orchestrator==1.2.0" in env_file.read_text()
    assert "OS_APP_CRED_SECRET=s3cr3t" in env_file.read_text()
    assert env_file.stat().st_mode & 0o777 == 0o600, "must not widen the credential file"
    assert not list(tmp_path.glob("*.tmp")), "temporary file left behind"


def test_uv_env_points_at_the_system_wide_tool_dir(monkeypatch):
    """The bootstrap exported these for one shell only, so they must be set again."""
    monkeypatch.delenv("UV_TOOL_DIR", raising=False)
    monkeypatch.delenv("UV_TOOL_BIN_DIR", raising=False)
    env = up.uv_env()
    assert env["UV_TOOL_DIR"] == config.UV_TOOL_DIR
    assert env["UV_TOOL_BIN_DIR"] == config.UV_TOOL_BIN_DIR


def test_uv_env_defers_to_an_explicit_override(monkeypatch):
    monkeypatch.setenv("UV_TOOL_DIR", "/somewhere/else")
    assert up.uv_env()["UV_TOOL_DIR"] == "/somewhere/else"


def test_pinned_tag_reads_the_tag_from_cluster_env(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text(f"CLUSTER_PACKAGE=git+{up.REPO_URL}@v0.0.2\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    assert up.pinned_tag() == "v0.0.2"


def test_pinned_tag_is_unknown_without_a_recognizable_pin(tmp_path, monkeypatch):
    """A `name==version` pin (the pre-git-install form) or a bare package name
    has no tag in it to read; the pyproject.toml/uv-metadata version, which does
    not have to match the tag actually installed, must play no part here."""
    env_file = tmp_path / "cluster.env"
    env_file.write_text("CLUSTER_PACKAGE=openstack-orchestrator==1.0.0\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    assert up.pinned_tag() == "unknown"


def _fake_run(recorder, returncode=0, stdout="", stderr=""):
    def run(cmd, **kw):
        recorder.append(cmd)
        return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr})()

    return run


def test_upgrade_installs_the_requested_tag(monkeypatch):
    cmds = []
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "run", _fake_run(cmds))
    tag, _output = up.upgrade("1.2.0")
    assert cmds[0][:4] == ["/usr/local/bin/uv", "tool", "install", "--force"]
    assert cmds[0][-1] == f"git+{up.REPO_URL}@v1.2.0"
    assert tag == "v1.2.0"


def test_upgrade_defaults_to_the_latest_tag(monkeypatch):
    cmds = []
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "latest_tag", lambda: "v3.4.5")
    monkeypatch.setattr(up, "run", _fake_run(cmds))
    tag, _output = up.upgrade()
    assert cmds[0][-1] == f"git+{up.REPO_URL}@v3.4.5"
    assert tag == "v3.4.5"


def test_upgrade_normalizes_a_v_prefixed_version(monkeypatch):
    cmds = []
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "run", _fake_run(cmds))
    tag, _output = up.upgrade("v2.0.0")
    assert cmds[0][-1].endswith("@v2.0.0")
    assert tag == "v2.0.0"


def test_record_pin_writes_the_git_spec(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text(CLUSTER_ENV)
    env_file.chmod(0o600)
    monkeypatch.setattr(config, "ENV_FILE", env_file)

    up.record_pin("v1.2.0")

    text = env_file.read_text()
    assert f"CLUSTER_PACKAGE=git+{up.REPO_URL}@v1.2.0" in text
    assert "OS_APP_CRED_SECRET=s3cr3t" in text


def test_self_update_cycle_moves_the_pinned_tag(tmp_path, monkeypatch):
    """Regression: an upgrade must be visible in pinned_tag() afterwards. This
    used to be judged by package metadata (importlib.metadata / `uv tool list`),
    which reports pyproject.toml's version at build time and stays the same
    across releases unless every tag remembers to bump it too, so a real upgrade
    could still be reported as "already on X, nothing changed"."""
    env_file = tmp_path / "cluster.env"
    env_file.write_text(f"CLUSTER_PACKAGE=git+{up.REPO_URL}@v0.0.1\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "run", _fake_run([]))

    before = up.pinned_tag()
    tag, _output = up.upgrade("0.0.2")
    up.record_pin(tag)

    assert before == "v0.0.1"
    assert up.pinned_tag() == "v0.0.2"


runner = CliRunner()


def test_self_update_cli_records_the_new_pin_by_default(monkeypatch):
    calls = {}
    monkeypatch.setattr(self_update_cli, "require_root", lambda: None)
    monkeypatch.setattr(self_update_cli, "pinned_tag", lambda: "v1.0.0")
    monkeypatch.setattr(self_update_cli, "upgrade", lambda version: ("v1.2.0", ""))
    monkeypatch.setattr(self_update_cli, "record_pin", lambda tag: calls.update(tag=tag))

    result = runner.invoke(app, ["self-update"])

    assert result.exit_code == 0, result.output
    assert calls == {"tag": "v1.2.0"}
    assert "v1.0.0 -> v1.2.0" in result.output


def test_self_update_cli_keep_pin_skips_record_pin(monkeypatch):
    monkeypatch.setattr(self_update_cli, "require_root", lambda: None)
    monkeypatch.setattr(self_update_cli, "pinned_tag", lambda: "v1.0.0")
    monkeypatch.setattr(self_update_cli, "upgrade", lambda version: ("v1.2.0", ""))
    monkeypatch.setattr(
        self_update_cli, "record_pin", lambda tag: (_ for _ in ()).throw(AssertionError("called"))
    )

    result = runner.invoke(app, ["self-update", "--keep-pin"])

    assert result.exit_code == 0, result.output
