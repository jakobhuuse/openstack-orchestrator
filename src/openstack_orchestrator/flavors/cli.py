"""cluster flavors: CLI for listing flavors and their usable memory."""

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect

from . import flavor_rows


def flavors_command() -> None:
    """List flavors and the memory each would actually leave for jobs."""
    try:
        rows = flavor_rows(connect())
    except ClusterError as exception:
        typer.secho(f"cluster flavors failed: {exception}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exception

    typer.echo(f"{'NAME':<18}{'VCPUS':>6}{'RAM MB':>9}{'DISK':>6}{'EST JOB MEM':>13}")
    for name, vcpus, ram, disk, schedulable in rows:
        typer.echo(f"{name:<18}{vcpus:>6}{ram:>9}{disk:>6}{schedulable:>13}")

    typer.echo()
    typer.echo("EST JOB MEM is what a node leaves for jobs, after the kernel's cut and")
    typer.echo("MemSpecLimit. Estimated conservatively; `cluster up` measures a booted node.")
    typer.echo("A node must fit the largest single task, or that task pends forever however")
    typer.echo("many nodes you add.")
