"""cluster flavors: CLI for listing the flavors available to this credential."""

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect
from openstack_orchestrator.utils.console import fail

from . import flavor_rows

NOTE = """
RAM MB is the flavor's nominal memory, as OpenStack reports it. A booted node
reports somewhat less than this, and `cluster up` reserves a further slice for
the kernel, slurmd and the NFS client, so what a job can request is lower again.

`cluster up` measures a node and prints the RealMemory and MemSpecLimit it set.
Those are the real numbers; nothing here is estimated.

A node must fit the largest single job you will submit, or that job pends forever
however many nodes you add."""


def flavors_command() -> None:
    """List the flavors available for compute nodes."""
    try:
        rows = flavor_rows(connect())
    except ClusterError as exception:
        fail("cluster flavors", exception)
        raise typer.Exit(1) from exception

    typer.echo(f"{'NAME':<18}{'VCPUS':>6}{'RAM MB':>9}{'DISK':>6}")
    for name, vcpus, ram, disk in rows:
        typer.echo(f"{name:<18}{vcpus:>6}{ram:>9}{disk:>6}")
    typer.echo(NOTE)
