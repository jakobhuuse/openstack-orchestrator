"""cluster facts: CLI for printing discovered facts as shell variables."""

import typer

from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.console import cluster_error


def facts_command() -> None:
    """Print discovered cluster facts as shell variables.

    Emitted for head-setup.sh to source, so the shell side never has to
    re-derive any of this.
    """
    with cluster_error("cluster facts"):
        facts = discover(connect())

    typer.echo(f"CLUSTER_SELF_ID={facts['id']}")
    typer.echo(f"CLUSTER_HEAD_NAME={facts['name']}")
    typer.echo(f"CLUSTER_HEAD_IP={facts['ip']}")
    typer.echo(f"CLUSTER_NETWORK='{facts['network']}'")
    typer.echo(f"CLUSTER_CIDRS='{' '.join(facts['cidrs'])}'")
