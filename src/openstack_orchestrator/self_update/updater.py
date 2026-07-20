"""Upgrading the orchestrator on the head node.

Only the head runs this package: compute nodes get munge, slurmd and Apptainer
and nothing else. So an upgrade here is a local operation with no cluster-wide
consequence, and nothing has to be drained or restarted for it.
"""

import os
import re
import shutil
from importlib.metadata import PackageNotFoundError, version

from openstack_orchestrator.utils.config import (
    PACKAGE_NAME,
    UV_PYTHON_INSTALL_DIR,
    UV_TOOL_BIN_DIR,
    UV_TOOL_DIR,
    set_env_value,
)
from openstack_orchestrator.utils.console import info, run
from openstack_orchestrator.utils.errors import ClusterError

UPGRADE_TIMEOUT = 300


def uv_env():
    """Environment for uv, pointing it at the head's system-wide tool install.

    Set explicitly rather than inherited: the bootstrap exported these for the
    one shell that ran it, so by the time anyone runs this they are long gone
    and uv would default to the calling user's own directory.
    """
    env = dict(os.environ)
    env.setdefault("UV_TOOL_DIR", UV_TOOL_DIR)
    env.setdefault("UV_TOOL_BIN_DIR", UV_TOOL_BIN_DIR)
    env.setdefault("UV_PYTHON_INSTALL_DIR", UV_PYTHON_INSTALL_DIR)
    return env


def uv_path():
    uv = shutil.which("uv", path=f"{UV_TOOL_BIN_DIR}:{os.environ.get('PATH', '')}")
    if not uv:
        raise ClusterError(
            "uv is not installed, so this head cannot upgrade itself.\n"
            "It is what installed the orchestrator in the first place, so a head "
            "missing it was not built from head.yaml.\n"
            "Install it with: curl -fsSL https://astral.sh/uv/install.sh | "
            "UV_INSTALL_DIR=/usr/local/bin sh"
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
    keeps the metadata it started with, so it would report the old version.
    """
    r = run([uv_path(), "tool", "list"], env=uv_env())
    if r.returncode != 0:
        return "unknown"
    m = re.search(rf"^{re.escape(PACKAGE_NAME)} v(\S+)$", r.stdout, re.M)
    return m.group(1) if m else "unknown"


def upgrade(target=None):
    """Upgrade, or move to an exact version when `target` is given.

    `uv tool upgrade` only ever moves forward, so pinning to an exact version
    goes through `install --force`, which is also what makes rolling back to a
    known-good release possible.
    """
    uv = uv_path()
    if target:
        spec = f"{PACKAGE_NAME}=={target}"
        cmd = [uv, "tool", "install", "--force", spec]
        info(f"installing {spec}")
    else:
        cmd = [uv, "tool", "upgrade", PACKAGE_NAME]
        info(f"upgrading {PACKAGE_NAME} to the latest release")

    r = run(cmd, env=uv_env(), timeout=UPGRADE_TIMEOUT)
    output = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise ClusterError(
            f"uv failed to install the new version:\n{output}\n"
            f"The currently installed version is untouched, so this head still works."
        )
    return output


def record_pin(new_version):
    """Point CLUSTER_PACKAGE at what is now installed.

    cluster.env is what a re-run of the bootstrap reads, so leaving a stale pin
    there means a later repair would quietly reinstall the old version.
    """
    spec = f"{PACKAGE_NAME}=={new_version}"
    set_env_value("CLUSTER_PACKAGE", spec)
    info(f"recorded CLUSTER_PACKAGE={spec}")
