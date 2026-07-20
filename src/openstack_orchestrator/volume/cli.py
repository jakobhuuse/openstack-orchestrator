"""cluster volume: CLI for the shared /data volume."""

from typing import Annotated

import typer

from openstack_orchestrator.utils import ClusterError
from openstack_orchestrator.utils.cloud import connect, discover
from openstack_orchestrator.utils.config import cluster_name as env_cluster_name
from openstack_orchestrator.utils.config import load_env, require_root
from openstack_orchestrator.utils.console import error, fail, note, ok
from openstack_orchestrator.utils.slurm import running_jobs

from . import attach_volume, create_volume, detach_volume, volume_rows

app = typer.Typer(
    help="List, create, attach and detach the shared /data volume.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)

# nfsd's stock 8 threads is the usual reason /data feels slow once the whole
# cluster is on it: every node's reads and writes queue behind those 8. The
# right number tracks how many requests the clients have in flight, NOT the
# head's core count, so it is sized for the number of nodes you expect.
DEFAULT_NFSD_THREADS = 128


def _fail(action, exception):
    fail(f"volume {action}", exception)
    raise typer.Exit(1) from exception


@app.command("list")
def volume_list() -> None:
    """List volumes in this project, and which are attachable."""
    try:
        rows = volume_rows(connect())
    except ClusterError as exception:
        _fail("list", exception)

    if not rows:
        note("no volumes in this project")
        return
    typer.echo(f"{'NAME':<26}{'GB':>6}  {'STATUS':<12}ATTACHED TO")
    for name, size, state, where in rows:
        flag = "  <- attachable" if state == "available" else ""
        typer.echo(f"{name:<26}{size:>6}  {state:<12}{where}{flag}")
    typer.echo()
    typer.echo("Attach one as the shared /data with: sudo cluster volume attach NAME")


@app.command("create")
def volume_create(
    size: Annotated[int, typer.Option("--size", metavar="GB", min=1)],
    name: Annotated[str | None, typer.Option("--name", help="default: <CLUSTER_NAME>-data")] = None,
) -> None:
    """Create a new volume."""
    try:
        require_root()
        conn = connect()
        name = name or f"{env_cluster_name(load_env())}-data"
        create_volume(conn, name, size)
    except ClusterError as exception:
        _fail("create", exception)

    ok(f"created {name}. Attach it with: sudo cluster volume attach {name}")


@app.command("attach")
def volume_attach(
    name: Annotated[str, typer.Argument(help="volume to attach")],
    force_format: Annotated[
        bool,
        typer.Option("--force-format", help="erase an existing non-xfs filesystem. Destroys data."),
    ] = False,
    nfsd_threads: Annotated[
        int,
        typer.Option(
            "--nfsd-threads",
            min=1,
            help="size of the nfsd thread pool serving /data. Raise it if "
            "/proc/fs/nfsd/pool_stats shows sockets-enqueued climbing under load.",
        ),
    ] = DEFAULT_NFSD_THREADS,
) -> None:
    """Attach a volume and set it up as /data, then export it over NFS.

    Formats only if the volume is blank.
    """
    try:
        require_root()
        conn = connect()
        facts = discover(conn)
        attach_volume(conn, facts, env_cluster_name(load_env()), name, force_format, nfsd_threads)
    except ClusterError as exception:
        _fail("attach", exception)

    ok("done. /data is mounted and exported.")


@app.command("detach")
def volume_detach(
    name: Annotated[str, typer.Argument(help="volume to detach")],
    yes: Annotated[bool, typer.Option("--yes", help="skip the confirmation prompt")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="detach even while SLURM jobs are running")
    ] = False,
) -> None:
    """Unexport, unmount and detach the /data volume, so another can take its place."""
    try:
        require_root()
        cluster_name = env_cluster_name(load_env())
        conn = connect()
        facts = discover(conn)
        live = running_jobs()
    except ClusterError as exception:
        _fail("detach", exception)

    if live and not force:
        error(
            f"{live} SLURM job(s) are still running, and every one of them can be using /data.",
            "Pulling the volume out will fail them. Wait for them to finish, or `scancel` them.",
            "Pass --force to detach anyway.",
        )
        raise typer.Exit(1)

    if not yes:
        note(f"About to unexport, unmount and detach {name}.")
        typer.echo("Every compute node loses /data until you attach another volume.")
        if typer.prompt(f"Type the volume name ({name}) to confirm", default="").strip() != name:
            error("confirmation did not match, nothing done")
            raise typer.Exit(1)

    try:
        detach_volume(conn, facts, cluster_name, name)
    except ClusterError as exception:
        _fail("detach", exception)

    ok(f"{name} detached. Attach another with: sudo cluster volume attach NAME")
