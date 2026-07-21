"""Upgrading the orchestrator on the head node.

Only the head runs this package. It is not on any index: it is installed
straight from the private GitHub repo, by release tag, over SSH with a
read-only deploy key. `cluster self-update` with no version moves to the newest
vX.Y.Z tag; with one it pins to that exact tag, which is also how you roll back.
"""

import os
import re
import shutil

from openstack_orchestrator.utils.config import (
    REPO_URL,
    UV_PYTHON_INSTALL_DIR,
    UV_TOOL_BIN_DIR,
    UV_TOOL_DIR,
    load_env,
    set_env_value,
)
from openstack_orchestrator.utils.console import info, run
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.git import git_env, latest_tag

UPGRADE_TIMEOUT = 300

PINNED_TAG_RE = re.compile(r"@(v\d+\.\d+\.\d+)$")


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


def pinned_tag():
    """The release tag CLUSTER_PACKAGE currently points at, or "unknown".

    Read from the pin itself rather than package metadata. `importlib.metadata`
    and `uv tool list` both report the version pyproject.toml had at build time,
    which only matches the git tag actually installed if every release remembers
    to bump it in lockstep; drift there would make every self-update report
    "already on X" regardless of which tag just got installed. The pin carries no
    such assumption: this module is the only thing that writes it, and always
    writes the tag it just installed.
    """
    spec = load_env().get("CLUSTER_PACKAGE", "")
    m = PINNED_TAG_RE.search(spec)
    return m.group(1) if m else "unknown"


def upgrade(target=None):
    """Reinstall the orchestrator from the private repo at a release tag.

    With no target it moves to the newest vX.Y.Z tag; with one it pins to that
    exact tag, which is how you roll back. Always `install --force` rather than
    `uv tool upgrade`, because the source is a git tag and upgrade cannot
    discover a newer one. Returns the tag installed and uv's own output.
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
    return tag, output


def record_pin(tag):
    """Point CLUSTER_PACKAGE at the git spec for the tag just installed.

    cluster.env is what a re-run of the bootstrap reads, so leaving a stale pin
    there means a later repair would quietly reinstall the old release. Takes the
    tag `upgrade()` actually installed, not a value reconstructed from package
    metadata, since that metadata does not reliably track the tag (see
    `pinned_tag`).
    """
    spec = f"git+{REPO_URL}@{tag}"
    set_env_value("CLUSTER_PACKAGE", spec)
    info(f"recorded CLUSTER_PACKAGE={spec}")
