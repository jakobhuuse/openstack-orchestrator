"""The cloud-config a compute node boots from.

Kept apart from the API code that submits it. This is a shell script in a
string, and reading it should not mean scrolling past OpenStack calls.
"""

import base64

from openstack_orchestrator.utils.config import MUNGE_KEY
from openstack_orchestrator.utils.remote import head_pubkey, operator_pubkeys

# hard: block and retry rather than erroring, so a node survives the head
# restarting nfsd. automount with a short timeout: the node boots before the
# export necessarily exists, and a plain mount there would fail the unit.
NFS_MOUNT_OPTS = "rw,_netdev,hard,nofail,x-systemd.automount,x-systemd.mount-timeout=30"


def compute_user_data(facts, name):
    """cloud-config for one compute node."""
    munge_b64 = base64.b64encode(MUNGE_KEY.read_bytes()).decode()
    keys = [head_pubkey(), *operator_pubkeys()]
    keys_yaml = "\n".join(f"  - {k}" for k in dict.fromkeys(keys))
    head_ip = facts["ip"]
    head_name = facts["name"]

    return f"""#cloud-config
hostname: {name}
preserve_hostname: false

ssh_authorized_keys:
{keys_yaml}

write_files:
  - path: /etc/munge/munge.key.b64
    permissions: '0400'
    content: {munge_b64}

  - path: /usr/local/sbin/compute-setup.sh
    permissions: '0755'
    content: |
      #!/bin/bash
      # Idempotent compute-node setup. Safe to re-run.
      set -euxo pipefail
      export DEBIAN_FRONTEND=noninteractive
      APT='apt-get -o DPkg::Lock::Timeout=300 -y'

      # Keep package postinst from starting daemons before their config exists.
      printf '#!/bin/sh\\nexit 101\\n' > /usr/sbin/policy-rc.d; chmod +x /usr/sbin/policy-rc.d
      $APT update
      $APT install software-properties-common
      add-apt-repository -y universe
      $APT update
      $APT install munge slurmd slurm-client nfs-common chrony
      ( add-apt-repository -y ppa:apptainer/ppa && $APT update && $APT install apptainer ) \\
        || echo "WARNING: apptainer install failed; see the openstack-orchestrator README" >&2
      rm -f /usr/sbin/policy-rc.d

      install -d -o munge -g munge -m 0700 /etc/munge
      base64 -d /etc/munge/munge.key.b64 > /etc/munge/munge.key
      chown munge:munge /etc/munge/munge.key
      chmod 0400 /etc/munge/munge.key

      grep -q ' {head_name}$' /etc/hosts || echo "{head_ip} {head_name}" >> /etc/hosts

      install -d -o slurm -g slurm /var/spool/slurmd /var/log/slurm

      # Configless: slurmd pulls slurm.conf and cgroup.conf from the controller,
      # so this node never holds a copy that can drift out of sync.
      echo 'SLURMD_OPTIONS="--conf-server {head_ip}"' > /etc/default/slurmd

      # The controller may still be writing slurm.conf when this node boots.
      # Retry forever instead of failing the unit and needing a manual restart.
      install -d /etc/systemd/system/slurmd.service.d
      printf '[Service]\\nRestart=always\\nRestartSec=15\\n' \\
        > /etc/systemd/system/slurmd.service.d/retry.conf

      install -d -m 0755 /data
      grep -q ' /data ' /etc/fstab || \\
        echo "{head_ip}:/data /data nfs {NFS_MOUNT_OPTS} 0 0" >> /etc/fstab
      systemctl daemon-reload
      systemctl start data.automount 2>/dev/null || mount -a || \\
        echo "WARNING: /data not mounted yet; it will mount on first access" >&2

      systemctl enable --now chrony
      systemctl enable munge slurmd
      systemctl restart munge
      systemctl restart slurmd
      echo "compute-setup done: $(hostname)"

runcmd:
  - bash /usr/local/sbin/compute-setup.sh
"""
