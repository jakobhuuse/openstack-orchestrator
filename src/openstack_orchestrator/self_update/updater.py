"""Upgrading the orchestrator on the head node.

Only the head runs this package. It is not on any index: it is installed
straight from the private GitHub repo, by release tag, over SSH with a
read-only deploy key. `cluster self-update` with no version moves to the newest
vX.Y.Z tag; with one it pins to that exact tag, which is also how you roll back.
"""

import os
import re
import shutil
from importlib.metadata import PackageNotFoundError, version

from openstack_orchestrator.utils.config import (
    PACKAGE_NAME,
    REPO_URL,
    UV_PYTHON_INSTALL_DIR,
    UV_TOOL_BIN_DIR,
    UV_TOOL_DIR,
    set_env_value,
)
from openstack_orchestrator.utils.console import info, run
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.git import git_env, latest_tag

UPGRADE_TIMEOUT = 300


def uv_env():
    """Environment for uv: the head's system-wide tool install, plus the SSH
    command that lets git read the private repo."""
    env = git_env()
    env.setdefault("UV_TOOL_DIR", UV_TOOL_DIR)
    env.setdefault("UV_TOOL_BIN_DIR", UV_TOOL_BIN_DIR)
    env.setdefault("UV_PYTHON_INSTALL_DIR", UV_PYTHON_INSTALL_DIR)
    return env


def uv_path():
    uv = shutil.which("uv", path=f"{UV_TOOL_BIN_DIR}:{os.environ.get('PATH', '')}")
    if not uv:
        raise ClusterError(
            "uv is not installed, so this head cannot upgrade itself.",
            "It is what installed the orchestrator in the first place, so a head "
            "missing it was not built from head.yaml.",
            "Install it with: curl -fsSL https://astral.sh/uv/install.sh | "
            "UV_INSTALL_DIR=/usr/local/bin sh",
        )
    return uv


def running_version():
    """The version of the code executing right now, not what is on disk."""
    try:
        return version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "unknown"


def installed_version():
    """The version uv now has installed, which after an upgrade is the new one.

    Read back from uv rather than from this process: the running interpreter
    keeps the metadata it started with, so it would report the old version. The
    package carries its version in metadata regardless of the git source, so
    `uv tool list` still prints `openstack-orchestrator vX.Y.Z`.
    """
    r = run([uv_path(), "tool", "list"], env=uv_env())
    if r.returncode != 0:
        return "unknown"
    m = re.search(rf"^{re.escape(PACKAGE_NAME)} v(\S+)$", r.stdout, re.M)
    return m.group(1) if m else "unknown"


def upgrade(target=None):
    """Reinstall the orchestrator from the private repo at a release tag.

    With no target it moves to the newest vX.Y.Z tag; with one it pins to that
    exact tag, which is how you roll back. Always `install --force` rather than
    `uv tool upgrade`, because the source is a git tag and upgrade cannot
    discover a newer one.
    """
    uv = uv_path()
    tag = f"v{target.lstrip('v')}" if target else latest_tag()
    # A bare git+ URL, not the PEP 508 `name @ url` form: this same spec is
    # written to cluster.env, which the bootstrap sources, and a value with
    # spaces would run `@` as a command and abort the boot.
    spec = f"git+{REPO_URL}@{tag}"
    info(f"installing {spec}")

    r = run([uv, "tool", "install", "--force", spec], env=uv_env(), timeout=UPGRADE_TIMEOUT)
    output = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise ClusterError(
            "uv failed to install the new version:",
            output,
            "The currently installed version is untouched, so this head still works.",
        )
    return output


def record_pin(new_version):
    """Point CLUSTER_PACKAGE at the git spec for what is now installed.

    cluster.env is what a re-run of the bootstrap reads, so leaving a stale pin
    there means a later repair would quietly reinstall the old version. The pin
    is the full git spec at the tag matching the installed version (releases are
    tagged v<version>), so a rebuilt head lands on exactly this build.
    """
    spec = f"git+{REPO_URL}@v{new_version}"
    set_env_value("CLUSTER_PACKAGE", spec)
    info(f"recorded CLUSTER_PACKAGE={spec}")
