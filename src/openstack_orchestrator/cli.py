"""cluster command-line interface. Composes each package's Typer app and commands."""

import openstack
import typer
from keystoneauth1 import exceptions as keystone_exceptions
from typer.core import TyperGroup

from openstack_orchestrator.down.cli import down_command
from openstack_orchestrator.facts.cli import facts_command
from openstack_orchestrator.flavors.cli import flavors_command
from openstack_orchestrator.rebuild.cli import rebuild_command
from openstack_orchestrator.self_update.cli import self_update_command
from openstack_orchestrator.status.cli import status_command
from openstack_orchestrator.up.cli import up_command
from openstack_orchestrator.volume.cli import app as volume_app

HELP = """Build and manage a SLURM cluster on OpenStack from the head node.

The head node is the only thing created by hand. Everything else is created here
through the OpenStack API. The head discovers its own image, network, subnet and
security groups and reuses them for every compute node, so nothing about the
cluster's shape has to be configured twice."""


class ClusterGroup(TyperGroup):
    """Renders the failures no single command can anticipate.

    A ClusterError is raised deliberately and each command renders its own with
    the context of what it was doing. What is left is an API call failing
    anywhere at all, which is worth a plain sentence rather than a traceback.
    Living on the group also lets the console script point straight at the app.
    """

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except keystone_exceptions.ClientException as exception:
            # Not an SDKException, so this escapes the handler below and would
            # otherwise be a page of traceback. It is also the failure most
            # people actually hit: the application credential expires, gets
            # revoked, or Keystone is unreachable.
            typer.secho(
                f"authentication failed: {exception}\n"
                f"The application credential in /etc/cluster/cluster.env is wrong, "
                f"expired or revoked.\n"
                f"Create a new one in Horizon under Identity -> Application "
                f"Credentials (role 'member'),\n"
                f"then update cluster.env and re-run.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(1) from exception
        except openstack.exceptions.SDKException as exception:
            # The useful thing to say is that `up` is additive, so whatever it
            # already created is kept and re-running resumes rather than
            # duplicating.
            typer.secho(
                f"OpenStack API error: {exception}\n"
                f"If this looks like a server-side hiccup (500, DBConnectionError), "
                f"just re-run.\n"
                f"`cluster up` keeps what it already created and continues.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(1) from exception
        except KeyboardInterrupt as exception:
            typer.secho(
                "interrupted. Re-run `cluster up` to resume.", fg=typer.colors.RED, err=True
            )
            raise typer.Exit(1) from exception


app = typer.Typer(
    name="cluster",
    cls=ClusterGroup,
    help=HELP,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    # A rich traceback would hide the explanations ClusterGroup attaches to an
    # API failure, which are the whole point of catching it.
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)

# Groups are mounted with add_typer; single commands are registered directly.
app.add_typer(volume_app, name="volume")
app.command("up")(up_command)
app.command("rebuild")(rebuild_command)
app.command("down")(down_command)
app.command("status")(status_command)
app.command("flavors")(flavors_command)
app.command("facts")(facts_command)
app.command("self-update")(self_update_command)
