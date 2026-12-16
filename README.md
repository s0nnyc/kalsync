# kalsync

A small local tool that keeps several client calendars from double-booking you.
Every 30 minutes it reads when you are busy for each client and writes a **"[X] Busy"** block
into every other client's calendar. It needs no API or OAuth access from any calendar provider,
so it works the same with Outlook, Google, Zimbra, Roundcube or anything else.

I built it for my own freelance work. Each client had its own corporate calendar, and none of them
allowed API connections or external calendar apps. kalsync is the simpler successor to
[Calendar Hub](https://github.com/s0nnyc/calendar-hub): instead of collecting full calendars into one
central view, it shares only the minimum each client needs to see.

- **Only times leave a calendar.** No titles, attendees or notes are ever copied: just start, end and "Busy".
- **Runs on a normal laptop.** Windows 10/11 (Task Scheduler) is the main platform; Linux (systemd) works too.
- **Warns about conflicts.** A desktop notification appears when two clients book the same time.

> The command-line messages and configuration comments are in Slovak.

## How it works

```
 client A ──read──┐                        ┌──invite "[B] Busy"──▶ calendar A
                  ├──▶ core (times only) ──┤
 client B ──read──┘                        └──invite "[A] Busy"──▶ calendar B
```

**Reading** (choose per client, whatever that client allows):

| type | source | note |
| --- | --- | --- |
| `outlook_com` | classic Outlook on Windows | reads free/busy straight from the app; the new Outlook is not supported |
| `ics_url` | a published calendar link (.ics) | ideally "availability only", with the client's consent |
| `ics_file` | a folder with .ics exports | export from any client; the newest file is used |
| `mail_dir` | downloaded mail (.eml or Maildir) | reads meeting invitations; misses meetings created without one |

**Writing**:

| type | target | note |
| --- | --- | --- |
| `email_invite` | a calendar invite to your address at the client | every calendar system accepts it; updates and cancellations carry over |
| `ics_file` | an .ics file on the laptop | for manual import when e-mail is not wanted |

Invites are sent from **your own mailbox** (for example `blocks@yourdomain.example`), never from a client's.

## Design decisions

- **Fail safe.** If a source cannot be read, nothing is cancelled anywhere, so valid blocks never disappear by mistake.
- **No echo loops.** kalsync recognises its own blocks by UID and by exact time, so they are not copied back and forth.
- **No passwords in files.** The SMTP password is stored in Windows Credential Manager or the Linux keyring.
- **One run at a time.** A lock prevents overlapping runs.
- **Easy to extend.** A new source is one function in `readers.py`; a new target is one class in `writers.py`.

## Install on Windows

Requires Python 3.10 or newer (tick "Add python.exe to PATH" during installation). No admin rights needed.

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1
```

This creates an environment in `%LOCALAPPDATA%\kalsync`, a configuration in `%APPDATA%\kalsync\config.toml`
and a disabled **kalsync** task in Task Scheduler (every 30 minutes and at log-on). Then, in a new PowerShell window:

```powershell
notepad $env:APPDATA\kalsync\config.toml   # SMTP, sources, addresses
kalsync set-password                        # sender mailbox password -> Credential Manager
kalsync outlook-accounts                    # exact account names, if reading from classic Outlook
kalsync check                               # what the tool sees; writes nothing
kalsync test-mail you@client-a.example --cancel
kalsync run --dry-run $env:TEMP\kalsync-test
Enable-ScheduledTask -TaskName kalsync
```

Uninstall: `powershell -ExecutionPolicy Bypass -File .\windows\uninstall.ps1`.

## Install on Linux

```bash
./linux/install.sh
kalsync set-password
kalsync check
systemctl --user enable --now kalsync.timer
```

## Try it without any setup

```bash
python -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/kalsync -c examples/demo.toml check
.venv/bin/kalsync -c examples/demo.toml run     # blocks end up in examples/vystup/
.venv/bin/pytest -q
```

The tests run on Windows and Linux with Python 3.10 and 3.13 in GitHub Actions.

## Before using it with real mailboxes

- **Tentative invites.** Many systems add an external invite as *tentative*. Accept the invites once,
  or add a rule that accepts invites from your sender address automatically.
- **Spam filters.** Add the sender address to trusted senders in each client mailbox.
- **Client rules.** kalsync never connects to client servers. It reads only what is already on your laptop or
  what a client has published, and sends only a time and the word "Busy". It is still good practice to confirm
  a published calendar link and recurring external invites with the client.

## Structure

```
kalsync/readers.py   reading sources (ics_url, ics_file, mail_dir) -> time intervals only
kalsync/outlook.py   reading from classic Outlook on Windows (outlook_com)
kalsync/core.py      merging intervals and the difference against the last run (new / cancelled)
kalsync/writers.py   writing (email_invite, ics_file)
kalsync/state.py     memory of written blocks (state.json)
kalsync/platform.py  run lock and notifications (Windows / Linux / macOS)
kalsync/cli.py       commands: run, check, status, set-password, test-mail, outlook-accounts
windows/, linux/     installers (Task Scheduler, systemd timer)
```

## License

MIT, see [LICENSE](LICENSE).
