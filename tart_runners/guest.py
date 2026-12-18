import logging
import os
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)

ASKPASS = Path(__file__).with_name("askpass.sh")

# Guests are fresh clones with new host keys every boot, so there is nothing to pin.
SSH_OPTIONS = [
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "LogLevel=ERROR",
    "-o", "PubkeyAuthentication=no",
    "-o", "PreferredAuthentications=password,keyboard-interactive",
    "-o", "NumberOfPasswordPrompts=1",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=6",
]

RUNNER_TARBALL = "actions-runner.tar.gz"
AGENT = "org.cirruslabs.tart-guest-agent"
AGENT_PLIST = f"/Library/LaunchAgents/{AGENT}.plist"


class GuestError(Exception):
    pass


class Guest:
    def __init__(self, ip, username, password):
        self.ip = ip
        self.username = username
        self._env = {
            **os.environ,
            "SSH_ASKPASS": str(ASKPASS),
            "SSH_ASKPASS_REQUIRE": "force",
            "TART_RUNNERS_VM_PASSWORD": password,
        }

    def run(self, command, stdin=None, timeout=120):
        try:
            result = subprocess.run(
                self._ssh(command),
                stdin=stdin if stdin is not None else subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=self._env,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise GuestError(f"{command!r} timed out after {timeout}s") from e
        if result.returncode != 0:
            raise GuestError(f"{command!r} exited {result.returncode}: {result.stderr.strip()}")
        return result.stdout

    def wait_until_reachable(self, timeout, vm):
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.run("true", timeout=20)
                return
            except GuestError as e:
                log.debug("SSH to %s not up yet: %s", self.ip, e)
                if vm.poll() is not None:
                    raise GuestError(f"VM exited with {vm.returncode} before SSH came up") from e
                if time.monotonic() > deadline:
                    raise GuestError(f"SSH not reachable after {timeout}s: {e}") from e
            time.sleep(2)

    def install_runner(self, tarball):
        with open(tarball, "rb") as f:
            self.run(f"cat > {RUNNER_TARBALL}", stdin=f, timeout=300)
        # SSH gives the runner a non-login shell, which skips ~/.zprofile, where the image puts
        # Homebrew. Save the login-shell PATH for start_runner; without it, jobs can't find gh.
        self.run(
            f"rm -rf actions-runner && mkdir actions-runner"
            f" && tar -xzf {RUNNER_TARBALL} -C actions-runner && rm {RUNNER_TARBALL}"
            f" && /bin/zsh -lc 'echo $PATH' > actions-runner/.path",
            timeout=300,
        )

    def make_agent_interactive(self):
        # Jobs are children of the guest agent. macOS runs a launch agent with no ProcessType at
        # utility priority, where sleeps and timers fire tens of milliseconds late, which slows
        # anything that polls and fails tests that assert on timing. Interactive gives jobs the
        # timers an app gets. A separate launch agent for the runner would get them too, but lose
        # the screen and input permissions the image grants the guest agent.
        domain = "gui/$(id -u)"
        self.run(
            f"for i in $(seq 60); do launchctl print {domain}/{AGENT} > /dev/null 2>&1 && break; sleep 1; done"
            f" && sudo -n plutil -replace ProcessType -string Interactive {AGENT_PLIST}"
            f" && launchctl bootout {domain}/{AGENT}"
            f" && for i in $(seq 30); do launchctl bootstrap {domain} {AGENT_PLIST} 2> /dev/null && exit 0; sleep 1; done"
            f"; echo 'could not restart the guest agent' >&2; exit 1",
            timeout=150,
        )

    def start_runner(self, jit_config, log, tart, vm):
        # The runner starts through Tart's guest agent, not SSH, so jobs run in the GUI login
        # session and can open windows. The config goes over stdin so it never appears in the
        # host's process list. Jobs inherit the runner's PATH, and run.sh doesn't read .path
        # (only the runner's service wrapper, runsvc.sh, does), so set it here as runsvc.sh would.
        # The guest agent's session has no locale, so jobs would see US-ASCII. This is the value
        # they had when the runner started over SSH.
        process = tart.exec(
            vm,
            'read -r config && cd "$HOME" && PATH=$(cat actions-runner/.path)'
            ' && LC_CTYPE=C.UTF-8 exec actions-runner/run.sh --jitconfig "$config"',
            log,
        )
        process.stdin.write(jit_config.encode() + b"\n")
        process.stdin.close()
        return process

    def _ssh(self, command):
        return ["ssh", *SSH_OPTIONS, f"{self.username}@{self.ip}", command]
