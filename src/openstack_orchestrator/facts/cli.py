"""cluster facts: CLI for printing discovered facts as shell variables."""

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.console import fail


def facts_command() -> None:
    """Print discovered cluster facts as shell variables.

    Emitted for head-setup.sh to source, so the shell side never has to
    re-derive any of this.
    """
    try:
        facts = discover(connect())
    except ClusterError as exception:
        fail("cluster facts", exception)
        raise typer.Exit(1) from exception

    typer.echo(f"CLUSTER_SELF_ID={facts['id']}")
    typer.echo(f"CLUSTER_HEAD_NAME={facts['name']}")
    typer.echo(f"CLUSTER_HEAD_IP={facts['ip']}")
    typer.echo(f"CLUSTER_NETWORK='{facts['network']}'")
    typer.echo(f"CLUSTER_CIDRS='{' '.join(facts['cidrs'])}'")
