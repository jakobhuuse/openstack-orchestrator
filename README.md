# openstack-orchestrator

[![CI](https://github.com/jakobhuuse/openstack-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/jakobhuuse/openstack-orchestrator/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/jakobhuuse/openstack-orchestrator/graph/badge.svg)](https://codecov.io/gh/jakobhuuse/openstack-orchestrator)
[![Python](https://img.shields.io/badge/python-3.13%2B-3776ab.svg)](https://www.python.org/downloads/)

Stand up and manage a self-managed SLURM cluster on a private OpenStack tenant with **instance/volume-only** access (no Magnum, Heat or Manila), sharing one **Cinder volume** over NFS.

Built for tenants where the OpenStack API is not reachable from outside, only the Horizon dashboard is. You need to create **one head node** by hand in Horizon. Once it is up, it sits on the tenant's internal network, where the API is reachable, and it builds everything else itself through that API from there. Every `cluster` command runs on the head over SSH, never from your own machine, so nothing needs direct API access but the head itself.

The result is one **head** node (slurmctld, NFS server exporting the volume, and wherever you drive your workload from) and N **compute** nodes (slurmd, Apptainer), all sharing `/data` over NFS. It is built for container-based batch workloads, and the shared directories it creates are laid out for a Nextflow driver running on the head, but nothing in the tool is specific to any one pipeline.

`/data` holds:

- `<experiment>/`: one folder per run of your workload, holding its own inputs, results and cache. You launch from in here.
- `work/`: shared scratch and working directory
- `apptainer-cache/`: shared container images
- `tmp/`: `APPTAINER_TMPDIR`, where Apptainer unpacks an image while building a SIF. This is the only temporary scratch the volume holds, because it is the only kind that is gigabytes at a time. Everything smaller keeps using each node's local `/tmp`, so ordinary logins (tmux sockets, editors, `apt`) never touch NFS.
- `.nextflow/`: `NXF_HOME`, for a Nextflow driver on the head.

## Installation

There is no package index. The `cluster` command is installed on the head straight from this GitHub repo, by release tag, over HTTPS, by the launch template, so you normally never run this by hand. The equivalent is:

```bash
uv tool install "git+https://github.com/jakobhuuse/openstack-orchestrator.git@v0.0.5"
```

For development, clone the repo and work from the checkout:

```bash
uv sync
uv run cluster --help
```

## Testing

The suite runs under pytest (see [tests/](tests/)). It needs only the dev dependencies, no cluster.

```bash
uv sync                 # install dev deps (pytest, pytest-cov, ruff)
uv run pytest           # run the tests
uv run pytest --cov     # run with a coverage report
```

## Repository layout

Everything lives under `src/openstack_orchestrator/`. Each subcommand is its own package holding a `cli.py` and the module that does the work, composed by the top-level `cli.py`. A `cli.py` only declares arguments, prompts, and renders results, so the logic beside it stays callable and testable on its own.

| Path                                  | Purpose                                                          |
| ------------------------------------- | ---------------------------------------------------------------- |
| `cli.py`                              | Mounts every subcommand. The `cluster` entry point.              |
| `up/nodes.py`                         | Creating compute nodes and wiring them into SLURM.               |
| `rebuild/replace.py`                  | Replacing specific nodes in place.                               |
| `down/teardown.py`                    | Deleting this cluster's compute nodes.                           |
| `volume/manage.py`                    | Creating, attaching and detaching the `/data` volume.            |
| `status/report.py`, `flavors/listing.py` | Gathering what those commands display.                        |
| `self_update/updater.py`              | Upgrading the orchestrator on the head.                          |
| `credential/rotate.py`                | Verifying and swapping in a new application credential.          |
| `head/`                               | Everything about the head itself, before and during its life.    |
| `utils/cloud.py`                      | Everything that talks to the OpenStack API.                      |
| `utils/slurm.py`                      | `slurm.conf`, `/etc/hosts`, `scontrol`, `squeue`.                |
| `utils/storage.py`                    | The `/data` filesystem, mount and NFS export.                    |
| `utils/remote.py`                     | SSH to compute nodes, and the keys that make it work.            |
| `utils/userdata.py`                   | The cloud-config a compute node boots from.                      |
| `config.py`                           | Paths and reading and writing `cluster.env`.                     |
| `utils/console.py`                    | Progress output, and the subprocess helper.                      |
| `errors.py`                           | The one exception the CLI layer renders.                         |

Failures are raised as `ClusterError` rather than exiting, so how an error looks stays the command layer's decision.

`head/` holds the two commands that cannot assume a cluster exists, which is why they are separate console scripts rather than `cluster` subcommands:

| Path                       | Purpose                                                            |
| -------------------------- | ------------------------------------------------------------------ |
| `head/template.py`         | Renders the launch template. Backs `cluster-head-yaml`.            |
| `head/setup.py`            | Runs the bootstrap. Backs `cluster-head-setup`.                    |
| `head/head.yaml.example`   | The tracked launch template, with `CHANGEME` placeholders.         |
| `head/head-setup.sh`       | The bootstrap itself.                                              |

The two non-Python files sit inside the package rather than at the repo root because both are read at runtime by an installed copy that has no checkout to look at.

**Secrets never go in a tracked file.** `head.yaml.example` is tracked and must stay free of real values, which a test enforces. The rendered output goes to stdout, so in the normal flow it never becomes a file at all.

## Prerequisites

- Ubuntu **26.04** cloud image, an SSH keypair, and quota for 1 head + N compute instances, one Cinder volume, one security group.
- An **application credential** with a role that can create servers and volumes.
- Outbound access to **github.com** over 443 from the tenant. The head installs and self-updates from there. Everything else it fetches (uv, apt, Nextflow) is over the same egress, so if those work github.com almost certainly does, but it is worth confirming given a firewalled tenant.

## Deploy

Four steps take you from a bare OpenStack tenant to a running cluster (a security group and application credential, a generated launch template, the head node launched by hand in Horizon, and the cluster built from the head). Full walkthrough in [docs/deploy.md](docs/deploy.md).

## `cluster` command reference

Installed on the head as `/usr/local/bin/cluster`. Every command reads its credential from `/etc/cluster/cluster.env`, written from the launch template at launch. For full reference, with one section per command, check out [docs/commands.md](docs/commands.md).

| Command                 | Needs sudo | What it does                                                        |
| ----------------------- | ---------- | ------------------------------------------------------------------- |
| `cluster flavors`       | no         | Flavors and the memory each leaves for jobs                         |
| `cluster volume list`   | no         | Volumes in the project, and which are attachable                    |
| `cluster volume create` | **yes**    | Create a new Cinder volume                                          |
| `cluster volume attach` | **yes**    | Attach a volume, set it up as `/data`, export it                    |
| `cluster up`            | **yes**    | Create or scale compute nodes, then wire up SLURM                   |
| `cluster rebuild`       | **yes**    | Replace specific compute nodes in place                             |
| `cluster status`        | **yes**    | Instances plus `sinfo`                                              |
| `cluster down`          | **yes**    | Delete this cluster's compute nodes                                 |
| `cluster self-update`   | **yes**    | Upgrade the orchestrator on this head                               |
| `cluster rotate-credential` | **yes** | Verify and swap in a new application credential                 |
| `cluster facts`         | no         | Print discovered facts as shell vars (used by `cluster-head-setup`) |

`sudo` is needed by anything that reads `CLUSTER_NAME` from `cluster.env`, which is root-only because it holds the application credential, plus anything that writes system state. `flavors` and `volume list` only talk to the API, so they run as `ubuntu`.

## Changing SLURM config

`slurm.conf` lives **only on the head**. Compute nodes run `slurmd --conf-server <head>` and fetch it (configless), so there is no fan-out and no chance of nodes drifting out of sync:

```bash
sudo vim /etc/slurm/slurm.conf
sudo scontrol reconfigure
```

## Running a workload

The cluster is a plain SLURM cluster with Apptainer on every node and a shared `/data`, so anything that submits to SLURM works. Give each run its own folder under `/data` and launch from inside it, not from the home directory:

```text
/data/<experiment>/
    input/                          # staged with rsync from your machine
    results/                        # created by the run
```

Stage inputs with `rsync -av ./mydata/ ubuntu@<head-ip>:/data/<experiment>/input/`, and run under **tmux** so the driver survives SSH disconnects.

For a worked example of a Nextflow pipeline built to run on a cluster like this, see [cell-paint-pipeline](https://github.com/jakobhuuse/cell-paint-pipeline), which ships a `slurm` profile targeting exactly this layout. The head's `/etc/profile.d/cluster-tmp.sh` already points `NXF_HOME` and Apptainer's cache and build scratch at `/data`, and a shared `work/` on `/data` is what lets `nextflow run ... -resume` re-use completed tasks.

## Troubleshooting

### The head

- **No `cluster` command after boot**: the bootstrap never finished. `cloud-init status --long`, then `sudo tail -50 /var/log/cloud-init-output.log`. Most likely it could not install `CLUSTER_PACKAGE`, or `cluster-head-setup` refused because a `CHANGEME` placeholder was still in place, which means the raw `.example` got pasted instead of a generated template.
- **Boot fails installing `CLUSTER_PACKAGE` with a git or network error**: the tenant cannot reach github.com over 443. Check egress from the head, then re-run `sudo bash /usr/local/sbin/cluster-bootstrap.sh`.
- **`cluster` exists but every command fails with 403 / "could not connect"**: the credential is wrong or expired. Note the head boots **fine** with a `reader` credential, because setup only reads. You find out at the first `volume create` or `up`. It needs the `member` role.
- **`cluster facts failed: could not determine this instance's image`**, or `cluster-head-setup` dies with `CLUSTER_HEAD_NAME: unbound variable` right after it: the head was booted from a **volume** rather than its flavor's own disk (Horizon's Source tab, **Create New Volume: Yes**), and that volume's own Cinder metadata does not record the image it came from either. A `vda` the same size as the flavor's disk does not rule this out: Horizon defaults a created volume's size to match the flavor unless you type a different number, so size alone never tells you which case you are in. Every compute node is built to match the head's image, so there has to be one to copy. Relaunch with **Create New Volume: No**.
- **Re-running the head setup**: `sudo cluster-head-setup` is idempotent and is how you recover a head that came up wrong. It will not regenerate the munge key or SSH key if they exist, so it will not orphan running compute nodes.
- **Upgrading the orchestrator on a live head**: `sudo cluster self-update`. Do not reach for `uv tool upgrade` directly: the bootstrap installed the tool into `/opt/uv/tools`, and uv only looks there if `UV_TOOL_DIR` is set, which it is not in a normal shell. `self-update` sets it for you.

### Storage

- **No `/data` on the head**: nothing is attached yet. `cluster volume list`, then `sudo cluster volume attach NAME`. `vda` is always the head's root disk, whether it booted from the flavor's own disk or from a volume (**Create New Volume = Yes**) — either way, it is never `/data`. `/data` only appears once `cluster volume attach` puts it on a second device.
- **`cluster volume attach` refuses: "already holds a ext4 filesystem"**: working as intended. It will not format a volume that has data on it. Mount it by hand to keep it, or pass `--force-format` to erase it.
- **`/data` empty on compute nodes but fine on the head**: the node's address is not in the export. `sudo exportfs -v` on the head lists one line per compute node, and the node's own IP must appear verbatim. If it is missing, the export has fallen behind the cluster: `sudo cluster volume attach NAME` re-runs the setup on an already-attached volume and rewrites the export from the nodes the API reports right now. This is the expected cost of exporting to nodes rather than to the whole subnet, so check it first whenever a node cannot see `/data`.

### SLURM

- **`slurmctld` refuses to start: "read '<other>' from the state files in StateSaveLocation"**: `ClusterName` is derived from `CLUSTER_NAME`, and it changed. Slurm keeps the name it last ran under in `/var/spool/slurmctld/clustername` and refuses to start against a mismatch, because two clusters sharing a `StateSaveLocation` would corrupt it. If the new name is the one you want, drop the stale file and start again: `sudo systemctl stop slurmctld && sudo rm /var/spool/slurmctld/clustername && sudo systemctl start slurmctld`. Queued jobs do not survive this.
- **Nodes `INVAL`, `Reason=Low RealMemory (reported:X < configured:Y)`**: SLURM rejects any node reporting less memory than `slurm.conf` claims. `cluster up` measures a node to avoid this, so you only see it after editing by hand. Set `RealMemory` at or below the reported number, then `sudo scontrol reconfigure`. No fan-out needed: the head holds the only copy.
- **Jobs stuck `PD` forever on healthy idle nodes**: the job asks for more than any node offers. `scontrol show job <id>` shows `Reason=Resources`; compare what it requested against the `RealMemory` and `MemSpecLimit` that `cluster up` printed, or `scontrol show node <name>`. No number of nodes fixes a job that fits on none of them.
- **Getting a shell on a compute node**: from the head, `ssh slurm-compute-3`. No sudo, no agent forwarding, no `-i`. Compute nodes have no floating IP, so this only works from the head, which is also the only place the key lives.
- **A node answers SSH with "Please login as the user ubuntu rather than the user root"**: that node predates the fix below and its copy of *your* key is booby-trapped. Use `ssh slurm-compute-N`, which uses the head's key instead and is unaffected. `cluster up` used to copy `/root/.ssh/authorized_keys` from the head verbatim onto each node's `ubuntu` account, and on an Ubuntu cloud image your key sits in root's file behind a forced command that prints exactly that line and hangs up. Nodes created now get a stripped key. Existing nodes keep the bad entry until rebuilt.
- **`slurmd` never starts on a compute node**: it retries every 15s until the controller answers, so give it a minute. If it persists, `ssh slurm-compute-N` and check `systemctl status slurmd` and `journalctl -u slurmd`.
- **Nodes `down`/`drain`, "Munge decode failed"**: the node's munge key does not match the head's. `chrony` keeps clocks synced, so the usual cause is a node left over from a **previous head**: each head generates its own key. Rebuild the affected ones: `sudo cluster rebuild 3 4`. If every node is affected, `sudo cluster down && sudo cluster up --nodes N --flavor F` is faster.
- **A rebuilt node comes back DOWN and stays there**: `ReturnToService=2` returns a DOWN node to service when it re-registers, but only *with a valid configuration*, so this is a config mismatch rather than a stuck state. Almost always it is the `Low RealMemory` case above. `scontrol show node <name>` gives the reason.
- **A node stuck `drain` rather than `down`**: `ReturnToService` governs DOWN only, so a drained node stays drained no matter what it reports at registration. Clear it with `sudo scontrol update NodeName=<name> State=RESUME`, or rebuild it.

### Containers

- **`apptainer` not found after boot**: it is installed best-effort, and the PPA may lag a fresh Ubuntu release. Install the `.deb` from <https://github.com/apptainer/apptainer/releases>.

## Known Issues

- **Some nodes have been observed to stay `down*` in `sinfo` permanently.** The trailing `*` means slurmctld cannot reach the node at all, not a config mismatch like the `Low RealMemory` case above. This has been observed to be a networking problem on the OpenStack side, not SLURM or munge, and `cluster rebuild <node>` does not fix it since the replacement instance comes up with the same problem. There is nothing to do from the orchestrator or SLURM side. Raise it with whoever manages the OpenStack deployment.

## License

Licensed under the [BSD 3-Clause License](LICENSE). Copyright (c) 2026 Jakob Huuse, SINTEF Industri.
