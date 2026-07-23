"""Gathering what `cluster status` displays."""

from openstack_orchestrator.utils.cloud import api_retry, attr, existing_nodes, server_ip


def node_rows(conn, facts, cluster_name):
    """(name, status, ip, flavor) for every compute node."""
    rows = []
    for n in existing_nodes(conn, cluster_name):
        full = api_retry(conn.compute.get_server, n.id)
        ip = server_ip(full, facts["network"]) or "-"
        flavor = attr(full.flavor, "original_name") or attr(full.flavor, "name") or "?"
        rows.append((n.name, n.status, ip, flavor))
    return rows
