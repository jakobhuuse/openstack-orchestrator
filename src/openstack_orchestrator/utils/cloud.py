"""Everything that talks to the OpenStack API.

The head discovers its own image, network, subnet and security groups and
reuses them for every compute node, so nothing about the cluster's shape has to
be configured twice.
"""

import base64
import json
import re
import time
import urllib.request

import keystoneauth1.exceptions as keystone_exceptions
import openstack

from openstack_orchestrator.utils.config import METADATA, load_env, require_root
from openstack_orchestrator.utils.console import warn
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.userdata import compute_user_data


def connect():
    try:
        return openstack.connect(cloud="openstack")
    except Exception as e:  # noqa: BLE001 - surface any auth/config problem plainly
        raise ClusterError(f"could not connect to OpenStack: {e}") from e


def attr(obj, name, default=None):
    """Read a field from an SDK object or a plain dict.

    The SDK returns nested things like server.image and server.flavor as objects
    in some versions and dicts in others, and the head runs whatever Ubuntu
    packages that day.
    """
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def self_id():
    """Our own instance UUID, straight from the metadata service."""
    try:
        with urllib.request.urlopen(METADATA, timeout=10) as r:
            return json.load(r)["uuid"]
    except Exception as e:  # noqa: BLE001
        raise ClusterError(f"could not read instance metadata: {e}") from e


def boot_volume_image_id(conn, server):
    """The image a boot-from-volume instance was built from.

    Nova leaves `server.image` empty for a volume-backed instance since it only
    tracks the volume it boots from, not what that volume was made from. Horizon's
    Source: Image + Create New Volume: Yes has Cinder create that volume from an
    image, and Cinder remembers the source in the volume's `volume_image_metadata`
    regardless of how big the volume ended up (a size matching the flavor's disk
    is Horizon's own default, not a sign the instance booted any other way).
    """
    root_device = server.root_device_name
    if not root_device:
        return None
    for att in conn.compute.volume_attachments(server.id):
        if att.device != root_device:
            continue
        vol = conn.block_storage.get_volume(att.volume_id)
        image_id = (vol.volume_image_metadata or {}).get("image_id")
        if image_id:
            return image_id
    return None


def discover(conn):
    """Everything about the cluster's shape, learned from the head itself.

    Compute nodes are built to match the head, so image/network/security groups
    are never configured by hand and cannot drift apart.
    """
    server = conn.compute.get_server(self_id())
    if server is None:
        raise ClusterError(
            "could not find this instance via the API. Check the credential's project."
        )

    net_name = next(iter(server.addresses), None)
    if not net_name:
        raise ClusterError("this instance has no network attached")

    fixed_ip = None
    for addr in server.addresses[net_name]:
        if addr.get("OS-EXT-IPS:type") == "fixed":
            fixed_ip = addr["addr"]
            break
    if not fixed_ip:
        raise ClusterError(f"no fixed IP found on network {net_name}")

    network = conn.network.find_network(net_name, ignore_missing=False)
    subnets = list(conn.network.subnets(network_id=network.id))
    if not subnets:
        raise ClusterError(f"network {net_name} has no subnet")
    cidrs = [s.cidr for s in subnets]

    groups = [n for n in (attr(g, "name") for g in (server.security_groups or [])) if n]
    if not groups:
        raise ClusterError("this instance has no security group; compute nodes could not reach it")

    image_id = attr(server.image, "id") or boot_volume_image_id(conn, server)
    if not image_id:
        raise ClusterError(
            "could not determine this instance's image.",
            "This instance was booted from a volume whose own metadata does not "
            "record a source image either.",
            "Relaunch with Source: Image and Create New Volume: No, or attach a "
            "volume Cinder created from an image.",
        )

    return {
        "id": server.id,
        "name": server.name,
        "ip": fixed_ip,
        "network": net_name,
        "network_id": network.id,
        "cidrs": cidrs,
        "security_groups": groups,
        "image_id": image_id,
    }


def bootstrap():
    """require root, connect, and read this instance's own facts and env.

    The sequence nearly every command needs, in the order it has to happen:
    root first, since CLUSTER_NAME and the credential live in the root-only
    cluster.env, then the API connection, then this instance's own facts.
    """
    require_root()
    conn = connect()
    facts = discover(conn)
    env = load_env()
    return conn, facts, env


def api_retry(fn, *a, tries=5, delay=10, **kw):
    """Call an API function, retrying transient server-side failures.

    This cloud's Nova has been seen returning 500 mid-poll with
    oslo_db.exception.DBConnectionError, which is the control plane having a bad
    moment, not anything wrong with the request. Building a cluster makes API
    calls for ~15 minutes, so meeting one is likely, and a traceback there
    strands the instances it already created.

    A connection dropping mid-call (a proxy hiccup, "Connection aborted") is
    the same kind of transient failure, just one level below HTTP: keystoneauth1
    itself calls this class RetriableConnectionFailure. Left uncaught here, it
    used to propagate all the way to the top-level handler, which mislabeled it
    as an authentication problem, since it is also (like a real auth failure) a
    keystoneauth1 ClientException.
    """
    last = None
    for attempt in range(tries):
        try:
            return fn(*a, **kw)
        except Exception as e:  # noqa: BLE001 - re-raised below unless transient
            last = e
            if isinstance(e, openstack.exceptions.HttpException):
                # 5xx is the control plane failing. 4xx is us: a bad request, a
                # missing resource, a credential without the role. Retrying that
                # just delays the real error by 40 seconds.
                transient = e.status_code is None or e.status_code >= 500
            elif isinstance(e, openstack.exceptions.SDKException):
                transient = True  # connection/timeout failures below HTTP
            elif isinstance(e, keystone_exceptions.RetriableConnectionFailure):
                transient = True  # a dropped connection, not a rejected credential
            else:
                raise  # not an API problem at all, do not mask it
            if not transient:
                raise
            if attempt < tries - 1:
                warn(f"API call failed ({type(e).__name__}), retrying in {delay}s")
                time.sleep(delay)
    raise last


def wait_gone(conn, srv, timeout=300):
    """Poll until a deleted server actually disappears, so its name and index
    are free before we recreate it."""
    end = time.time() + timeout
    while time.time() < end:
        if api_retry(conn.compute.find_server, srv.id, ignore_missing=True) is None:
            return
        time.sleep(5)
    raise ClusterError(f"{srv.name} did not finish deleting within {timeout}s")


def wait_active(conn, srv, timeout=900):
    """Poll a server to ACTIVE, tolerating transient API failures."""
    end = time.time() + timeout
    while time.time() < end:
        s = api_retry(conn.compute.get_server, srv.id)
        if s.status == "ACTIVE":
            return s
        if s.status == "ERROR":
            raise ClusterError(f"{srv.name} went to ERROR. Check it in Horizon, then re-run.")
        time.sleep(5)
    raise ClusterError(f"{srv.name} was still {s.status} after {timeout}s. Re-run `cluster up`.")


def node_index(name):
    m = re.search(r"-(\d+)$", name)
    return int(m.group(1)) if m else 0


def existing_nodes(conn, cluster_name):
    """Compute nodes this tool created, identified by metadata we set ourselves.

    Nothing else is ever touched: `down` can only delete what `up` tagged.
    """
    out = []
    for s in api_retry(lambda: list(conn.compute.servers(details=True))):
        meta = s.metadata or {}
        if meta.get("cluster") == cluster_name and meta.get("role") == "compute":
            out.append(s)
    return sorted(out, key=lambda s: node_index(s.name))


def server_ip(server, net_name):
    for addr in (server.addresses or {}).get(net_name, []):
        if addr.get("OS-EXT-IPS:type") == "fixed":
            return addr["addr"]
    return None


def node_entries(conn, facts, cluster_name):
    """(name, fixed IP) for every compute node that currently has one.

    /etc/hosts, the NFS export and slurm.conf's NodeName are all re-derived from
    this on every `up`, `down` and `rebuild`, so a node missing its fixed IP
    (stuck in ERROR, mid-rebuild, a transient API hiccup) is excluded rather
    than aborting whatever the caller was actually trying to do to other nodes.
    It is picked back up automatically once it has an IP again. This matches
    `compute_node_ips` in volume/data.py, which tolerates the same situation for
    the same reason.
    """
    entries = []
    for s in existing_nodes(conn, cluster_name):
        ip = server_ip(api_retry(conn.compute.get_server, s.id), facts["network"])
        if ip:
            entries.append((s.name, ip))
        else:
            warn(f"{s.name} has no fixed IP; excluding it from /etc/hosts and the /data export")
    return entries


def create_compute_node(conn, facts, cluster_name, name, flavor_id):
    """Create one compute node matching the head's image, network and groups.

    The metadata is what makes the node ours: `down`, `rebuild` and the /data
    export all identify this cluster's nodes by these two keys and nothing else.
    """
    return conn.compute.create_server(
        name=name,
        image_id=facts["image_id"],
        flavor_id=flavor_id,
        networks=[{"uuid": facts["network_id"]}],
        security_groups=[{"name": g} for g in facts["security_groups"]],
        user_data=base64.b64encode(compute_user_data(facts, name).encode()).decode(),
        metadata={"cluster": cluster_name, "role": "compute"},
    )
