"""The shared /data volume: filesystem, mount and NFS export."""

import sys
from pathlib import Path

from openstack_orchestrator.utils.cloud import api_retry, existing_nodes, server_ip
from openstack_orchestrator.utils.console import info, run, warn
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.remote import ssh

# nfsd's stock 8 threads is the usual reason /data feels slow with the whole
# cluster on it. Every node's reads and writes queue behind those 8. The right
# number tracks how many requests the clients have in flight, NOT the head's
# core count.
NFSD_THREADS = 128


def block_devices():
    """Whole block devices, by full path. Used to spot the one that appears
    after an attach, rather than assuming /dev/vdb: the guest names devices in
    attach order, so a second volume lands on vdc and a hardcoded path misses."""
    return set(run(["lsblk", "-dnpo", "NAME"]).stdout.split())


def blkid(dev, field):
    return run(["blkid", "-o", "value", "-s", field, dev]).stdout.strip()


def data_device():
    """The device currently backing /data, or None if nothing is mounted there."""
    r = run(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", "/data"])
    return r.stdout.strip() if r.returncode == 0 else None


def compute_node_ips(conn, facts, cluster_name):
    """Fixed IPs of this cluster's compute nodes, for the /data export."""
    out = []
    for s in existing_nodes(conn, cluster_name):
        ip = server_ip(s, facts["network"])
        if ip:
            out.append(ip)
    return out


def check_nfsd_threads():
    """Warn if nfsd is not actually running NFSD_THREADS threads.

    rpc.nfsd reads its config only at startup and `enable --now` will not
    restart an nfsd that is already up, so attaching onto a running server can
    leave the old count in place. Ask the kernel rather than trust the file we
    just wrote, so a config written but never read surfaces here rather than as
    an unexplained slow /data.
    """
    threads = Path("/proc/fs/nfsd/threads")
    if not threads.exists():  # nfsd not up; nothing to compare against.
        return
    actual = threads.read_text().strip()
    if actual != str(NFSD_THREADS):
        warn(
            f"nfsd is running {actual} threads, not the configured "
            f"{NFSD_THREADS}. /data will serve the cluster more slowly than it "
            f"should. Apply with: sudo systemctl restart nfs-kernel-server"
        )


def write_exports(node_ips):
    Path("/etc/exports").write_text(
        "".join(f"/data {ip}(rw,async,no_subtree_check)\n" for ip in node_ips)
    )
    # Written here rather than in head-setup.sh so that re-running an attach,
    # which is the documented fix for a bad export, also re-applies this.
    Path("/etc/nfs.conf.d").mkdir(parents=True, exist_ok=True)
    Path("/etc/nfs.conf.d/threads.conf").write_text(
        "# Written by `cluster volume attach`. Do not edit; it is overwritten.\n"
        f"[nfsd]\nthreads={NFSD_THREADS}\n"
    )
    run(["systemctl", "enable", "--now", "nfs-kernel-server"])
    if run(["exportfs", "-ra"]).returncode != 0:
        raise ClusterError("exportfs -ra failed")
    check_nfsd_threads()
    if node_ips:
        info(f"exporting /data to {len(node_ips)} compute nodes")
    else:
        # Silence here would look like success and then fail later as an
        # unexplained empty /data, so say it plainly.
        info("/data is exported to nothing: this cluster has no compute nodes yet")


def setup_data(dev, force_format, node_ips):
    """Make `dev` into /data: format if safe, mount, export to `node_ips`."""
    current = data_device()
    if current and current != dev:
        raise ClusterError(
            f"/data is already mounted from {current}, so {dev} cannot become /data.\n"
            f"       This command manages the single shared /data volume.\n"
            f"       To grow storage, extend the existing volume instead:\n"
            f"         openstack volume set --size <bigger> <name> && sudo xfs_growfs /data\n"
            f"       To genuinely replace it, unmount and detach {current} first."
        )
    fs = blkid(dev, "TYPE")
    if fs == "xfs":
        info(f"{dev} already holds xfs, keeping it")
    elif fs == "":
        info(f"{dev} is blank, creating xfs")
        if run(["mkfs.xfs", "-f", dev]).returncode != 0:
            raise ClusterError(f"mkfs.xfs failed on {dev}")
    elif force_format:
        print(
            f"warning: --force-format: DESTROYING the {fs} filesystem on {dev}",
            file=sys.stderr,
        )
        run(["wipefs", "-a", dev])
        if run(["mkfs.xfs", "-f", dev]).returncode != 0:
            raise ClusterError(f"mkfs.xfs failed on {dev}")
    else:
        # Never reformat a volume that holds someone's data. The caller asked
        # for a volume by name, and a name is not a promise that it is empty.
        raise ClusterError(
            f"{dev} already holds a {fs} filesystem, not xfs.\n"
            f"       Refusing to format: that would destroy whatever is on it.\n"
            f"       Mount it by hand to keep it, or pass --force-format to erase it."
        )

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
    for d in ("work", "apptainer-cache", "tmp", ".nextflow"):
        (Path("/data") / d).mkdir(exist_ok=True)
        run(["chown", "ubuntu:ubuntu", str(Path("/data") / d)])
    # /etc/profile.d/cluster-tmp.sh is written by head-setup.sh at boot, not
    # here: profile.d is only read by login shells, and this command necessarily
    # runs after you have already logged in.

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
