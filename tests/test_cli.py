"""The CLI surface is the contract with the head node's runbook."""

import openstack
import typer
from keystoneauth1 import exceptions as keystone_exceptions
from typer.testing import CliRunner

from openstack_orchestrator.cli import ClusterGroup, app

runner = CliRunner()


def _probe_app():
    """A throwaway app on ClusterGroup, to exercise its exception handling."""
    probe = typer.Typer(cls=ClusterGroup, pretty_exceptions_enable=False)

    @probe.command("boom")
    def boom():
        raise openstack.exceptions.SDKException("simulated control-plane failure")

    @probe.command("expired")
    def expired():
        raise keystone_exceptions.http.NotFound("Could not find Application Credential")

    @probe.command("dropped")
    def dropped():
        raise keystone_exceptions.ConnectFailure(
            "Unable to establish connection to https://kapabel.sintef.no:8774/v2.1/servers/x: "
            "('Connection aborted.', RemoteDisconnected('Remote end closed connection'))"
        )

    @probe.command("bug")
    def bug():
        raise ValueError("not an API problem")

    return probe


def test_api_errors_become_one_sentence():
    """This handling moved off a main() wrapper so the entry point could be the
    Typer app itself, so it needs pinning where it now lives."""
    result = runner.invoke(_probe_app(), ["boom"])
    assert result.exit_code == 1
    assert "OpenStack API error" in result.output
    assert "keeps what it already created" in result.output


def test_expired_credentials_are_explained():
    """keystoneauth exceptions are not SDKExceptions, so they need catching separately.

    This is the failure people actually hit, and untreated it is a page of traceback.
    """
    result = runner.invoke(_probe_app(), ["expired"])
    assert result.exit_code == 1
    assert "authentication failed" in result.output
    assert "Application Credentials" in result.output
    assert "Traceback" not in result.output


def test_dropped_connection_is_not_blamed_on_the_credential():
    """A connection aborting mid-request (ConnectFailure) is also a
    ClientException, but it is not a rejected credential: it never got far
    enough to be rejected. Conflating the two sent an operator recreating a
    perfectly good application credential over what was actually a network blip.
    """
    result = runner.invoke(_probe_app(), ["dropped"])
    assert result.exit_code == 1
    assert "could not reach the OpenStack API" in result.output
    assert "authentication failed" not in result.output
    assert "Application Credentials" not in result.output
    assert "Traceback" not in result.output


def test_real_bugs_are_not_swallowed():
    """Catching too broadly would turn a traceback worth seeing into advice to re-run."""
    result = runner.invoke(_probe_app(), ["bug"])
    assert isinstance(result.exception, ValueError)


def test_every_command_is_mounted():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("up", "rebuild", "down", "status", "flavors", "facts", "volume"):
        assert name in result.output


def test_volume_subcommands_are_mounted():
    result = runner.invoke(app, ["volume", "--help"])
    assert result.exit_code == 0
    for name in ("list", "create", "attach", "detach"):
        assert name in result.output


def test_no_args_shows_help():
    """A bare `cluster` on the head should teach rather than just scold.

    Click exits 2 for this (no_args_is_help raises a UsageError subclass), so
    the contract worth pinning is that the usage text is what gets printed.
    """
    result = runner.invoke(app, [])
    assert "Usage: cluster" in result.output
    assert "Commands:" in result.output


def test_commands_that_need_root_say_so_when_not_root():
    """These read the root-only cluster.env or write system state."""
    for argv in (["status"], ["volume", "create", "--size", "1"]):
        result = runner.invoke(app, argv)
        assert result.exit_code == 1, argv
        assert "must run as root" in result.output, argv


def test_rebuild_requires_at_least_one_node():
    result = runner.invoke(app, ["rebuild"])
    assert result.exit_code != 0
