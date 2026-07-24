import re
import subprocess

import pytest
from typer.testing import CliRunner

from openstack_orchestrator.errors import ClusterError
from openstack_orchestrator.head import cli as head_cli
from openstack_orchestrator.head import setup, template


def test_template_ships_with_the_package():
    """The generator is useless if the template did not make it into the wheel."""
    assert template.template_text().startswith("#cloud-config")


def test_bootstrap_script_ships_with_the_package():
    """The head has no checkout, so this copy is the only one it can run."""
    assert setup.script_path().read_text().startswith("#!/bin/bash")


def test_template_has_no_real_credential():
    """The tracked template must stay free of real values."""
    text = template.template_text()
    for key in ("OS_AUTH_URL", "OS_APP_CRED_ID", "OS_APP_CRED_SECRET"):
        line = re.search(rf"^\s*{key}=(.*)$", text, re.M)
        assert line, f"{key} missing from template"
        assert "CHANGEME" in line.group(1)


def test_render_template_substitutes_every_value():
    out = template.render_template(
        "https://keystone.example:5000", "abc123", "s3cr3t", "hpc", "pkg==9.9.9"
    )
    assert "=CHANGEME" not in out
    assert "OS_AUTH_URL=https://keystone.example:5000" in out
    assert "OS_APP_CRED_ID=abc123" in out
    assert "OS_APP_CRED_SECRET=s3cr3t" in out
    assert "CLUSTER_NAME=hpc" in out
    assert "CLUSTER_PACKAGE=pkg==9.9.9" in out


def test_render_preserves_indentation():
    """The env block is nested inside cloud-config YAML, so indentation is load-bearing."""
    out = template.render(template.template_text(), {"CLUSTER_NAME": "hpc"})
    assert re.search(r"^      CLUSTER_NAME=hpc$", out, re.M)


def test_render_rejects_a_key_the_template_does_not_have():
    """Silently substituting nothing would emit a template still full of CHANGEME."""
    with pytest.raises(ClusterError):
        template.render(template.template_text(), {"NOT_A_REAL_KEY": "x"})


def test_default_package_pins_to_the_latest_release(monkeypatch):
    monkeypatch.setattr(template, "latest_tag", lambda: "v2.3.4")
    pkg = template.default_package()
    # A bare git+ URL (no `name @ ` prefix, no spaces) so cluster.env sources.
    assert pkg.startswith("git+")
    assert pkg.endswith("@v2.3.4")
    assert " " not in pkg


def test_reader_only_credential_is_refused():
    """A reader credential boots a head fine and fails much later, so catch it here."""
    assert not (template.WRITE_ROLES & {"reader"})
    assert "member" in template.WRITE_ROLES


def test_generated_template_is_valid_cloud_config():
    """It is pasted into Horizon verbatim, so a YAML slip would only show up at boot."""
    yaml = pytest.importorskip("yaml")
    out = template.render_template(
        "https://keystone.example:5000", "abc123", "s3cr3t", "cp", "pkg==1.0.0"
    )
    parsed = yaml.safe_load(out)
    paths = {f["path"] for f in parsed["write_files"]}
    assert "/etc/cluster/cluster.env" in paths
    assert parsed["runcmd"]
    env = next(f["content"] for f in parsed["write_files"] if f["path"].endswith("cluster.env"))
    assert "CHANGEME" not in env


def test_cluster_env_block_is_shell_sourceable(tmp_path, monkeypatch):
    """The bootstrap does `. /etc/cluster/cluster.env`, so every value has to be
    a plain assignment. The `name @ url` spec form has spaces, which makes `@` a
    command and aborts the boot; a bare git+ URL must stay sourceable."""
    yaml = pytest.importorskip("yaml")
    monkeypatch.setattr(template, "latest_tag", lambda: "v1.2.3")
    out = template.render_template(
        "https://keystone.example:5000", "abc123", "s3cr3t", "slurm", None
    )
    env = next(
        f["content"]
        for f in yaml.safe_load(out)["write_files"]
        if f["path"].endswith("cluster.env")
    )
    script = tmp_path / "env.sh"
    script.write_text(env)
    r = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f". {script}"], capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr


runner = CliRunner()


def test_head_setup_cli_calls_run_head_setup(monkeypatch):
    calls = []
    monkeypatch.setattr(head_cli, "run_head_setup", lambda: calls.append(True))

    result = runner.invoke(head_cli.setup_app, [])

    assert result.exit_code == 0, result.output
    assert calls == [True]


def test_head_yaml_cli_verifies_by_default_and_prints_the_template(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        head_cli,
        "read_cloud",
        lambda cloud, clouds_file: ("https://keystone.example:5000", "id", "secret"),
    )
    monkeypatch.setattr(
        head_cli,
        "verify",
        lambda *a: calls.setdefault("verified", a) or ("svc", "proj", ["member"]),
    )
    monkeypatch.setattr(
        head_cli,
        "render_template",
        lambda auth_url, cred_id, cred_secret, name, package: (
            calls.update(rendered=(auth_url, cred_id, cred_secret, name, package))
            or "TEMPLATE-TEXT"
        ),
    )

    result = runner.invoke(head_cli.yaml_app, ["--name", "hpc"])

    assert result.exit_code == 0, result.output
    assert "TEMPLATE-TEXT" in result.output
    assert "verified" in calls
    assert calls["rendered"] == ("https://keystone.example:5000", "id", "secret", "hpc", None)


def test_head_yaml_cli_no_verify_skips_verify(monkeypatch):
    monkeypatch.setattr(head_cli, "read_cloud", lambda cloud, clouds_file: ("url", "id", "secret"))
    monkeypatch.setattr(
        head_cli, "verify", lambda *a: (_ for _ in ()).throw(AssertionError("verify called"))
    )
    monkeypatch.setattr(head_cli, "render_template", lambda *a: "TEMPLATE-TEXT")

    result = runner.invoke(head_cli.yaml_app, ["--no-verify"])

    assert result.exit_code == 0, result.output
    assert "TEMPLATE-TEXT" in result.output


def test_head_yaml_cli_output_writes_a_0600_file(tmp_path, monkeypatch):
    monkeypatch.setattr(head_cli, "read_cloud", lambda cloud, clouds_file: ("url", "id", "secret"))
    monkeypatch.setattr(head_cli, "verify", lambda *a: ("svc", "proj", ["member"]))
    monkeypatch.setattr(head_cli, "render_template", lambda *a: "TEMPLATE-TEXT")
    out_path = tmp_path / "head.yaml"

    result = runner.invoke(head_cli.yaml_app, ["-o", str(out_path)])

    assert result.exit_code == 0, result.output
    assert out_path.read_text() == "TEMPLATE-TEXT"
    assert out_path.stat().st_mode & 0o777 == 0o600


class FakeRegion:
    def __init__(self, config):
        self.config = config


class FakeOpenStackConfig:
    def __init__(self, regions_by_name, config_files=None):
        self._regions = regions_by_name
        self.config_files = config_files

    def get_cloud_names(self):
        return list(self._regions)

    def get_one(self, cloud):
        if cloud not in self._regions:
            raise Exception(f"no such cloud {cloud!r}")
        return self._regions[cloud]


def test_read_cloud_returns_the_three_credential_values(monkeypatch):
    region = FakeRegion(
        {
            "auth": {
                "auth_url": "https://keystone.example:5000",
                "application_credential_id": "abc123",
                "application_credential_secret": "s3cr3t",
            }
        }
    )
    monkeypatch.setattr(
        template.openstack.config,
        "OpenStackConfig",
        lambda config_files=None: FakeOpenStackConfig({"openstack": region}, config_files),
    )

    result = template.read_cloud("openstack")

    assert result == ("https://keystone.example:5000", "abc123", "s3cr3t")


def test_read_cloud_rejects_a_clouds_file_that_does_not_exist(tmp_path):
    with pytest.raises(ClusterError) as excinfo:
        template.read_cloud("openstack", clouds_file=tmp_path / "missing.yaml")
    assert "clouds file not found" in str(excinfo.value)


def test_read_cloud_lists_known_clouds_when_the_name_is_wrong(monkeypatch):
    region = FakeRegion({"auth": {}})
    monkeypatch.setattr(
        template.openstack.config,
        "OpenStackConfig",
        lambda config_files=None: FakeOpenStackConfig(
            {"prod": region, "dev": region}, config_files
        ),
    )

    with pytest.raises(ClusterError) as excinfo:
        template.read_cloud("staging")
    message = str(excinfo.value)
    assert "prod" in message and "dev" in message


def test_read_cloud_reports_which_credential_fields_are_missing(monkeypatch):
    region = FakeRegion(
        {"auth": {"auth_url": "https://keystone.example:5000"}, "auth_type": "password"}
    )
    monkeypatch.setattr(
        template.openstack.config,
        "OpenStackConfig",
        lambda config_files=None: FakeOpenStackConfig({"openstack": region}, config_files),
    )

    with pytest.raises(ClusterError) as excinfo:
        template.read_cloud("openstack")
    message = str(excinfo.value)
    assert "application_credential_id" in message
    assert "application_credential_secret" in message
    assert "password" in message


class FakeAccess:
    def __init__(self, role_names, username=None, user_id=None, project_name=None, project_id=None):
        self.role_names = role_names
        self.username = username
        self.user_id = user_id
        self.project_name = project_name
        self.project_id = project_id


class FakeAppCredAuth:
    def __init__(self, access=None, error=None):
        self._access = access
        self._error = error

    def get_access(self, session):
        if self._error:
            raise self._error
        return self._access


class FakeLoader:
    def __init__(self, auth):
        self._auth = auth

    def load_from_options(self, **kw):
        return self._auth


def _patch_loader(monkeypatch, auth):
    monkeypatch.setattr("keystoneauth1.loading.get_plugin_loader", lambda name: FakeLoader(auth))


def test_verify_returns_user_project_and_sorted_roles(monkeypatch):
    access = FakeAccess(role_names=["Member", "reader"], username="svc", project_name="cp-project")
    _patch_loader(monkeypatch, FakeAppCredAuth(access=access))

    user, project, roles = template.verify("https://keystone.example:5000", "id", "secret")

    assert user == "svc"
    assert project == "cp-project"
    assert roles == ["member", "reader"]


def test_verify_falls_back_to_ids_when_names_are_unset(monkeypatch):
    access = FakeAccess(role_names=["member"], user_id="u-1", project_id="p-1")
    _patch_loader(monkeypatch, FakeAppCredAuth(access=access))

    user, project, _roles = template.verify("https://keystone.example:5000", "id", "secret")

    assert user == "u-1"
    assert project == "p-1"


def test_verify_raises_when_authentication_fails(monkeypatch):
    _patch_loader(monkeypatch, FakeAppCredAuth(error=Exception("401 Unauthorized")))

    with pytest.raises(ClusterError) as excinfo:
        template.verify("https://keystone.example:5000", "id", "secret")
    assert "did not authenticate" in str(excinfo.value)


def test_verify_refuses_a_reader_only_credential(monkeypatch):
    """A reader credential boots a head fine and only fails at the first
    `cluster volume create`, so this has to catch it before that."""
    access = FakeAccess(role_names=["reader"], username="svc", project_name="cp-project")
    _patch_loader(monkeypatch, FakeAppCredAuth(access=access))

    with pytest.raises(ClusterError) as excinfo:
        template.verify("https://keystone.example:5000", "id", "secret")
    assert "no role that can create servers" in str(excinfo.value)
