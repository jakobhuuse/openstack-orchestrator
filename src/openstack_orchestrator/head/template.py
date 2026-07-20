"""Rendering the head node's cloud-init launch template.

The rendered template carries an application credential secret in cleartext, so
nothing here writes it anywhere: it is returned, and the command layer decides
where it goes.
"""

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import openstack.config

from openstack_orchestrator.utils.config import PACKAGE_NAME
from openstack_orchestrator.utils.errors import ClusterError

TEMPLATE = "head.yaml.example"

# The keys clouds.yaml holds, which are exactly the three the template needs.
AUTH_URL = "auth_url"
CRED_ID = "application_credential_id"
CRED_SECRET = "application_credential_secret"

# Creating servers and volumes needs a role with write access. `reader` gets a
# head that boots perfectly and then fails at the first `cluster volume create`,
# which is a slow and confusing way to find out.
WRITE_ROLES = {"member", "admin"}


def template_text():
    path = Path(__file__).with_name(TEMPLATE)
    if not path.is_file():
        raise ClusterError(f"{TEMPLATE} missing from the installed package ({path})")
    return path.read_text()


def read_cloud(cloud):
    """Pull the three credential values out of clouds.yaml.

    These are what Horizon hands you when you create an application credential,
    so the alternative is retyping an 87-character secret by hand.
    """
    config = openstack.config.OpenStackConfig()
    names = config.get_cloud_names()
    try:
        region = config.get_one(cloud=cloud)
    except Exception as e:  # noqa: BLE001 - any config problem reads the same to the user
        raise ClusterError(
            f"could not read cloud {cloud!r} from clouds.yaml: {e}\n"
            f"Clouds found: {', '.join(sorted(names)) or 'none'}\n"
            f"Download clouds.yaml from Horizon under Identity -> Application Credentials."
        ) from e

    auth = region.config.get("auth") or {}
    missing = [k for k in (AUTH_URL, CRED_ID, CRED_SECRET) if not auth.get(k)]
    if missing:
        raise ClusterError(
            f"cloud {cloud!r} has no application credential (missing: {', '.join(missing)}).\n"
            f"Its auth_type is {region.config.get('auth_type')!r}. This needs a clouds.yaml "
            f"for an application credential, created in Horizon under "
            f"Identity -> Application Credentials with the 'member' role."
        )
    return auth[AUTH_URL], auth[CRED_ID], auth[CRED_SECRET]


def verify(auth_url, cred_id, cred_secret):
    """Authenticate against Keystone and check the credential can build things.

    Returns (user, project, roles) so the caller can report them. Only Keystone
    is contacted, which matters on tenants that firewall the rest of the API off
    from the outside: the identity endpoint is typically the one port that is
    open, and the role assignment is the thing worth checking.
    """
    from keystoneauth1 import loading
    from keystoneauth1 import session as ks_session

    loader = loading.get_plugin_loader("v3applicationcredential")
    auth = loader.load_from_options(
        auth_url=auth_url,
        application_credential_id=cred_id,
        application_credential_secret=cred_secret,
    )
    try:
        access = auth.get_access(ks_session.Session(auth=auth))
    except Exception as e:  # noqa: BLE001
        raise ClusterError(
            f"the credential did not authenticate against {auth_url}: {e}\n"
            f"Re-run with --no-verify to generate anyway."
        ) from e

    roles = {r.lower() for r in (access.role_names or [])}
    if not roles & WRITE_ROLES:
        raise ClusterError(
            f"this credential has no role that can create servers or volumes "
            f"(needs one of: {', '.join(sorted(WRITE_ROLES))}).\n"
            f"A head built with it would boot fine and then fail at the first "
            f"`cluster volume create`.\n"
            f"Re-create it in Horizon with the 'member' role."
        )
    return (
        access.username or access.user_id,
        access.project_name or access.project_id,
        sorted(roles),
    )


def render(text, values):
    """Substitute the KEY=value lines in the template's env block."""
    for key, value in values.items():
        text, n = re.subn(
            rf"^(\s*){re.escape(key)}=.*$",
            # Both bound as defaults: a replacement callable that closed over the
            # loop variables would substitute whatever the last iteration set.
            lambda m, k=key, v=value: f"{m.group(1)}{k}={v}",
            text,
            flags=re.M,
        )
        if n != 1:
            raise ClusterError(f"template has {n} lines for {key}, expected exactly 1")
    return text


def default_package():
    """Pin to the version doing the generating, so a rebuilt head is identical."""
    try:
        return f"{PACKAGE_NAME}=={version(PACKAGE_NAME)}"
    except PackageNotFoundError:
        return PACKAGE_NAME


def render_template(auth_url, cred_id, cred_secret, name, package):
    """Fill the tracked template in with real values."""
    return render(
        template_text(),
        {
            "OS_AUTH_URL": auth_url,
            "OS_APP_CRED_ID": cred_id,
            "OS_APP_CRED_SECRET": cred_secret,
            "CLUSTER_NAME": name,
            "CLUSTER_PACKAGE": package or default_package(),
        },
    )
