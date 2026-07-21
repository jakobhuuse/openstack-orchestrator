"""cluster status: CLI for showing instances and sinfo."""

import typer

from openstack_orchestrator.utils.cloud import bootstrap
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.console import cluster_error, note
from openstack_orchestrator.utils.slurm import show_sinfo

from .report import node_rows


def status_command() -> None:
    """Show this cluster's instances and sinfo."""
    with cluster_error("cluster status"):
        conn, facts, env = bootstrap()
        cluster_name = env_cluster_name(env)
        rows = node_rows(conn, facts, cluster_name)

    typer.echo(f"head:    {facts['name']}  {facts['ip']}")
    typer.echo(f"network: {facts['network']}  subnets: {', '.join(facts['cidrs'])}")
    typer.echo(f"groups:  {', '.join(facts['security_groups'])}")
    typer.echo()
    if not rows:
        note(f"no compute nodes tagged cluster={cluster_name}")
    else:
        typer.echo(f"{'NAME':<24} {'STATUS':<10} {'IP':<16} FLAVOR")
        for name, state, ip, flavor in rows:
            typer.echo(f"{name:<24} {state:<10} {ip:<16} {flavor}")
    typer.echo()
    show_sinfo()
