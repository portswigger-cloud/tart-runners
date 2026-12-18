# tart-runners

Ephemeral GitHub Actions runners on Apple Silicon Macs, one [Tart](https://tart.run) VM per job.

Each Mac runs up to two slots (Apple's licence allows two macOS VMs per Mac). A slot loops:

1. Clone the VM image and boot it.
2. Copy in the Actions runner, which the host downloaded and checked against the SHA-256 GitHub publishes.
3. Register a single-use runner with a [JIT config](https://docs.github.com/en/rest/actions/self-hosted-runners#create-configuration-for-a-just-in-time-runner-for-an-organization), named `<host>-<slot>-<random>`.
4. Run one job, then delete the VM and the registration.

The runner starts through [Tart's guest agent](https://github.com/cirruslabs/tart-guest-agent), so jobs run in the VM's
GUI login session and can open windows. The image needs the guest agent running as a launch agent and auto-login for
`vm.username`. To send input and capture the screen, jobs also need the image to grant the guest agent those
permissions, which needs a signed guest agent (0.14 or later). Current Cirrus Labs images have all of this.

Before starting the runner, tart-runners sets the guest agent's launch agent to `ProcessType` `Interactive` and restarts
it, which needs passwordless `sudo` for `vm.username`. Without it macOS runs jobs at utility priority, where sleeps and
timers fire tens of milliseconds late.

`vm.display` fixes the VM's screen size, for jobs that compare screenshots. `vm.disk_gb` grows the image's disk before
boot, and the guest agent's daemon then expands the filesystem to fill it.

It's plain Python 3.11+ with no dependencies, inspired by [Sand](https://github.com/khoi/sand).

## Configuration

One declarative TOML file describes the whole fleet. See [`examples/config.toml`](examples/config.toml). Each kind of
Mac has a `[machines.<name>]` entry giving its slots, VM size and extra labels, picked by matching the host's cores and
memory exactly. A Mac with no matching entry refuses to install, so a new kind of Mac gets sized on purpose.

Unknown keys are errors, so a typo fails the install rather than being ignored. Check a file with:

```
python3 -m tart_runners validate config.toml --cores 12 --memory-gb 48
```

The GitHub App needs the organization permission *Self-hosted runners: read and write*. Its private key stays on
the host, at the path in `github.private_key`.

## Install

On a Mac with Homebrew, for the user the runners will run as:

```
sudo ./install.sh <user> config.toml
```

This installs Python and Tart with Homebrew, copies the code to `/Library/Application Support/tart-runners`, keeps the
Mac awake, shortens the VM DHCP lease, and loads one launch daemon per slot, running as the user. It also installs a `tart-runners` command. It then waits
up to ten minutes for every slot to have a runner online, and exits non-zero if they don't.

Rerunning it is safe. A slot picks up a new release or config after its current job, so jobs aren't interrupted.

## Operating

```
tart-runners check                                 # are this host's runners online?
tart-runners disable --reason "flaky disk"         # stop taking jobs; running jobs finish first
tart-runners enable                                # start taking jobs again
tail -f ~/Library/Logs/tart-runners/slot-1.log    # slot log
tail -f ~/Library/Logs/tart-runners/vm-1.log      # tart and runner output
```

A disabled host deregisters idle runners within a minute and lets busy ones finish their job. Until it's enabled,
`check` fails straight away with the reason, so the installer fails fast too. It survives restarts and reinstalls.

A slot that fails retries with backoff, up to five minutes. Its last state is in
`~/Library/Application Support/tart-runners/slot-<n>.json`, and `check` prints it.

## Development

```
python3 -m unittest discover -s tests -t .
```
