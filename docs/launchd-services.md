# MIDI Sink LaunchAgents

The per-user macOS `launchd` instance manages three persistent services and one scheduled job.

| Label | Work | Owned resource | Shutdown allowance |
| --- | --- | --- | --- |
| `com.midi-sink.recorder` | MIDI capture to JSONL | exclusive flock on `data/daemon.lock` | 30 seconds |
| `com.midi-sink.sessionizer` | JSONL rebuild and analysis watch loop | exact sessionizer command | 120 seconds |
| `com.midi-sink.datasette` | LAN HTTP server | TCP listener on `0.0.0.0:8001` | 30 seconds |
| `com.midi-sink.repertoire` | Nightly matching at 03:15 local time | exclusive flock on `data/repertoire.sqlite3.lock` during each run | launchd default |

The checked-in plists run absolute `.venv` executables with this repository as
their working directory. For the three persistent services, `KeepAlive=true` means every exit—including a clean
exit or `SIGKILL`—is followed by a restart after launchd throttling. A job stops
restarting only when it is unloaded with `bootout`.

## The macOS domain

These are LaunchAgents, not system LaunchDaemons. Load them into
`gui/$(id -u)`, the active `ops` graphical login session:

```bash
mkdir -p data/logs "$HOME/Library/LaunchAgents"
cp launchd/com.midi-sink.*.plist "$HOME/Library/LaunchAgents/"
plutil -lint "$HOME/Library/LaunchAgents/"com.midi-sink.*.plist
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.sessionizer.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.datasette.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.recorder.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.repertoire.plist"
```

An SSH-only login is not a GUI login and cannot be assumed to have this domain.
Once installed, the jobs load again when `ops` logs into macOS. Datasette serves the existing repertoire database immediately. Loading the repertoire agent registers its nightly schedule. For first-time setup, backfill before loading Datasette. [Repertoire rollout](nightly-repertoire.md#davlab-rollout)

## Locks and process identity

`data/daemon.lock` is a permanent inode used for `flock(2)`. The recorder opens
it without truncation, acquires the nonblocking exclusive flock, then replaces
the file text with its PID. A contender that cannot acquire the flock leaves
the holder's PID untouched. The text deliberately remains after shutdown, so
it is useful history but never proof that a recorder is alive; the kernel lock
reported by `lsof` is authoritative.

The dashboard applies the same resource-first rule to every service. It compares
the recorder's flock holder, the exact sessionizer executable and argv, and the
port 8001 listener with launchd's PID. Thus `unloaded` means no job and no owner,
`unmanaged` means a resource owner exists without its LaunchAgent, and
`conflict` means loaded-job and resource ownership disagree. Missing evidence is
reported as `unknown`.

## Shutdown and rebuild safety

On `SIGINT` or `SIGTERM`, the recorder handler only requests shutdown. Normal
control flow cancels MIDI callbacks, closes the input, drains queued events to
JSONL, and then leaves the lock context. The flock is released while the file
and its stale PID remain.

The sessionizer handler also only requests termination. An active rebuild is
allowed to finish, and the next watch iteration is skipped. This is best-effort:
after 120 seconds launchd may send `SIGKILL`. Normal unwinding removes the
uniquely named candidate; after a hard kill, an abandoned candidate is ignored
on restart. The existing validate-then-publish boundary protects the published
database either way.

## Operations

Inspect, restart, and unload a job by label:

```bash
launchctl print gui/$(id -u)/com.midi-sink.recorder
launchctl kickstart -k gui/$(id -u)/com.midi-sink.recorder
launchctl bootout gui/$(id -u)/com.midi-sink.recorder
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.recorder.plist"
```

`kickstart -k` terminates the current child and immediately asks launchd to
start a replacement. `bootout` unloads the job and prevents replacement. Use:

```bash
./scripts/status-services
```

The dashboard reports launchd state/PID/last exit information, resource owners,
HTTP health, recording freshness, shared-validator database health, and log
tails and sizes.

## Logs

Standard output and error append under `data/logs/`. This setup does not rotate
them: they grow indefinitely, and the dashboard warns for each file above
50 MiB. Rotate only while the affected job is booted out so launchd cannot keep
writing through an old file descriptor:

```bash
launchctl bootout gui/$(id -u)/com.midi-sink.recorder
mv data/logs/recorder.log data/logs/recorder.log.$(date +%Y%m%d-%H%M%S)
mv data/logs/recorder.error.log data/logs/recorder.error.log.$(date +%Y%m%d-%H%M%S)
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.recorder.plist"
```

Apply the same sequence to the sessionizer or Datasette log pair. launchd
creates the new active files when it starts the job.
