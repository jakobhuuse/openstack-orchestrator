"""Turning an attached Cinder volume into the cluster's /data.

Only `cluster volume` does any of this. What the other commands need from
/data, whether it is mounted and who it is exported to, stays in utils.storage.
"""

from pathlib import Path

from openstack_orchestrator.utils.cloud import api_retry, existing_nodes, server_ip
from openstack_orchestrator.utils.console import info, run, warn
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.remote import ssh
from openstack_orchestrator.utils.storage import data_device, write_exports

# Directories the shared volume is laid out with, owned by the login user so a
# driver running on the head can write to them.
SHARED_DIRS = ("work", "apptainer-cache", "tmp", ".nextflow")


def block_devices():
    """
    Whole block devices, by full path. Used to spot the one that appears
    after an attach, rather than assuming /dev/vdb.
    """
    return set(run(["lsblk", "-dnpo", "NAME"]).stdout.split())


def blkid(dev, field):
    return run(["blkid", "-o", "value", "-s", field, dev]).stdout.strip()


def compute_node_ips(conn, facts, cluster_name):
    """Fixed IPs of this cluster's compute nodes, for the /data export."""
    out = []
    for s in existing_nodes(conn, cluster_name):
        ip = server_ip(s, facts["network"])
        if ip:
            out.append(ip)
    return out


def check_nfsd_threads(threads):
    """Warn if nfsd is not actually running the configured number of threads.

    rpc.nfsd reads its config only at startup and `enable --now` will not
    restart an nfsd that is already up, so attaching onto a running server can
    leave the old count in place. Ask the kernel rather than trust the file we
    just wrote, so a config written but never read surfaces here rather than as
    an unexplained slow /data.
    """
    reported = Path("/proc/fs/nfsd/threads")
    if not reported.exists():  # nfsd not up; nothing to compare against.
        return
    actual = reported.read_text().strip()
    if actual != str(threads):
        warn(
            f"nfsd is running {actual} threads, not the configured {threads}."
            "/data will serve the cluster more slowly than it should."
            "Apply with: sudo systemctl restart nfs-kernel-server"
        )


def configure_nfsd_threads(threads):
    """Size the nfsd thread pool.

    Kept out of write_exports because that runs on every `up`, `rebuild` and
    `down` to refresh the client list, and folding this in would silently reset
    a tuned thread count back to the default each time.
    """
    Path("/etc/nfs.conf.d").mkdir(parents=True, exist_ok=True)
    Path("/etc/nfs.conf.d/threads.conf").write_text(
        "# Written by `cluster volume attach`. Do not edit; it is overwritten.\n"
        f"[nfsd]\nthreads={threads}\n"
    )
    run(["systemctl", "enable", "--now", "nfs-kernel-server"])
    check_nfsd_threads(threads)


def make_filesystem(dev, force_format):
    """Ensure `dev` holds xfs, without ever destroying data by accident."""
    fs = blkid(dev, "TYPE")
    if fs == "xfs":
        info(f"{dev} already holds xfs, keeping it")
        return
    if fs == "":
        info(f"{dev} is blank, creating xfs")
    elif force_format:
        warn(f"--force-format: DESTROYING the {fs} filesystem on {dev}")
        run(["wipefs", "-a", dev])
    else:
        # Never reformat a volume that holds someone's data. The caller asked
        # for a volume by name, and a name is not a promise that it is empty.
        raise ClusterError(
            f"{dev} already holds a {fs} filesystem, not xfs.",
            "Refusing to format: that would destroy whatever is on it.",
            "Mount it by hand to keep it, or pass --force-format to erase it.",
        )
    if run(["mkfs.xfs", "-f", dev]).returncode != 0:
        raise ClusterError(f"mkfs.xfs failed on {dev}")


def mount_data(dev):
    """Mount `dev` at /data and record it in fstab, by UUID."""
    uuid = blkid(dev, "UUID")
    if not uuid:
        raise ClusterError(f"no filesystem UUID on {dev} after formatting")

    Path("/data").mkdir(parents=True, exist_ok=True)
    # Mount by UUID, not by device path: the kernel can name the same volume
    # differently across reboots, and an fstab pointing at the wrong disk is
    # a bad way to find that out.
    fstab = Path("/etc/fstab")
    kept = [ln for ln in fstab.read_text().splitlines() if " /data " not in ln]
    fstab.write_text("\n".join([*kept, f"UUID={uuid} /data xfs defaults,_netdev 0 2", ""]))

    if run(["mountpoint", "-q", "/data"]).returncode != 0:
        if run(["mount", "/data"]).returncode != 0:
            raise ClusterError("mount /data failed; check `dmesg` and /etc/fstab")
    info(f"mounted {dev} (UUID={uuid}) at /data")

    run(["chown", "ubuntu:ubuntu", "/data"])
    for d in SHARED_DIRS:
        (Path("/data") / d).mkdir(exist_ok=True)
        run(["chown", "ubuntu:ubuntu", str(Path("/data") / d)])
    # /etc/profile.d/cluster-tmp.sh is written by head-setup.sh at boot, not
    # here: profile.d is only read by login shells, and this command necessarily
    # runs after you have already logged in.


def setup_data(dev, force_format, node_ips, nfsd_threads):
    """Make `dev` into /data: format if safe, mount, export to `node_ips`."""
    current = data_device()
    if current and current != dev:
        raise ClusterError(
            f"/data is already mounted from {current}, so {dev} cannot become /data.",
            "This command manages the single shared /data volume.",
            "To grow storage, extend the existing volume instead:",
            "  openstack volume set --size <bigger> <name> && sudo xfs_growfs /data",
            f"To genuinely replace it, unmount and detach {current} first.",
        )
    make_filesystem(dev, force_format)
    mount_data(dev)
    configure_nfsd_threads(nfsd_threads)
    write_exports(node_ips)


def refresh_data_mounts(conn, facts, cluster_name):
    """Make compute nodes pick up a changed /data."""
    nodes = [s for s in existing_nodes(conn, cluster_name) if s.status == "ACTIVE"]
    if not nodes:
        return
    info(f"refreshing /data on {len(nodes)} compute nodes")
    for s in nodes:
        ip = server_ip(api_retry(conn.compute.get_server, s.id), facts["network"])
        if ip:
            ssh(
                ip,
                "sudo umount -l /data 2>/dev/null; "
                "sudo systemctl restart data.automount 2>/dev/null; true",
                timeout=30,
            )
