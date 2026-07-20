"""Talking to a running SLURM: /etc/hosts, scontrol and squeue."""

import re
import subprocess
from pathlib import Path

from openstack_orchestrator.utils.config import SLURM_CONF
from openstack_orchestrator.utils.console import note, run, warn

HOSTS_BEGIN = "# BEGIN cluster-managed"
HOSTS_END = "# END cluster-managed"


def write_hosts_block(entries):
    """Replace the managed block in /etc/hosts, leaving everything else alone."""
    block = [HOSTS_BEGIN, *[f"{ip}\t{name}" for name, ip in entries], HOSTS_END]
    text = Path("/etc/hosts").read_text()
    if HOSTS_BEGIN in text:
        text = re.sub(
            rf"{re.escape(HOSTS_BEGIN)}.*?{re.escape(HOSTS_END)}",
            "\n".join(block),
            text,
            flags=re.S,
        )
    else:
        text = text.rstrip("\n") + "\n" + "\n".join(block) + "\n"
    Path("/etc/hosts").write_text(text)


def restart_slurmctld():
    """Restart, not reconfigure: node addresses are only resolved at daemon start."""
    subprocess.run(["systemctl", "restart", "slurmctld"], check=True)


def stop_slurmctld():
    """Stop the controller, tolerating it not running."""
    subprocess.run(["systemctl", "stop", "slurmctld"], check=False)


def show_sinfo():
    """Print sinfo.

    Without slurm.conf, sinfo falls back to configless discovery and emits four
    lines about a DNS SRV lookup, which reads like a fault but only means the
    cluster has not been built yet.
    """
    if not SLURM_CONF.exists():
        note(
            "SLURM is not configured yet: no compute nodes have been wired up.",
            "Run `sudo cluster up --nodes N --flavor FLAVOR`.",
        )
        return
    subprocess.run(["sinfo"], check=False)


def scontrol_update(names, state, reason=None):
    """Set SLURM node state. A no-op before the cluster has been wired up."""
    if not names or not SLURM_CONF.exists():
        return
    cmd = ["scontrol", "update", f"NodeName={','.join(names)}", f"State={state}"]
    if reason:
        cmd.append(f"Reason={reason}")
    r = run(cmd)
    if r.returncode != 0:
        warn(f"scontrol State={state} failed: {(r.stderr or r.stdout).strip()}")


def jobs_on_nodes(names):
    """Job IDs currently allocated to any of these nodes."""
    if not SLURM_CONF.exists():
        return []
    r = run(
        [
            "squeue",
            "-h",
            "-o",
            "%i",
            "-w",
            ",".join(names),
            "-t",
            "running,suspended,completing",
        ]
    )
    if r.returncode != 0:
        # Report rather than return a reassuring empty list: this decides
        # whether it is safe to destroy the nodes.
        warn(f"could not check for jobs on these nodes: {(r.stderr or r.stdout).strip()}")
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def running_jobs():
    """How many SLURM jobs are live, or 0 if SLURM is not up yet."""
    if not SLURM_CONF.exists():
        return 0
    r = run(["squeue", "-h", "-o", "%i"])
    if r.returncode != 0:
        return 0
    return len([ln for ln in r.stdout.splitlines() if ln.strip()])
