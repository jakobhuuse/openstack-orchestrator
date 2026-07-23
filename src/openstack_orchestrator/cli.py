"""cluster command-line interface. Composes each package's Typer app and commands."""

import openstack
import typer
from keystoneauth1 import exceptions as keystone_exceptions
from typer.core import TyperGroup

from openstack_orchestrator.credential.cli import rotate_credential_command
from openstack_orchestrator.down.cli import down_command
from openstack_orchestrator.facts.cli import facts_command
from openstack_orchestrator.flavors.cli import flavors_command
from openstack_orchestrator.rebuild.cli import rebuild_command
from openstack_orchestrator.self_update.cli import self_update_command
from openstack_orchestrator.status.cli import status_command
from openstack_orchestrator.up.cli import up_command
from openstack_orchestrator.utils.console import error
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
        except keystone_exceptions.RetriableConnectionFailure as exception:
            # Caught ahead of ClientException below: a dropped connection is
            # also one (this class subclasses it), but it is not a rejected
            # credential, and `api_retry` already retries this exact failure
            # several times over minutes before it ever reaches here.
            error(
                f"could not reach the OpenStack API: {exception}",
                "This looks like a network or server-side hiccup, not a credential "
                "problem: the connection dropped mid-request rather than being "
                "rejected.",
                "Just re-run; `cluster up`/`rebuild`/`down` keep what they already "
                "did and continue from there.",
            )
            raise typer.Exit(1) from exception
        except keystone_exceptions.ClientException as exception:
            error(
                f"authentication failed: {exception}",
                "The application credential in /etc/cluster/cluster.env is wrong, "
                "expired or revoked.",
                "Create a new one in Horizon under Identity -> Application Credentials "
                "(role 'member'), then update cluster.env and re-run.",
            )
            raise typer.Exit(1) from exception
        except openstack.exceptions.SDKException as exception:
            error(
                f"OpenStack API error: {exception}",
                "If this looks like a server-side hiccup (500, DBConnectionError), just re-run.",
                "`cluster up` keeps what it already created and continues.",
            )
            raise typer.Exit(1) from exception
        except KeyboardInterrupt as exception:
            error("interrupted. Re-run `cluster up` to resume.")
            raise typer.Exit(1) from exception


app = typer.Typer(
    name="cluster",
    cls=ClusterGroup,
    help=HELP,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    # A rich traceback would hide the explanations ClusterGroup attaches to an
    # API failure, which is the whole point of catching it.
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)

app.add_typer(volume_app, name="volume")
app.command("up")(up_command)
app.command("rebuild")(rebuild_command)
app.command("down")(down_command)
app.command("status")(status_command)
app.command("flavors")(flavors_command)
app.command("facts")(facts_command)
app.command("self-update")(self_update_command)
app.command("rotate-credential")(rotate_credential_command)
