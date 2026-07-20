"""slurm.conf, /etc/hosts and the scontrol calls that go with them."""

import re
import subprocess
import textwrap
from pathlib import Path

from openstack_orchestrator.utils.config import CGROUP_CONF, SLURM_CONF
from openstack_orchestrator.utils.console import run, warn

HOSTS_BEGIN = "# BEGIN cluster-managed"
HOSTS_END = "# END cluster-managed"

# RealMemory must not exceed what the node reports or slurmctld rejects it with
# "Low RealMemory ... INVAL". We measure a real booted node rather than trusting
# the flavor's nominal RAM (a 4096 MB flavor reports ~3916), then hold back a
# little so a node with a slightly different kernel still fits.
MEM_MARGIN_FRAC = 0.01
MEM_MARGIN_MIN_MB = 64

# MemSpecLimit is subtracted from RealMemory when scheduling, reserving memory
# the kernel, sshd, slurmd and the NFS client can always have. This is not
# optional slack. Jobs here have been observed using 100% of their allocation,
# so without a reservation Slurm would pack a node to its last megabyte of
# really-used memory and the next kernel allocation would kill something that
# matters. Override per-cluster with --mem-spec-limit if 10% is wrong for you.
MEM_RESERVE_FRAC = 0.10
MEM_RESERVE_MIN_MB = 2048

# A flavor's nominal RAM is not what the node reports. Measured ratios were
# 3916/4096 = 0.956 and 50189/51200 = 0.980, so the loss is mostly fixed
# overhead rather than a clean fraction. 0.95 under-states both, which is the
# safe direction to be wrong in. Only used when there is no booted node to
# measure, i.e. by `cluster flavors`.
FLAVOR_MEM_EST_FRAC = 0.95


def memory_plan(node_mb, reserve_override=None):
    """Turn a node's total memory into (RealMemory, MemSpecLimit, schedulable).

    Single source of truth so `cluster flavors` estimates exactly what
    `cluster up` will configure, rather than approximating it separately.
    """
    real = node_mb - max(MEM_MARGIN_MIN_MB, int(node_mb * MEM_MARGIN_FRAC))
    reserve = (
        int(reserve_override)
        if reserve_override
        else max(MEM_RESERVE_MIN_MB, int(real * MEM_RESERVE_FRAC))
    )
    return real, reserve, max(0, real - reserve)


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


def node_spec_for(cluster_name, indices):
    """A slurm.conf NodeName range covering exactly the indices that exist.

    Derived from what is actually there, so a gap (a node deleted by hand)
    never makes slurm.conf claim a node that is gone.
    """
    idx = sorted(indices)
    if idx == list(range(1, len(idx) + 1)):
        if len(idx) > 1:
            return f"{cluster_name}-compute-[1-{len(idx)}]"
        return f"{cluster_name}-compute-1"
    return f"{cluster_name}-compute-[{','.join(str(i) for i in idx)}]"


def write_slurm_conf(facts, cluster_name, node_spec, cpus, real_memory, mem_spec_limit):
    node_line = (
        f"NodeName={node_spec} CPUs={cpus} RealMemory={real_memory} "
        f"MemSpecLimit={mem_spec_limit} State=UNKNOWN"
    )
    SLURM_CONF.parent.mkdir(parents=True, exist_ok=True)
    SLURM_CONF.write_text(
        textwrap.dedent(f"""\
        ClusterName={cluster_name}
        SlurmctldHost={facts["name"]}
        # enable_configless lets slurmd fetch this file from the controller, so
        # this is the only copy in the cluster and changes need no fan-out.
        SlurmctldParameters=enable_configless
        AuthType=auth/munge
        SlurmUser=slurm
        SlurmctldPort=6817
        SlurmdPort=6818
        # Non-default (0 would keep a node DOWN until an admin resumes it by
        # hand). Nodes here are cattle: `cluster up` and `cluster rebuild`
        # replace them freely, and a replacement comes back under the same name,
        # so requiring a manual resume after every rebuild would be busywork.
        # 2 rather than 1 because a node is set DOWN for reasons other than
        # being unresponsive, and those clear on rebuild too. This still does
        # not let a misconfigured node in: returning to service requires
        # registering with a *valid* configuration, so one reporting less
        # memory than RealMemory claims stays INVAL either way.
        ReturnToService=2
        StateSaveLocation=/var/spool/slurmctld
        SlurmdSpoolDir=/var/spool/slurmd
        SlurmctldPidFile=/run/slurmctld.pid
        SlurmdPidFile=/run/slurmd.pid
        SchedulerType=sched/backfill
        SelectType=select/cons_tres
        SelectTypeParameters=CR_CPU_Memory
        ProctrackType=proctrack/cgroup
        TaskPlugin=task/cgroup
        SlurmctldTimeout=120
        SlurmdTimeout=300
        SlurmctldLogFile=/var/log/slurm/slurmctld.log
        SlurmdLogFile=/var/log/slurm/slurmd.log
        {node_line}
        PartitionName=compute Nodes=ALL Default=YES MaxTime=INFINITE State=UP
        """)
    )
    CGROUP_CONF.write_text(
        textwrap.dedent("""\
        CgroupPlugin=cgroup/v2
        ConstrainCores=yes
        ConstrainRAMSpace=yes
        """)
    )


def restart_slurmctld():
    """Restart, not reconfigure: node addresses are only resolved at daemon start."""
    subprocess.run(["systemctl", "restart", "slurmctld"], check=True)


def show_sinfo():
    """Print sinfo.

    Without slurm.conf, sinfo falls back to configless discovery and emits four
    lines about a DNS SRV lookup, which reads like a fault but only means the
    cluster has not been built yet.
    """
    if not SLURM_CONF.exists():
        print("SLURM is not configured yet: no compute nodes have been wired up.")
        print("Run `sudo cluster up --nodes N --flavor FLAVOR`.")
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
