"""cluster status: CLI for showing instances and sinfo."""

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.slurm import show_sinfo

from . import node_rows


def status_command() -> None:
    """Show this cluster's instances and sinfo."""
    try:
        # Reads CLUSTER_NAME from the root-only cluster.env, so it needs sudo too.
        require_root()
        cluster_name = env_cluster_name(load_env())
        conn = connect()
        facts = discover(conn)
        rows = node_rows(conn, facts, cluster_name)
    except ClusterError as exception:
        typer.secho(f"cluster status failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    typer.echo(f"head:    {facts['name']}  {facts['ip']}")
    typer.echo(f"network: {facts['network']}  subnets: {', '.join(facts['cidrs'])}")
    typer.echo(f"groups:  {', '.join(facts['security_groups'])}")
    typer.echo()
    if not rows:
        typer.secho(f"no compute nodes tagged cluster={cluster_name}", fg=typer.colors.YELLOW)
    else:
        typer.echo(f"{'NAME':<24} {'STATUS':<10} {'IP':<16} FLAVOR")
        for name, state, ip, flavor in rows:
            typer.echo(f"{name:<24} {state:<10} {ip:<16} {flavor}")
    typer.echo()
    show_sinfo()
