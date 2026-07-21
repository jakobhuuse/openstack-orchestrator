import re
import subprocess

import pytest

from openstack_orchestrator.head import setup, template
from openstack_orchestrator.utils import ClusterError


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
        "https://keystone.example:5000", "abc123", "s3cr3t", "hpc", "pkg==9.9.9", "a2V5LWI2NA=="
    )
    # No env line is left as a placeholder. (The bootstrap script legitimately
    # mentions CHANGEME in its own deploy-key guard, so match the assignment
    # form rather than the bare word.)
    assert "=CHANGEME" not in out
    assert "OS_AUTH_URL=https://keystone.example:5000" in out
    assert "OS_APP_CRED_ID=abc123" in out
    assert "OS_APP_CRED_SECRET=s3cr3t" in out
    assert "CLUSTER_NAME=hpc" in out
    assert "CLUSTER_PACKAGE=pkg==9.9.9" in out
    assert "CLUSTER_DEPLOY_KEY_B64=a2V5LWI2NA==" in out


def test_render_template_leaves_the_deploy_key_placeholder_when_none_given():
    """The deploy key is a secret the operator supplies, so an unfilled template
    keeps its placeholder rather than emptying the line."""
    out = template.render_template(
        "https://keystone.example:5000", "abc123", "s3cr3t", "hpc", "pkg==9.9.9"
    )
    assert "CLUSTER_DEPLOY_KEY_B64=CHANGEME" in out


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
        "https://keystone.example:5000", "abc123", "s3cr3t", "cp", "pkg==1.0.0", "a2V5LWI2NA=="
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
        "https://keystone.example:5000", "abc123", "s3cr3t", "slurm", None, "a2V5LWI2NA=="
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
