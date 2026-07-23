"""Reading the public repo the orchestrator installs from.

The package is on no index, so both the launch-template generator and the
head's self-update reach GitHub directly over plain HTTPS.
"""

import re

from openstack_orchestrator.utils.config import REPO_URL
from openstack_orchestrator.utils.console import run
from openstack_orchestrator.utils.errors import ClusterError

# Only plain vMAJOR.MINOR.PATCH releases count as "latest". A pre-release like
# v2.0.0-rc1 stays reachable by an explicit version but never wins the pick.
SEMVER_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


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
    """The newest release tag in the repo, discovered over the git remote."""
    r = run(["git", "ls-remote", "--tags", REPO_URL], timeout=60)
    if r.returncode != 0:
        raise ClusterError(
            f"could not list release tags from {REPO_URL}:",
            (r.stderr or r.stdout).strip() or "git ls-remote failed",
            "Check that github.com is reachable.",
        )
    tag = parse_latest_tag(r.stdout)
    if not tag:
        raise ClusterError(
            f"no vX.Y.Z release tags found in {REPO_URL}.",
            "Cut a release by pushing a tag like v1.0.0, or name a version explicitly.",
        )
    return tag
