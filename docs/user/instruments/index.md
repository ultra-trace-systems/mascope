# Instruments & acquisition

Operator-facing: connecting instruments, running acquisitions, and getting data
into Mascope.

## The File Agent

The File Agent is a small Windows program that runs on the instrument PC. It
watches a folder for new data files (for example Orbitrap `.raw` files) and
uploads them to your Mascope server automatically.

### Installing

1. Download the installer on the instrument PC. In the Mascope web app, open
   the **Home menu** (house icon, top-left), go to the **Settings** tab, and
   click **Download File Agent
   installer** under **API Access Tokens** (or download
   `Mascope-File-Agent-Setup.exe` from the latest [Mascope release on
   GitHub](https://github.com/ultra-trace-systems/mascope/releases/latest)).
2. Run the installer. It needs no administrator rights and offers a
   **Start the File Agent automatically when you sign in to Windows**
   checkbox — leave it enabled so the agent survives reboots.

   > The installer is code-signed, and Windows shows the publisher as
   > **Ultra Trace Systems Oy** — check that name before you run it.
   > Signing does not silence Windows SmartScreen on day one: a release
   > earns its reputation over weeks of downloads, so a fresh one may still
   > be called an unrecognized app. With the publisher name right, click
   > **More info** → **Run anyway**.

3. When the agent first starts, a guided setup runs in the console window.
   It asks for the **Mascope server address** (for example
   `mascope.example.com`) and whether to verify the server's TLS
   certificate (answer *no* only for a self-signed test server), then for
   the **folder to watch** for new data files (any folder on the PC — where
   the agent is installed does not matter), whether to **also watch its
   subfolders**, and the **file pattern** to upload (default `*.raw`).

4. Next it asks for the **instrument name** this machine watches, for
   example `Orbi-Lab2` (letters, digits and hyphens). The agent reports it
   when pairing and with every upload, so the server can file uploads under
   it. If the watched folder already holds files, the name the server files
   them under is offered as the default; setup looks at a sample of the
   newest files, at most two folders deep, and takes at most a few seconds
   whatever the size of the folder. The name is required: the server files
   this machine's uploads under it, and the agent refuses to start without
   one.

   A server that files uploads under the reported instrument name (any
   release from this one on) needs nothing more: the file names can stay
   exactly as the acquisition software writes them, and setup says so once
   it has paired. If a `filename_prefix` is configured, setup offers to
   remove it — that server has no use for it, and a prefix left from an
   earlier instrument name would have every upload stored under both.
   Against an older server, which reads the instrument off
   the start of each file name, setup then checks what those uploads would
   be filed under as things stand — taking any `filename_prefix` already
   configured into account — and offers to put `<instrument>_` in front of
   every uploaded name when the server could not read the current one. If
   the folder is still empty it asks for one example file name rather than
   guessing.

5. Finally the setup pairs the agent with your account:
   1. The agent shows a short pairing code, for example `BCD-234`.
   2. Log in to Mascope in your browser (*editor* role or higher), open
      the **Home menu** (house icon, top-left) **Settings** tab, and under
      **API Access Tokens** click **Pair an agent**.
   3. Enter the code and click **Continue**. If your account has two-factor
      authentication and you have not entered a code from your authenticator app
      recently, Mascope asks for one first. The dialog then shows the request
      in two parts:
      - **Reported by the machine itself**: the machine name, the instrument
        and the agent version. Whoever started the pairing chose these, so
        they are only a claim.
      - **Seen by the server**: the address the request came from and when it
        was made, in your browser's time zone and as how long ago. The
        requesting machine cannot choose these. One the server could not
        record reads "unknown".
   4. Check before you approve: the machine named is the one in front of you,
      it started pairing when you saw the code appear, and the address is one
      your instrument PCs use. If anything does not fit, click **Cancel** and
      start the pairing again on the instrument PC. If it all fits, click
      **Approve**: the agent picks up its access token automatically within a
      few seconds.

The setup checks the server connection and the token immediately, so a typo
is caught before any data acquisition depends on it. After setup completes,
the agent starts watching the folder right away.

Each paired machine gets its own token, so pairing a new instrument PC
never disconnects an existing one. The token is **short-lived and the agent
renews it automatically** in the background — you never copy or paste one,
and there is nothing to rotate by hand. If an instrument PC is left off for
long enough that its token lapses, just start the agent: it checks with the
server as it starts, and offers to pair again when the credential is no
longer accepted. It makes the same offer if a credential is refused while it
is running.

**Pair an agent** is for the agents on instrument PCs. An AI agent working
with your data through the SDK does not pair: it uses a personal **AI Agent**
token, generated in the same settings tab as a notebook's
([Generate an API token](../sdk/getting-started.md#generate-an-api-token)).

Under **Paired machines** (Home menu → Settings → API Access Tokens) each
machine shows the instrument its agent reports watching and the agent release
it last connected with, next to when it was last seen — so an upgrade across
several instrument PCs can be followed from the web app. A machine paired by an
older agent shows neither until it runs one that reports them. Both follow
what the agent reports now, so changing `instrument` in a machine's
configuration and restarting it updates the list on its next upload. A machine
whose instrument control program runs the File Agent inside itself is listed
as an *Instrument Agent* rather than a *File Agent*; it pairs, renews its token
and uploads in the same way.

Setup also asks whether to **verify the server's TLS certificate**. Leave
this on for a normal Mascope server; answer No only for a self-signed or
development server (recorded as `verify_tls` in the configuration).

Leave the console window open while acquiring — closing it stops the agent
until the next sign-in (or until you start it again from the Start Menu).
Files that arrive while the agent is stopped are uploaded when it starts
again, within the bounds in
[Files that arrive while the agent is stopped](#files-that-arrive-while-the-agent-is-stopped).

### Changing the configuration

All settings live in one file on the instrument PC:

```
%APPDATA%\Mascope\FileAgent\config.toml
```

| Setting           | Meaning                                                            |
| ----------------- | ------------------------------------------------------------------ |
| `host`            | Mascope server address, e.g. `mascope.example.com`                 |
| `access_token`    | Device token (filled by pairing, renewed automatically)            |
| `paired_as`       | The service the token was paired as, e.g. `file-agent` (written with the token; do not edit it, the token is accepted under that name only) |
| `source`          | Full path of the folder watched for new data files                 |
| `recursive`       | `true` to also watch subfolders of `source` (default `false`)      |
| `verify_tls`      | `true` to verify the server's TLS certificate (default `true`)     |
| `timezone`        | IANA timezone of this machine, e.g. `Europe/Helsinki` (auto-detected when empty) |
| `instrument`      | Name of the instrument this machine watches, e.g. `Orbi-Lab2` (letters, digits and hyphens); reported when pairing and with each upload. The agent refuses to start on a name the server would not accept |
| `mask`            | Pattern of the files to upload, e.g. `*.raw`                       |
| `timeout`         | Seconds a file must be idle before it is uploaded                  |
| `filename_prefix` | Optional prefix added to the filename on upload                    |
| `filename_suffix` | Optional suffix added to the filename on upload (before extension) |
| `catch_up_days`   | At start, upload the files that arrived while the agent was stopped if they are at most this many days old (default `7`; `0` turns this off) |
| `catch_up_files`  | At start, upload at most this many of those files, the newest (default `1000`; `0` turns this off) |

Restart the agent after editing the file (close its console window, then
start it again from the Start Menu). Alternatively, run the guided setup
again — it walks through all the settings above, offering the current
values as defaults — by starting the agent with the `--setup` flag:

```
%LocalAppData%\Programs\Mascope File Agent\Mascope-File-Agent.exe --setup
```

!!! tip "When acquisition times look shifted by an hour"

    Raw files record the acquisition time in this machine's local time, so the
    agent reports its timezone with every upload and the server converts from
    it. Detection reads the Windows setting, which names a *group* of zones
    rather than a city — a machine in Helsinki can resolve to another city in
    the same group, and the two can disagree about historical daylight-saving
    changes. If timestamps look wrong, set the zone exactly:

    ```toml
    [file-agent]
    timezone = 'Europe/Helsinki'
    ```

    The agent logs the zone it reports at startup, so the console shows which
    one is in use.

### Stopping or disabling the agent

- **Stop until the next sign-in**: close the agent's console window.
- **Stop starting automatically**: open Task Manager → **Startup apps**,
  right-click **Mascope File Agent** and choose **Disable** (enable it
  again the same way). This keeps the agent installed and configured; you
  can still start it manually from the Start Menu.
- **Remove it completely**: uninstall via Windows **Settings → Apps**.
  Your configuration is kept, so reinstalling later picks up where you
  left off.

### Files that arrive while the agent is stopped

The agent sees a new file when it arrives, so it cannot see the files
written while it is not running: through a reboot of the instrument PC, an
upgrade, a closed console window or a crash. It catches up on them when it
starts again:

1. It checks this machine's credential with the server. A machine that has
   to be paired again catches up only once it is paired.
2. It uploads every file it had not finished with when it stopped: files
   waiting their turn, waiting for the server, or being uploaded.
3. It looks through the watched folder, and its subfolders when
   `recursive` is on, for files that match `mask` and that it has not
   uploaded. It takes those at most `catch_up_days` old, at most
   `catch_up_files` of them, the newest, and uploads them oldest first.

The log says what it found:

```
Catch-up at start: queued 3 files to upload: 0 the agent had not finished with when it stopped, and 3 that arrived in the watched folder while it was stopped.
```

To tell what it uploaded, the agent keeps a record beside its configuration,
`%APPDATA%\Mascope\FileAgent\state.json`: each file's path, size and
modification time when it was uploaded. A file set aside in `failed_uploads`
is not sent again at a start; put it back in the watched folder to retry it.
Entries older than `catch_up_days` are dropped, so the record stays small.

- More files than `catch_up_files` allows: the newest are uploaded, and a
  warning says how many were left. Raise the setting and restart the agent,
  or upload the rest in Raw files.
- The look takes at most 10 seconds, so a network share with years of files
  does not hold up the start. A warning says when it stopped early. The
  files it did not reach are not uploaded: upload them in Raw files, or move
  them out of the watched folder and back in.
- Without `state.json` the agent does not know what it uploaded before.
  That is the case on a new PC, with `state.json` deleted, and at the first
  start after upgrading to the version that brought the catch-up in, since
  older versions kept no record. That start records the files its look
  finds as there already, all of them, and sends none. From the next start
  on, the catch-up works as above. So files written while the agent was
  stopped before that start are not uploaded: upload them in Raw files.
  The log says how many files it recorded (below). A machine that has to be
  paired again records the folder at the start after it is paired. If that
  first look stops after 10 seconds, the files it did not reach are not
  recorded, and a later start may send them.
- A damaged `state.json` is not treated as a missing one. The agent starts
  with an empty record and a warning, and sends the files in the look: up to
  `catch_up_files` from the last `catch_up_days`. The server keeps the copy
  it already has of each, and reports each file it refuses as a failed
  upload. A damaged file never keeps the agent from starting.
- A reinstall keeps `state.json`, as it keeps the configuration.
- Setting `catch_up_days` to `0` empties the record of uploads. Turning it
  back on later sends the files of the last `catch_up_days` again, as a
  damaged record does. On a PC where the catch-up never ran, the first start
  with it on records the folder instead.
- A file overwritten in place while the agent runs is not uploaded again:
  the agent sees new files only.

A start without `state.json` logs what it recorded:

```
Catch-up at start: queued 0 files the agent had not finished with when it stopped. The agent has no record yet of what it uploaded before, so the 12 files in the watched folder from the last 7 days were recorded as there already and not sent; upload any of them that the server lacks in Raw files. From the next start on, files that arrive while the agent is stopped are uploaded.
```

### Upgrading

Download and run the newest installer — it replaces the previous version in
place and your settings are kept. Installs made with older agent versions
(before the installer existed) are migrated automatically on first start.
The agent prints its version when it starts, and uninstalling (Windows
**Settings → Apps**) never removes your configuration.

### Licences

The agent is open-source software under the Apache License 2.0, and is built
from other open-source packages. The installer puts their licences beside the
program, in `%LocalAppData%\Programs\Mascope File Agent`: `LICENSE.txt` and
`NOTICE.txt` are Mascope's own, and `THIRD_PARTY_NOTICES.txt` holds the licence
of each package inside the program, and of the Python interpreter it runs on
with the libraries built into that.

### What became of each file

After each upload the agent asks the server, at a widening interval, how far
processing got, and writes a line to its window and its log for each stage it
sees the file at - a stage the file passes through between two questions is
not seen:

```
ambient_2026.09.03.raw: converted
ambient_2026.09.03.raw: bound to its ionization modes. Bound by file-name token to 'Bromide' (-).
ambient_2026.09.03.raw: processed. Matched 1 sample.
```

A file that failed to process is an error line. A file that waits for a
chemistry, or whose m/z calibration failed, is a warning line that says why.
The agent follows each file for up to three hours, and says so if the server
still has no record of it by then: converting it may have failed. If the
server has not answered for a while by then, the line says for how long, and
what the server said of the file before that. The agent asks only about its
own uploads, so another agent's file of the same name is not taken for one
of them. A server too old to report processing is not asked. Stopping the
agent says how many files it was still following, and names a file whose
upload finished as it stopped; their outcome shows in Raw files.

### Acquisition records

A program that controls the instrument can leave a record beside each
file it acquires, saying which step of which run the file belongs to
and under which chemistry it was measured. The record is a small file
named after the data file, `run_0042.raw.mascope.json` beside
`run_0042.raw`; what it holds, and the rules a program writing one
follows, are on [Acquisition records](acquisition-records.md). The agent
sends it with the file's upload, and never uploads, changes or deletes
the record itself. Nothing has to be configured: an agent that finds a
record sends it, and one that finds none uploads the file as before.

```
run_0042.raw: its acquisition record went with it.
```

The server keeps the record with the file. Where the record names the file's
chemistry, the file is bound to the ionization mode that has that token,
before the server looks for a token in the file's name, and Raw files says
so, while the file is processed and once it is: "Matched 1 sample. Bound to
'Nitrate' (-) by its acquisition record." The agent's line for the processed
file says the same. A record that names a
token no mode has does not hold the file up: it is bound by its name as
before, or waits for a chemistry. Either way its status in Raw files says
what the record named, and goes on saying it once the file is processed, so
a record and a file name that disagree do not go unnoticed. Once an
ionization mode has the token, select the files that waited in Raw files and
re-process them: they are bound by their records then. A chemistry somebody
chose for a file by hand is kept, whatever the file's record and its name
say, until somebody chooses again. So choosing by hand is how a record that
names the wrong chemistry is overruled, and Raw files goes on saying that
somebody chose: "Matched 1 sample. Bound to 'Nitrate' (-) as chosen by
hand." To have such a file bound by its record after all, choose the
chemistry its record names. Re-processing takes the *admin* role on the
instrument. With the *editor* role, right-click a file and choose its
chemistry instead.

A record never keeps a file from being uploaded:

- A record the agent cannot use - damaged, too large, or written for
  another file - is left where it is, a warning line says why, and the
  file is uploaded without it.
- A server too old to keep records is sent none. The agent says so
  once, for the first file that had one, and starts sending them
  within the hour once the server has been updated.
- A file set aside in `failed_uploads` has its record copied with it.
  Put both back in the watched folder to upload them together.

To a server that keeps records the agent also sends each file's
SHA-256, so that the copy on the server can be told to be the file the
instrument wrote.

### Troubleshooting uploads

- Logs are written to `%APPDATA%\Mascope\FileAgent\logs\prod\`.
- *The server cannot be reached*: during an internet or server outage the
  agent keeps every file and keeps trying, for as long as the outage lasts.
  It waits 30 seconds after the first failed try, then twice as long each
  time, up to 5 minutes between tries. Each file is uploaded once the server
  answers again, at most 5 minutes after the outage ends. Nothing is set
  aside and you have nothing to copy back. The log has one warning per file,
  *"the server cannot be reached"*, when it starts to wait, and one line,
  *"got through to the server"*, when it is uploaded. The same holds when the
  server, or a proxy in front of it, answers that it is unavailable, busy,
  out of disk space or limiting requests (HTTP 408, 425, 429, 502, 503, 504
  or 507), and when a CDN or tunnel in front of it answers that the server
  is down or unreachable (HTTP 520, 521, 522, 523, 524 or 530). Stopping
  the agent ends the wait at once. A file still waiting then stays in the
  watched folder, the log says it was not uploaded, and the agent uploads
  it when it starts again.
- If an upload keeps failing for another reason, the file is copied to a
  `failed_uploads` subfolder inside the watched folder. That is a server
  error on the file (HTTP 500), tried 10 times 30 seconds apart, or a refusal
  (below), not tried again. After fixing the cause, copy the file back into
  the watched folder to retry. The `failed_uploads` folder itself is never
  watched, even with `recursive` enabled.
- *"The watched folder could not be opened"*: the agent stopped at its
  start, because Windows did not open the watched folder within the two
  seconds the folder watcher waits. Check that the account the agent runs
  as may open and read the folder: sign in as that account and open it in
  Explorer. For a folder on a network share, check that the share is
  reachable from the instrument PC and answers quickly. Then start the
  agent again. The message is in the agent log, and the agent's window
  stays open on it until you press Enter.
- *"The watched folder does not exist"*: the agent stopped at its start,
  because the folder `source` names in `config.toml` is not there. Check
  the path, and for a network share that it is connected. Then update
  `source`, or start the agent with `--setup` to run the guided setup
  again. This message shows in the agent's window, which stays open on it
  until you press Enter. It is not written to the agent log.
- *"Failed to get instrument type"* or *"Invalid instrument name"*: the
  server could not tell which instrument the file belongs to. A current
  server files each upload under the instrument named in the agent's
  configuration, so set `instrument` (or run `--setup`) and the file names
  can be anything. An older server takes the instrument from the start of
  the name, up to the first underscore — `Orbion_2026.05.03…` is instrument
  `Orbion` — and needs it to contain `orbi` or `tof`; either name the files
  that way in the acquisition software, or set `filename_prefix` in the
  configuration to add it, including the underscore
  (`filename_prefix = 'Orbion_'`), which the guided setup offers to do for
  you. The agent does not retry these: the server has understood the name
  and refused it, so the file is set aside in `failed_uploads` immediately.
- *The upload succeeded but the file has no samples*: the file arrived, but
  it could not be processed; the agent's own line about it says why. Most often its name matches no ionization mode
  token (see [Import data files](../guides/import-files.md#prerequisites)),
  and it waits in Raw files as *Needs a chemistry* until someone
  [chooses its chemistry](../guides/import-files.md#choose-the-chemistry-of-a-file-that-needs-one).
  Otherwise processing failed, and the file's status in Raw files says why.
  Either way it is shown as it happens to anyone viewing that instrument's
  raw files and, for a paired agent, to the person who approved its pairing.
  It is also kept, until they mark it read, for that person and for the
  owners of the instrument's acquisition workspace: they find it under
  **Needs attention** in the notifications pane of the home menu, even when
  they were not signed in at the time. Fix the cause, then re-process the
  file (see
  [Import data files → Troubleshooting](../guides/import-files.md#troubleshooting)).
- *"The server rejected the access token"* or *"This agent credential has
  expired"*: the machine's token has lapsed or its device was revoked.
  Answer the prompt the agent shows in its window, or close it and start
  the agent again — it offers to pair on start. Pairing a machine never
  affects the others. (The agent renews its token on its own while it
  is running, so this only happens after a long offline period or a
  deliberate revocation.)
- *Uploads fail with HTTP 404*: the configured `host` is answering but is
  not the Mascope API. In a production deployment, use the normal Mascope
  web app address. In a development setup, use the backend address (e.g.
  `http://localhost:8090`) — the frontend dev server (port 5173) cannot
  receive uploads.
- The agent uploads files of any size in resumable chunks, so a network
  drop mid-file costs at most one chunk. Agent versions older than the
  device-pairing release instead upload each file in a single request
  capped at 100 MB - larger files
  are rejected, logged and copied to `failed_uploads`. Download the
  newest installer to remove the limit.

## After files arrive

Files uploaded by the File Agent land in the instrument's
`Acquisitions <instrument>` workspace and show up in the **Raw files** tab, exactly
like files uploaded by hand. From there they are the same as any other raw file:
Mascope processes them automatically into acquisition batches, which you **copy**
into your own workspace. The
[Import data files](../guides/import-files.md#build-your-batch-from-the-acquisition-samples)
guide covers this, and its [prerequisites](../guides/import-files.md#prerequisites)
(filename rules and ionization modes) apply to File Agent uploads too.

<!-- TODO Phase 3. Outline:
- Acquisition workflow specifics (Orbitrap, TOF)
Cross-reference the developer agent docs in docs/dev/.
-->
