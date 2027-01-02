# Mascope File Agent

The File Agent runs on an instrument computer, watches a folder, and uploads
each new data file in it to a [Mascope](https://github.com/ultra-trace-systems/mascope)
server. It pairs the machine with the server, renews its own credential,
retries an upload that fails, and logs what the server made of each file.

## The program

Instrument computers run the File Agent as a Windows program, installed from
`Mascope-File-Agent-Setup.exe` on the
[Mascope releases page](https://github.com/ultra-trace-systems/mascope/releases).
The [instrument guide](https://github.com/ultra-trace-systems/mascope/blob/master/docs/user/instruments/index.md)
covers installing, pairing and configuring it. Nothing on this page is needed
for that.

## The library

This package is the same agent as a Python library, for a program that already
runs on the instrument computer and wants the uploads in its own process.

```sh
pip install mascope-file-agent
```

```python
from mascope_file_agent import Agent, AgentSettings, identity

config_path = r"C:\Users\lab\AppData\Roaming\Mascope\FileAgent\config.toml"
settings = AgentSettings.from_file(config_path)

# Once per process, before pairing and before an agent starts: the service the
# machine is paired as, the version the server shows for it, and how the
# server's certificate is verified.
identity(
    "file-agent",
    version="1.2.3",
    verify_tls=settings.verify_tls,
    ca_bundle=settings.ca_bundle,
)

agent = Agent(settings, persist_token=settings.token_writer(config_path))
agent.start()  # returns; the agent runs on threads of its own
...
agent.stop(timeout=30)
```

- `identity()` names the service the machine pairs and uploads as.
  `file-agent` is the File Agent's own; a program that controls the
  instrument can pair as `instrument-agent`, so that Mascope lists its
  machines apart from standalone File Agents. The server accepts a token
  under the name it was paired as and no other, so the agent saves that
  name with every token in `config.toml` (`paired_as`), and
  `identity(settings.service_name(unpaired="instrument-agent"), ...)` names
  it again: a machine pairs as `instrument-agent` only when it has no token
  yet, and one that holds a token stays what it was paired as. A token
  saved before the name was recorded is a File Agent's, which covers a File
  Agent configuration the program takes over. Moving a paired machine to the
  other name means pairing it again under that name; the new pairing is a
  new machine under Paired machines, and the old one stays there until
  someone revokes it. A Mascope server older than the `instrument-agent`
  name refuses to pair under it, and setup prints the server's reason.
- `ca_bundle` is the full path of a PEM file of root CA certificates, for a
  server whose certificate comes from an organisation's own CA. Given, it is all the
  process trusts: neither the public authorities nor `REQUESTS_CA_BUNDLE`
  count. Leave it out and nothing changes for a program that passes
  `verify_tls` alone. `Agent(settings)` raises `ConfigError` when the file in
  `settings.ca_bundle` is missing or holds no certificate. The agent does not
  read the Windows certificate store.
- A program that saves tokens itself, through a `persist_token` of its own
  rather than `AgentSettings.token_writer()`, saves `mascope_sdk.SERVICE_NAME`
  as `paired_as` with each one, as `token_writer()` does. A token the agent
  re-pairs is paired under that name, whatever the file said at the start.
- `AgentSettings` holds the keys of the `[file-agent]` section of the File
  Agent's `config.toml`, so a configuration written by the program is read as
  it is. `AgentSettings(host=..., access_token=..., source=..., instrument=...)`
  builds one without a file.
- `Agent.start()` returns at once and `Agent.run_until_complete()` blocks until
  interrupted. `Agent.stop(timeout)` waits for the uploads under way, gives up
  on the rest when the time runs out, and returns whether everything ended.
  A file waiting for a server that cannot be reached is not waited for: it
  stays in the watched folder and the log names it.
  `Agent.running` says whether it is still at work. An agent runs once; build
  another to run again.
- On the main thread, `Agent.run_until_complete()` takes Ctrl+C for itself
  while it runs. It replaces Python's handler for SIGINT with one that counts
  the interrupts and puts Python's back before it returns; the agent acts on
  each within a second or so: the first stops it and waits for the uploads
  under way, a second keeps it waiting, a third stops it without them. A
  handler your program has set is left in place, and so is a process that
  ignores interrupts. On any other thread nothing is replaced, and
  `Agent.stop()` is what ends the run.
- `Agent.on_ready(callback)` calls `callback(path)` with each complete file
  before it is uploaded, one file at a time, on the watcher's thread. A step
  that raises is logged, and the file is uploaded all the same.
- A file's acquisition record goes with its upload: a JSON document the
  program writes beside the file, `<file>.mascope.json`, saying which
  step of which run acquired it and under which chemistry. Write it in
  an `on_ready` step and it is there when the file is uploaded.
  `mascope_sdk.acquisition` holds the schema: build an
  `AcquisitionRecord` and write `acquisition.dump(record)`. A record
  the agent cannot use, or a server too old to keep one, never keeps
  the file from being uploaded.
- `logger=` takes anything with the methods of a standard `logging.Logger`;
  without one the agent logs to the `mascope_file_agent` logger.
- `repair=` decides what happens when the server refuses the machine's
  credential. The default only says so in the log; `ConsoleRepair()` asks at
  the console and pairs there, as the program does. Subclass `Repair` to show
  the refusal in a user interface.
- `persist_token=` is called with each renewed access token.
  `settings.token_writer(path)` rewrites that `config.toml`, which suits a
  file holding nothing but the `[file-agent]` section.
- `state_path=` is where the agent keeps its record of what it uploaded and
  what it still had to upload, as JSON (`mascope_file_agent.state` documents
  the layout). `AgentSettings.state_path(config_path)` puts it beside that
  `config.toml`, where the program keeps it. With one, the agent uploads at
  start the files that arrived while it was stopped, and the ones it had not
  finished with when it stopped: see `mascope_file_agent.catch_up`, and the
  `catch_up_days` and `catch_up_files` settings. Those files are not handed
  to the `on_ready` steps. A start with no record yet records the files in
  the watched folder as there already and sends none of them. Without a
  `state_path`, the agent uploads only the files it sees arrive.

Only one agent may watch a folder: two would upload every file twice.

The account the agent runs as needs the Modify right in the watched folder,
not only the right to read it. The agent renames each new file to its own name
to tell that the program writing it is done, and keeps files it gave up on in
a `failed_uploads` subfolder, each in the subfolder it came from. Without the
right it uploads nothing: it logs
an error that names the folder and the file it is waiting on, and keeps trying
until it has the right. The files after that one wait their turn.

The guided setup the program runs on first start is
`mascope_file_agent.wizard.run_setup_wizard`, which takes the current settings
as a dict and returns the completed ones for
`mascope_file_agent.config.write_user_config`.

The package also installs a `mascope-file-agent` command. It is the entry
point the Windows program is built from, and outside that build it expects a
Mascope development checkout around it.

## Versions

The library is versioned by date (`2026.12.10`), like Mascope's other Python
packages. The Windows program reports the Mascope release it was built for
(`v1.17.0`).

## Licence

Apache-2.0.
