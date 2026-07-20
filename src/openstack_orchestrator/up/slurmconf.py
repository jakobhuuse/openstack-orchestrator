"""Generating slurm.conf and cgroup.conf.

Only `cluster up` writes these. Compute nodes fetch slurm.conf from the
controller (configless), so the head holds the only copy and a change needs
no fan-out.
"""

import textwrap

from openstack_orchestrator.utils.config import CGROUP_CONF, SLURM_CONF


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
        SlurmctldParameters=enable_configless
        AuthType=auth/munge
        SlurmUser=slurm
        SlurmctldPort=6817
        SlurmdPort=6818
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
