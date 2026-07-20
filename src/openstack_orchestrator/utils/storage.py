"""What every command needs to know about the shared /data.

Whether it is mounted, and who it is exported to. Setting a volume up as /data
in the first place is `cluster volume`'s alone, and lives in volume/data.py.
"""

from pathlib import Path

from openstack_orchestrator.utils.console import info, run
from openstack_orchestrator.utils.errors import ClusterError


def data_device():
    """The device currently backing /data, or None if nothing is mounted there."""
    r = run(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", "/data"])
    return r.stdout.strip() if r.returncode == 0 else None


def write_exports(node_ips):
    """
    Rewrite /etc/exports to exactly this set of compute nodes.
    """
    Path("/etc/exports").write_text(
        "".join(f"/data {ip}(rw,async,no_subtree_check)\n" for ip in node_ips)
    )
    run(["systemctl", "enable", "--now", "nfs-kernel-server"])
    if run(["exportfs", "-ra"]).returncode != 0:
        raise ClusterError("exportfs -ra failed")
    if node_ips:
        info(f"exporting /data to {len(node_ips)} compute nodes")
    else:
        # Silence here would look like success and then fail later as an
        # unexplained empty /data, so say it plainly.
        info("/data is exported to nothing: this cluster has no compute nodes yet")
