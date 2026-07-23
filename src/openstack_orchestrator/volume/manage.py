"""Creating, attaching and detaching the shared /data volume."""

import time
from pathlib import Path

from openstack_orchestrator.utils.cloud import api_retry
from openstack_orchestrator.utils.console import info, run
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.storage import data_device

from .data import block_devices, compute_node_ips, refresh_data_mounts, setup_data

DEVICE_APPEAR_SECONDS = 180
DETACH_SECONDS = 300


def volume_rows(conn):
    """(name, size, status, attached-to) per volume, by name."""
    vols = api_retry(lambda: list(conn.block_storage.volumes()))
    if not vols:
        return []
    servers = {s.id: s.name for s in api_retry(lambda: list(conn.compute.servers()))}
    rows = []
    for v in sorted(vols, key=lambda v: v.name or ""):
        where = (
            ", ".join(
                f"{servers.get(a.get('server_id'), (a.get('server_id') or '?')[:8])}"
                f":{a.get('device', '?')}"
                for a in (v.attachments or [])
            )
            or "-"
        )
        rows.append((v.name or "(unnamed)", v.size, v.status, where))
    return rows


def create_volume(conn, name, size):
    if api_retry(conn.block_storage.find_volume, name, ignore_missing=True):
        raise ClusterError(
            f"a volume named {name!r} already exists. Pick another --name, or attach that one."
        )
    info(f"creating {size} GB volume {name}")
    vol = api_retry(conn.block_storage.create_volume, size=size, name=name)
    api_retry(
        conn.block_storage.wait_for_status, vol, status="available", failures=["error"], wait=600
    )


def find_volume(conn, name):
    vol = api_retry(conn.block_storage.find_volume, name, ignore_missing=True)
    if vol is None:
        raise ClusterError(f"no volume named {name!r}. `cluster volume list` shows what exists.")
    return vol


def attached_here(vol, facts):
    return [a for a in (vol.attachments or []) if a.get("server_id") == facts["id"]]


def attach_volume(conn, facts, cluster_name, name, force_format, nfsd_threads):
    """Attach `name` and make it /data, or re-run the setup if already attached."""
    vol = find_volume(conn, name)

    # Redo the /data setup without touching the attachment. This is what makes
    # the command a repair tool as well as a setup one, e.g. to fix an NFS export
    # after the network changed. Without it, re-running would refuse because the
    # volume is 'in-use', leaving no way to re-export at all.
    mine = attached_here(vol, facts)
    if mine:
        dev = mine[0].get("device")
        if not dev:
            raise ClusterError(f"{name!r} is attached here but reports no device. Check `lsblk`.")
        info(f"{name} is already attached at {dev}, re-running /data setup")
    else:
        if vol.status != "available":
            raise ClusterError(
                f"volume {name!r} is {vol.status} and attached elsewhere. "
                f"Detach it from its current server first."
            )
        # Refuse before attaching rather than after, so a rejected request does
        # not leave a volume dangling off the head with no filesystem set up.
        current = data_device()
        if current:
            raise ClusterError(
                f"/data is already mounted from {current}, so {name!r} cannot become /data.",
                "There is only one shared /data. To grow it, extend the volume you have:",
                "  openstack volume set --size <bigger> <name>",
                "  sudo xfs_growfs /data",
                "To replace it, unmount and detach the current volume first.",
            )
        dev = _attach_and_await_device(conn, facts, vol, name)

    setup_data(dev, force_format, compute_node_ips(conn, facts, cluster_name), nfsd_threads)
    refresh_data_mounts(conn, facts, cluster_name)


def _attach_and_await_device(conn, facts, vol, name):
    """Attach, then watch for the block device that appears as a result.

    Watching beats assuming /dev/vdb. The guest names devices in attach order,
    so a second volume lands on vdc and a hardcoded path misses it.
    """
    before = block_devices()
    info(f"attaching {name} ({vol.size} GB) to {facts['name']}")
    api_retry(conn.compute.create_volume_attachment, facts["id"], volume_id=vol.id)

    deadline = time.time() + DEVICE_APPEAR_SECONDS
    while time.time() < deadline:
        new = block_devices() - before
        if new:
            dev = sorted(new)[0]
            info(f"appeared as {dev}")
            return dev
        time.sleep(3)
    raise ClusterError(
        "volume attached via the API but no new block device appeared. Check `lsblk`."
    )


def detach_volume(conn, facts, cluster_name, name):
    """Unexport, unmount, drop the fstab entry, then detach."""
    vol = find_volume(conn, name)
    if not attached_here(vol, facts):
        raise ClusterError(f"{name!r} is not attached to this head, so there is nothing to detach.")

    current = data_device()

    # Unexport first. nfsd holds a reference to the filesystem, so umount would
    # fail with "target is busy" while the export is still live.
    exports = Path("/etc/exports")
    if exports.exists() and exports.read_text().strip():
        info("unexporting /data")
        exports.write_text("")
        run(["exportfs", "-ra"])

    if current:
        info(f"unmounting /data ({current})")
        r = run(["umount", "/data"])
        if r.returncode != 0:
            holders = run(["lsof", "+D", "/data"]).stdout.strip()
            raise ClusterError(
                f"umount /data failed: {r.stderr.strip()}",
                "Something is still using it. A lazy unmount would hide that rather than fix it:",
                holders[:600] or "(lsof reported nothing)",
            )

    # Drop the fstab entry, or the next boot blocks trying to mount a volume
    # that is no longer attached.
    fstab = Path("/etc/fstab")
    kept = [ln for ln in fstab.read_text().splitlines() if " /data " not in ln]
    fstab.write_text("\n".join([*kept, ""]))

    info(f"detaching {name}")
    api_retry(conn.compute.delete_volume_attachment, vol.id, facts["id"])
    end = time.time() + DETACH_SECONDS
    while time.time() < end:
        if api_retry(conn.block_storage.get_volume, vol.id).status == "available":
            break
        time.sleep(5)
    else:
        raise ClusterError(
            f"{name} did not reach 'available' within {DETACH_SECONDS}s. Check Horizon."
        )

    refresh_data_mounts(conn, facts, cluster_name)
