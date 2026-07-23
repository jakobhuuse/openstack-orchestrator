"""Verifying and installing a new application credential."""

from openstack_orchestrator.head.template import verify
from openstack_orchestrator.utils.config import load_env, set_env_values
from openstack_orchestrator.utils.errors import ClusterError


def rotate_credential(cred_id, cred_secret):
    """Verify a new application credential, then swap it into cluster.env.

    Checked against Keystone before anything is written, so a mistyped or
    under-scoped credential is caught here rather than as a confusing
    authentication failure on the next `cluster` command.
    """
    auth_url = load_env().get("OS_AUTH_URL")
    if not auth_url:
        raise ClusterError("OS_AUTH_URL missing from cluster.env; this does not look like a head")
    user, project, roles = verify(auth_url, cred_id, cred_secret)
    set_env_values({"OS_APP_CRED_ID": cred_id, "OS_APP_CRED_SECRET": cred_secret})
    return user, project, roles
