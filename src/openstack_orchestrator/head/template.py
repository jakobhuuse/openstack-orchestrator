"""Rendering the head node's cloud-init launch template.

The rendered template carries an application credential secret in cleartext, so
nothing here writes it anywhere: it is returned, and the command layer decides
where it goes.
"""

import re
from pathlib import Path

import openstack.config

from openstack_orchestrator.utils.config import REPO_URL
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.git import latest_tag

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


def read_cloud(cloud, clouds_file=None):
    """Pull the three credential values out of clouds.yaml.

    These are what Horizon hands you when you create an application credential,
    so the alternative is retyping an 87-character secret by hand. With no
    clouds_file the SDK's usual search is used (current dir, then
    ~/.config/openstack, ...); a path pins it to exactly that file.
    """
    if clouds_file and not Path(clouds_file).is_file():
        raise ClusterError(f"clouds file not found: {clouds_file}")
    config = (
        openstack.config.OpenStackConfig(config_files=[str(clouds_file)])
        if clouds_file
        else openstack.config.OpenStackConfig()
    )
    names = config.get_cloud_names()
    try:
        region = config.get_one(cloud=cloud)
    except Exception as e:  # noqa: BLE001 - any config problem reads the same to the user
        raise ClusterError(
            f"could not read cloud {cloud!r} from clouds.yaml: {e}",
            f"Clouds found: {', '.join(sorted(names)) or 'none'}",
            "Download clouds.yaml from Horizon under Identity -> Application Credentials.",
        ) from e

    auth = region.config.get("auth") or {}
    missing = [k for k in (AUTH_URL, CRED_ID, CRED_SECRET) if not auth.get(k)]
    if missing:
        raise ClusterError(
            f"cloud {cloud!r} has no application credential (missing: {', '.join(missing)}).",
            f"Its auth_type is {region.config.get('auth_type')!r}.",
            "This needs a clouds.yaml for an application credential, created in Horizon "
            "under Identity -> Application Credentials with the 'member' role.",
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
            f"the credential did not authenticate against {auth_url}: {e}",
            "Re-run with --no-verify to generate anyway.",
        ) from e

    roles = {r.lower() for r in (access.role_names or [])}
    if not roles & WRITE_ROLES:
        raise ClusterError(
            f"this credential has no role that can create servers or volumes "
            f"(needs one of: {', '.join(sorted(WRITE_ROLES))}).",
            "A head built with it would boot fine and then fail at the first "
            "`cluster volume create`.",
            "Re-create it in Horizon with the 'member' role.",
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
    """Pin to the latest release tag, so a fresh head installs the newest
    release without the operator naming a version.

    A bare git+ URL rather than the PEP 508 `name @ url` form: cluster.env is
    sourced by the bootstrap, and a value with spaces would run `@` as a command
    and abort the boot. Resolved over the git remote at generate time, which the
    operator can reach since they fetch this generator the same way. `--package`
    overrides it, for an older release or generating offline.
    """
    # Ensure GitHub SSH uses the ssh.github.com host on port 443 so installs
    # succeed from environments that block outbound TCP/22 but allow TCP/443.
    repo = REPO_URL
    if "github.com" in repo:
        m = re.search(r"github\.com[:/](.+)$", repo)
        if m:
            path = m.group(1).lstrip("/")
            return f"git+ssh://git@ssh.github.com:443/{path}@{latest_tag()}"
    return f"git+{REPO_URL}@{latest_tag()}"


def render_template(auth_url, cred_id, cred_secret, name, package, deploy_key_b64=None):
    """Fill the tracked template in with real values.

    The deploy key is left as its CHANGEME placeholder unless one is supplied,
    since it is a secret the operator provides, not something read from
    clouds.yaml.
    """
    values = {
        "OS_AUTH_URL": auth_url,
        "OS_APP_CRED_ID": cred_id,
        "OS_APP_CRED_SECRET": cred_secret,
        "CLUSTER_NAME": name,
        "CLUSTER_PACKAGE": package or default_package(),
    }
    if deploy_key_b64:
        values["CLUSTER_DEPLOY_KEY_B64"] = deploy_key_b64
    return render(template_text(), values)
