"""The tunable defaults live on the commands, where `--help` shows them."""

from typer.testing import CliRunner

from openstack_orchestrator.cli import app
from openstack_orchestrator.up import cli as up_cli
from openstack_orchestrator.volume import cli as volume_cli

runner = CliRunner()


def test_defaults_are_the_documented_values():
    assert up_cli.DEFAULT_MEM_RESERVE_FRAC == 0.10
    assert up_cli.DEFAULT_MEM_RESERVE_MIN_MB == 2048
    assert volume_cli.DEFAULT_NFSD_THREADS == 128


def test_nfsd_thread_default_beats_the_kernel_stock():
    """Sizing the pool is the whole reason the option exists."""
    assert volume_cli.DEFAULT_NFSD_THREADS > 8


def test_help_shows_every_tunable_and_its_default():
    """A default nobody can see is still buried."""
    up_help = runner.invoke(app, ["up", "--help"]).output
    for flag in ("--mem-spec-limit", "--mem-reserve-frac", "--mem-reserve-min"):
        assert flag in up_help, flag
    assert "0.1" in up_help and "2048" in up_help
    assert "--mem-margin" not in up_help, "nothing is held back from the measurement"

    attach_help = runner.invoke(app, ["volume", "attach", "--help"]).output
    assert "--nfsd-threads" in attach_help
    assert "128" in attach_help


def test_reserve_fraction_is_bounded():
    """A fraction above 1 would reserve more than the node has."""
    result = runner.invoke(
        app, ["up", "--nodes", "1", "--flavor", "x", "--mem-reserve-frac", "1.5"]
    )
    assert result.exit_code != 0


def test_flavors_takes_no_tuning_options():
    """It lists what OpenStack reports. Nothing to tune, because nothing is derived."""
    help_text = runner.invoke(app, ["flavors", "--help"]).output
    for flag in ("--mem-est-frac", "--mem-reserve-frac", "--mem-reserve-min"):
        assert flag not in help_text, flag


def test_flavors_says_the_usable_figure_is_lower():
    """Dropping the estimate is only safe if the listing warns the number is nominal."""
    from openstack_orchestrator.flavors import cli as flavors_cli

    note = flavors_cli.NOTE.lower()
    assert "nominal" in note
    assert "cluster up" in note, "must point at where the real figure comes from"
