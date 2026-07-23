"""System paths and the launch-time environment written by cloud-init."""

import os
from pathlib import Path

from openstack_orchestrator.utils.errors import ClusterError

ENV_FILE = Path("/etc/cluster/cluster.env")
HEAD_KEY = Path("/etc/cluster/id_ed25519")
MUNGE_KEY = Path("/etc/munge/munge.key")
SLURM_CONF = Path("/etc/slurm/slurm.conf")
CGROUP_CONF = Path("/etc/slurm/cgroup.conf")
METADATA = "http://169.254.169.254/openstack/latest/meta_data.json"

DEFAULT_CLUSTER_NAME = "slurm"

PACKAGE_NAME = "openstack-orchestrator"

REPO_URL = "ssh://git@ssh.github.com:443/jakobhuuse/openstack-orchestrator.git"

# The deploy key and its known_hosts, written by the bootstrap. git is pointed
# at them with GIT_SSH_COMMAND, so nothing secret lands in an install spec or a
# world-readable log.
DEPLOY_KEY = Path("/etc/cluster/github_deploy_key")
KNOWN_HOSTS = Path("/etc/cluster/known_hosts")

# Where the bootstrap in head.yaml.example put uv's tool install. It exported
# these for that one shell only, so anything running later has to set them again
# or uv looks in root's default directory and reports the tool as not installed.
# Keep in step with head.yaml.example.
UV_TOOL_DIR = "/opt/uv/tools"
UV_TOOL_BIN_DIR = "/usr/local/bin"
UV_PYTHON_INSTALL_DIR = "/opt/uv/python"


def require_root():
    """Guard for anything that writes system state, or that reads CLUSTER_NAME
    from cluster.env, which is root-only because it holds the credential."""
    if os.geteuid() != 0:
        raise ClusterError("must run as root (use sudo)")


def load_env():
    """Read the key=value file cloud-init wrote from the launch template."""
    try:
        text = ENV_FILE.read_text()
    except FileNotFoundError as e:
        raise ClusterError(
            f"{ENV_FILE} not found. This must run on a head node built from head.yaml."
        ) from e
    except PermissionError as e:
        # Path.exists() reports False when it cannot traverse the directory, so
        # testing that first would blame a missing file for a permission problem.
        raise ClusterError(f"{ENV_FILE} is not readable by this user. Re-run with sudo.") from e
    env = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def cluster_name(env):
    return env.get("CLUSTER_NAME", DEFAULT_CLUSTER_NAME)


def rewrite_env_line(text, key, value):
    """Replace `key=...` in cluster.env's text, appending it if absent."""
    out, replaced = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("#") and "=" in stripped:
            if stripped.split("=", 1)[0].strip() == key:
                indent = line[: len(line) - len(line.lstrip())]
                out.append(f"{indent}{key}={value}")
                replaced = True
                continue
        out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    return "\n".join(out) + "\n"


def set_env_values(values):
    """Update one or more keys in cluster.env in a single atomic write.

    Multiple keys go through one read-modify-write, not one per key.
    """
    try:
        text = ENV_FILE.read_text()
    except OSError as e:
        raise ClusterError(f"could not read {ENV_FILE}: {e}") from e

    for key, value in values.items():
        text = rewrite_env_line(text, key, value)

    tmp = ENV_FILE.with_suffix(".env.tmp")
    try:
        tmp.write_text(text)
        tmp.chmod(0o600)
        os.replace(tmp, ENV_FILE)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise ClusterError(f"could not update {', '.join(values)} in {ENV_FILE}: {e}") from e


def set_env_value(key, value):
    """Update one key in cluster.env, atomically."""
    set_env_values({key: value})
