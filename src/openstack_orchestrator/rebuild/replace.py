"""Replacing specific compute nodes in place."""

import time

from openstack_orchestrator.utils.cloud import (
    api_retry,
    attr,
    create_compute_node,
    existing_nodes,
    node_entries,
    wait_active,
    wait_gone,
)
from openstack_orchestrator.utils.console import info, warn
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.remote import push_hosts, wait_for_ssh
from openstack_orchestrator.utils.slurm import (
    jobs_on_nodes,
    restart_slurmctld,
    scontrol_update,
    write_hosts_block,
)
from openstack_orchestrator.utils.storage import data_device, write_exports

SSH_WAIT_SECONDS = 900


def resolve_targets(conn, cluster_name, specs):
    """Turn `3` or `slurm-compute-3` into the servers they name."""
    by_name = {s.name: s for s in existing_nodes(conn, cluster_name)}
    targets = {}
    for spec in specs:
        name = f"{cluster_name}-compute-{spec}" if spec.isdigit() else spec
        if name not in by_name:
            known = ", ".join(sorted(by_name)) or "none"
            raise ClusterError(
                f"no compute node named {name!r} in cluster {cluster_name}.",
                f"Known nodes: {known}",
                "An index that does not exist is a job for `cluster up`, which fills gaps back in.",
            )
        targets[name] = by_name[name]
    return targets


def target_flavors(conn, targets):
    """Each node's current flavor.

    Rebuilding onto a different one would leave slurm.conf, which carries a
    single CPUs/RealMemory for every node, describing hardware that no longer
    exists. So the flavor is read back rather than offered as an option.
    """
    flavor_ids = {}
    for name, srv in targets.items():
        full = api_retry(conn.compute.get_server, srv.id)
        fl_name = attr(full.flavor, "original_name") or attr(full.flavor, "name")
        fl = conn.compute.find_flavor(fl_name, ignore_missing=True) if fl_name else None
        if fl is None:
            raise ClusterError(
                f"could not determine the current flavor of {name} "
                f"(reported {fl_name!r}). Rebuilding it would have to guess."
            )
        flavor_ids[name] = fl.id
    return flavor_ids


def blocking_jobs(targets):
    """Jobs that a rebuild of these nodes would kill."""
    return jobs_on_nodes(list(targets))


def replace_nodes(conn, facts, cluster_name, targets, flavor_ids):
    """Delete each target and put an identical node back at the same index."""
    # Mark them DOWN before they disappear, so the controller stops scheduling
    # onto nodes that are about to stop existing.
    scontrol_update(list(targets), "DOWN", "cluster rebuild")

    # Drop them from the export before deleting, not after the replacements are
    # up. A deleted node's address returns to the pool immediately, while the
    # rebuild still has to wait out wait_gone and wait_active. Leaving it
    # exported across that window offers read-write /data to whatever the
    # address is reissued to, which may be another project's instance.
    if data_device():
        survivors = [
            ip for name, ip in node_entries(conn, facts, cluster_name) if name not in targets
        ]
        info(f"dropping the {len(targets)} node(s) being rebuilt from the /data export")
        write_exports(survivors)

    for name, srv in targets.items():
        info(f"deleting {name}")
        api_retry(conn.compute.delete_server, srv.id)
    for srv in targets.values():
        wait_gone(conn, srv)

    created = []
    for name in targets:
        info(f"creating {name}")
        created.append(create_compute_node(conn, facts, cluster_name, name, flavor_ids[name]))
    info(f"waiting for {len(created)} instances to become ACTIVE")
    for srv in created:
        wait_active(conn, srv)

    # Every rebuilt node has a new address, so both /etc/hosts and the export
    # are stale for the whole cluster, not just for the nodes that changed.
    entries = node_entries(conn, facts, cluster_name)

    info("writing /etc/hosts")
    write_hosts_block([(facts["name"], facts["ip"]), *entries])

    if data_device():
        # write_exports re-runs exportfs itself, so the old addresses stop being
        # trusted here rather than whenever nfsd next feels like it.
        info("re-exporting /data to the current node addresses")
        write_exports([ip for _, ip in entries])
    else:
        warn("no volume is mounted at /data, so the rebuilt nodes have nothing to mount")

    info("waiting for SSH on the rebuilt nodes (cloud-init installs packages first)")
    deadline = time.time() + SSH_WAIT_SECONDS
    rebuilt = set(targets)
    ready = [(n, ip) for n, ip in entries if n in rebuilt and wait_for_ssh(ip, deadline)]
    ready_names = {n for n, _ in ready}
    if len(ready) < len(targets):
        warn(f"not reachable over SSH yet: {', '.join(sorted(rebuilt - ready_names))}")

    info("restarting slurmctld")
    restart_slurmctld()
    time.sleep(3)

    # Every node needs the new /etc/hosts, but only the rebuilt ones need slurmd
    # bounced. Leaving the untouched nodes alone keeps their jobs undisturbed.
    info("pushing /etc/hosts to all compute nodes")
    for name, ip in entries:
        if name in rebuilt and name not in ready_names:
            continue
        push_hosts(ip, restart_slurmd=name in rebuilt)

    scontrol_update(sorted(ready_names), "RESUME")
