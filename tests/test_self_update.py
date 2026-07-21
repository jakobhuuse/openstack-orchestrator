import pytest

from openstack_orchestrator.self_update import updater as up
from openstack_orchestrator.utils import config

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


@pytest.mark.parametrize(
    ("listing", "expected"),
    [
        ("openstack-orchestrator v1.2.0\n- cluster\n", "1.2.0"),
        ("virtualenv v21.4.2\n- virtualenv\nopenstack-orchestrator v2.0.0\n", "2.0.0"),
        ("virtualenv v21.4.2\n- virtualenv\n", "unknown"),
    ],
)
def test_installed_version_parses_uv_tool_list(listing, expected, monkeypatch):
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(
        up, "run", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": listing})()
    )
    assert up.installed_version() == expected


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
    up.upgrade("1.2.0")
    assert cmds[0][:4] == ["/usr/local/bin/uv", "tool", "install", "--force"]
    assert cmds[0][-1] == f"openstack-orchestrator @ git+{up.REPO_URL}@v1.2.0"


def test_upgrade_defaults_to_the_latest_tag(monkeypatch):
    cmds = []
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "latest_tag", lambda: "v3.4.5")
    monkeypatch.setattr(up, "run", _fake_run(cmds))
    up.upgrade()
    assert cmds[0][-1] == f"openstack-orchestrator @ git+{up.REPO_URL}@v3.4.5"


def test_upgrade_normalizes_a_v_prefixed_version(monkeypatch):
    cmds = []
    monkeypatch.setattr(up, "uv_path", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(up, "uv_env", dict)
    monkeypatch.setattr(up, "run", _fake_run(cmds))
    up.upgrade("v2.0.0")
    assert cmds[0][-1].endswith("@v2.0.0")


def test_record_pin_writes_the_git_spec(tmp_path, monkeypatch):
    env_file = tmp_path / "cluster.env"
    env_file.write_text(CLUSTER_ENV)
    env_file.chmod(0o600)
    monkeypatch.setattr(config, "ENV_FILE", env_file)

    up.record_pin("1.2.0")

    text = env_file.read_text()
    assert f"CLUSTER_PACKAGE=openstack-orchestrator @ git+{up.REPO_URL}@v1.2.0" in text
    assert "OS_APP_CRED_SECRET=s3cr3t" in text
