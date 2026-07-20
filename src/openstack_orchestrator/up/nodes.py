"""Creating compute nodes and wiring them into SLURM."""

import time

from openstack_orchestrator.utils.cloud import (
    api_retry,
    attr,
    create_compute_node,
    existing_nodes,
    node_entries,
    node_index,
    wait_active,
    wait_gone,
)
from openstack_orchestrator.utils.console import info, warn
from openstack_orchestrator.utils.errors import ClusterError
from openstack_orchestrator.utils.remote import push_hosts, ssh, wait_for_ssh
from openstack_orchestrator.utils.slurm import restart_slurmctld, write_hosts_block
from openstack_orchestrator.utils.storage import data_device, write_exports

from .slurmconf import node_spec_for, write_slurm_conf

SSH_WAIT_SECONDS = 900


def find_flavor(conn, flavor_name):
    flavor = conn.compute.find_flavor(flavor_name, ignore_missing=True)
    if flavor is None:
        names = ", ".join(sorted(f.name for f in conn.compute.flavors()))
        raise ClusterError(
            f"unknown flavor {flavor_name!r}. Available: {names}",
            "Run `cluster flavors` to see them with their usable memory.",
        )
    return flavor


def drop_broken(conn, have):
    """Delete instances stuck in ERROR so their index can be reused.

    An instance in ERROR never booted. It holds nothing, has no fixed IP, and
    will never get one. Left alone it blocks the build forever.
    """
    broken = [s for s in have if s.status == "ERROR"]
    for s in broken:
        full = api_retry(conn.compute.get_server, s.id)
        reason = attr(full.fault, "message") or "no reason reported"
        info(f"{s.name} is in ERROR ({reason}); deleting it to rebuild")
        api_retry(conn.compute.delete_server, s.id)
    for s in broken:
        wait_gone(conn, s)
    return [s for s in have if s.status != "ERROR"]


def missing_indices(have, want):
    """Which indices to create, filling gaps rather than counting.

    If compute-2 was deleted by hand, counting would try to create compute-3 and
    collide with the live one.
    """
    taken = {node_index(s.name) for s in have}
    return [i for i in range(1, want + 1) if i not in taken]


def scale_up(
    conn,
    facts,
    cluster_name,
    want,
    flavor,
    *,
    reserve_mb,
    reserve_frac,
    reserve_min_mb,
):
    """Create compute nodes up to `want`, then write the SLURM config."""
    info(
        f"cluster {cluster_name}: {want} x {flavor.name} "
        f"({flavor.vcpus} vCPU, {flavor.ram} MB) on {facts['network']}"
    )

    have = drop_broken(conn, existing_nodes(conn, cluster_name))
    todo = missing_indices(have, want)
    if not todo:
        info(f"{len(have)} compute nodes already exist, creating none")

    created = []
    for i in todo:
        name = f"{cluster_name}-compute-{i}"
        info(f"creating {name}")
        created.append(create_compute_node(conn, facts, cluster_name, name, flavor.id))
    if created:
        info(f"waiting for {len(created)} instances to become ACTIVE")
        for srv in created:
            wait_active(conn, srv)

    entries = node_entries(conn, facts, cluster_name)

    info("writing /etc/hosts")
    write_hosts_block([(facts["name"], facts["ip"]), *entries])

    # Export to the new nodes before waiting on SSH.
    if data_device():
        write_exports([ip for _, ip in entries])
    else:
        warn(
            "no volume is mounted at /data, so the new nodes have nothing to "
            "mount. Attach one with `sudo cluster volume attach NAME`, which "
            "also exports it to them."
        )

    # cloud-init on a fresh node takes a few minutes (apt + apptainer PPA).
    info("waiting for SSH on compute nodes (cloud-init installs packages first)")
    deadline = time.time() + SSH_WAIT_SECONDS
    ready = [(n, ip) for n, ip in entries if wait_for_ssh(ip, deadline)]
    if not ready:
        raise ClusterError(
            "no compute node became reachable over SSH; check cloud-init on one of them"
        )
    if len(ready) < len(entries):
        missing = [n for n, _ in entries if n not in {r[0] for r in ready}]
        warn(f"not reachable yet: {', '.join(missing)}")

    real_memory, mem_spec_limit = plan_memory(
        ready,
        flavor,
        reserve_mb=reserve_mb,
        reserve_frac=reserve_frac,
        reserve_min_mb=reserve_min_mb,
    )

    node_spec = node_spec_for(cluster_name, (node_index(n) for n, _ in entries))
    info(f"writing slurm.conf ({node_spec})")
    write_slurm_conf(facts, cluster_name, node_spec, flavor.vcpus, real_memory, mem_spec_limit)

    info("restarting slurmctld")
    restart_slurmctld()
    time.sleep(3)

    info("pushing /etc/hosts and restarting slurmd on compute nodes")
    for _, ip in ready:
        push_hosts(ip, restart_slurmd=True)


def measure_memory(ip):
    """Ask a real node how much memory it actually has."""
    r = ssh(ip, "awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo")
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        return None
    return int(r.stdout.strip())


def reserve_for(node_mb, *, reserve_mb, reserve_frac, reserve_min_mb):
    """MemSpecLimit for a node of `node_mb`.

    Slurm subtracts this from RealMemory when scheduling, reserving memory the
    kernel, sshd, slurmd and the NFS client can always have. It is not optional
    slack.
    """
    if reserve_mb:
        return int(reserve_mb)
    return max(reserve_min_mb, int(node_mb * reserve_frac))


def plan_memory(ready, flavor, *, reserve_mb, reserve_frac, reserve_min_mb):
    """Measure a real node. What it reports becomes RealMemory as-is."""
    measured = measure_memory(ready[0][1])
    if not measured:
        # We already SSH'd to this node to get here, so a failure now is
        # something unexpected. Guessing would risk configuring RealMemory above
        # what the node reports, which drains every node with "Low RealMemory".
        raise ClusterError(
            f"could not read memory from {ready[0][0]}. The nodes exist and are "
            f"fine; fix SSH to them and re-run `cluster up`, which will skip "
            f"creation and pick up here."
        )
    info(f"measured {measured} MB on {ready[0][0]} (flavor claims {flavor.ram})")

    mem_spec_limit = reserve_for(
        measured,
        reserve_mb=reserve_mb,
        reserve_frac=reserve_frac,
        reserve_min_mb=reserve_min_mb,
    )
    schedulable = measured - mem_spec_limit
    if schedulable <= 0:
        raise ClusterError(
            f"MemSpecLimit {mem_spec_limit} leaves nothing schedulable out of "
            f"RealMemory {measured}. Lower it with --mem-spec-limit."
        )
    info(
        f"RealMemory={measured}, MemSpecLimit={mem_spec_limit} reserved for the "
        f"system, {schedulable} MB per node for jobs"
    )
    return measured, mem_spec_limit
