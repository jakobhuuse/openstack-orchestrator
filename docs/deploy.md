# Deploy

Back to [README](../README.md). See [Prerequisites](../README.md#prerequisites) before starting.

## 1. OpenStack: security group and application credential

_Network → Security Groups → Create_ `slurm-cluster`. Then _Manage Rules → Add Rule_ for each row below. All three are **Ingress** and **IPv4**.

| Rule       | Remote         | Value        | Why                                                                       |
| ---------- | -------------- | ------------ | -------------------------------------------------------------------------- |
| `SSH`      | CIDR           | `0.0.0.0/0`  | Reach the head. See the note below before narrowing this.                 |
| `ALL TCP`  | Security Group | `slurm-cluster` | Slurm (6817/6818 plus ephemeral for `srun`) and NFS (2049) between nodes. |
| `ALL ICMP` | Security Group | `slurm-cluster` | Optional. Lets you `ping` between nodes when debugging.                   |

The head reuses **its own** security groups for every compute node it creates, so the `slurm-cluster`-to-`slurm-cluster` rule is what lets the cluster talk to itself.

Narrow the SSH rule to your own address `/32` if your tenant hands out publicly routable floating IPs.

_Identity → Application Credentials → Create_:

- Give it the **`member`** role. `reader` cannot create servers and the build will fail.
- Set an expiry.
- On the confirmation dialog, click **Download clouds.yaml** (the same one-time screen that shows the secret). It carries the ID and secret, so the generator reads them straight from it and you never copy either by hand. Save it where the SDK looks, `~/.config/openstack/clouds.yaml`, or keep its path for `--clouds-file`.

## 2. Generate the launch template

With that `clouds.yaml` in place (from step 1), render the launch template from it:

```bash
uvx --from "git+https://github.com/jakobhuuse/openstack-orchestrator.git" \
  cluster-head-yaml --copy
```

It reads `auth_url` and the credential from `clouds.yaml`, so nothing is retyped, and it authenticates against Keystone first to check the credential actually carries a role that can create servers and volumes. That check is worth having: a `reader` credential builds a head that boots perfectly and only fails later, at the first `cluster volume create`. Only Keystone is contacted, so this still works on tenants that firewall the rest of the API.

The generated `CLUSTER_PACKAGE` pins the head to the **latest release tag** by default, resolved from the repo at generate time, so you never type a version. Pass `--package` to pin a specific or older release.

Useful flags:

| Flag | Meaning |
|---|---|
| `--cloud NAME` | Which `clouds.yaml` entry to read. Default `openstack`. |
| `--clouds-file PATH` | Read a specific `clouds.yaml`. Default: the SDK's usual search. |
| `--name NAME` | `CLUSTER_NAME`, which also names the compute nodes. Default `slurm`. |
| `--package SPEC` | Override `CLUSTER_PACKAGE`. Defaults to the latest release tag. |
| `-o PATH` | Write to a file instead of stdout. The file holds secrets in cleartext. |
| `-c`, `--copy` | Copy to the clipboard instead of stdout (macOS, Windows, and Linux with `xclip`/`xsel`/`wl-copy`). |
| `--no-verify` | Skip the Keystone check, for generating offline. |

If you keep several `clouds.yaml` files, the SDK uses the first it finds (current dir, then `~/.config/openstack`, then `/etc/openstack`) rather than merging them, so `--clouds-file PATH` is how you point at a specific one. `--cloud NAME` selects an entry within the chosen file, and a wrong name is answered with the list of entries it did find.

Output goes to stdout by default and diagnostics to stderr, so a manual pipe would carry only the template; `--copy` skips the pipe entirely. **There is deliberately no `head.yaml` in the normal flow.** A file holding an application credential that no local program ever reads is a liability with nothing to offset it. `-o` exists for when you want one anyway, and writes it `0600`.

To fill it in by hand instead, [head.yaml.example](../src/openstack_orchestrator/head/head.yaml.example) is the same template with `CHANGEME` placeholders.

## 3. OpenStack: launch the head node

_Compute → Instances → Launch Instance_, then one row per tab of the wizard:

| Tab | Set |
|---|---|
| Details | Name: anything, e.g. `slurm-head`. The head discovers its own name. |
| Source | Ubuntu 26.04, and **Create New Volume: No** |
| Flavor | Anything modest. The head runs the NFS server and the controller, not jobs. |
| Networks | Your tenant network |
| Security Groups | `slurm-cluster` |
| Key Pair | Yours |
| Configuration | Paste the generated template into **Customization Script** |

**Create New Volume** defaults to _Yes_, which boots the instance off a new Cinder volume, leaves the flavor's disk unused, and outlives the instance. That volume is **not** `/data`.

Your key pair is propagated to every compute node the head creates, which is how you SSH to them later. Compute node flavors are chosen separately, with `cluster up`.

The head boots and installs itself. **It creates nothing else**. That is deliberate. Those choices are made on the head with the commands below, where you can see what is actually available and get errors immediately, instead of guessing at launch and then reading cloud-init logs to find out what went wrong.

## 4. Build the cluster from the head

Wait for the instance to boot, associate a floating IP, then:

```bash
ssh ubuntu@<head-floating-ip>               # If the connection refuses, wait
cloud-init status --wait                    # head finished installing (may take some time)

cluster flavors                             # memory each flavor leaves for jobs
cluster volume list                         # what volumes already exist?

sudo cluster volume create --size 100       # or reuse an existing one
sudo cluster volume attach slurm-data          # sets up /data and exports it

sudo cluster up --nodes 8 --flavor m1.large # create nodes and wire up SLURM
sudo cluster status
```

Attach the volume before `cluster up`, so `/data` is exported by the time compute nodes first touch it. Compute nodes need no floating IP: the head reaches them on the tenant network.

Once the cluster is up, see the [command reference](commands.md) for everything `cluster` can do afterward.
