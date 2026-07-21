"""Reading the private repo the orchestrator installs from.

The package is on no index, so both the launch-template generator and the head's
self-update reach GitHub directly: to list release tags, and (through uv) to
clone. The head authenticates with a read-only deploy key; a developer laptop
with no such key falls back to its own SSH access.
"""

import os
import re

from openstack_orchestrator.utils.config import DEPLOY_KEY, KNOWN_HOSTS, REPO_URL
from openstack_orchestrator.utils.console import run
from openstack_orchestrator.utils.errors import ClusterError

# Only plain vMAJOR.MINOR.PATCH releases count as "latest". A pre-release like
# v2.0.0-rc1 stays reachable by an explicit version but never wins the pick.
SEMVER_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def git_ssh_command():
    """How git should reach github.com, or None to use ambient SSH.

    On the head this is the read-only deploy key and a known_hosts we control.
    accept-new pins github.com's host key on first use and refuses a later
    change, which is the right balance for an unattended host talking to one
    known remote. When the key is absent (a developer laptop), returns None so
    git uses that machine's own SSH access.
    """
    if not DEPLOY_KEY.exists():
        return None
    return (
        f"ssh -i {DEPLOY_KEY} -o IdentitiesOnly=yes "
        f"-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={KNOWN_HOSTS}"
    )


def git_env():
    """os.environ plus GIT_SSH_COMMAND when the head holds a deploy key.

    Read by both `git ls-remote` here and the `git clone` uv runs to install,
    so neither the install spec nor any log carries the key.
    """
    env = dict(os.environ)
    ssh = git_ssh_command()
    if ssh:
        env["GIT_SSH_COMMAND"] = ssh
    return env


def parse_latest_tag(ls_remote_output):
    """The highest vMAJOR.MINOR.PATCH tag in `git ls-remote --tags` output.

    An annotated tag appears twice, as refs/tags/x and the dereferenced
    refs/tags/x^{}; both reduce to the same tag. Kept pure so the version
    ordering can be tested without a network.
    """
    best = None
    for line in ls_remote_output.splitlines():
        ref = line.strip().split("\t")[-1]
        if not ref.startswith("refs/tags/"):
            continue
        tag = ref[len("refs/tags/") :].removesuffix("^{}")
        m = SEMVER_TAG.match(tag)
        if not m:
            continue
        key = tuple(int(g) for g in m.groups())
        if best is None or key > best[0]:
            best = (key, tag)
    return best[1] if best else None


def latest_tag():
    """The newest release tag in the repo, discovered over the git remote.

    `git ls-remote` reuses the same authenticated remote as the install, so no
    separate GitHub API token is needed and a deploy key works as well as a
    developer's own SSH access.
    """
    r = run(["git", "ls-remote", "--tags", REPO_URL], env=git_env(), timeout=60)
    if r.returncode != 0:
        raise ClusterError(
            f"could not list release tags from {REPO_URL}:",
            (r.stderr or r.stdout).strip() or "git ls-remote failed",
            f"Check that the deploy key at {DEPLOY_KEY} (or your own SSH access) can "
            "read the repo, and that github.com is reachable.",
        )
    tag = parse_latest_tag(r.stdout)
    if not tag:
        raise ClusterError(
            f"no vX.Y.Z release tags found in {REPO_URL}.",
            "Cut a release by pushing a tag like v1.0.0, or name a version explicitly.",
        )
    return tag
