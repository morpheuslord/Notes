# Notes

A small bot that writes a random, mostly silly note into `NOTES.md` and pushes it to GitHub, five times a day, every day.

There's no AI involved. `notebot.py` fills templates like "Today I {verb} {tech} and felt {feeling}." with random words, and a cron job commits and pushes the result over SSH.

```
## 2026-12-05

- **09:00** · _Dev log_ — Today I high-fived cron and felt mildly concerned.
- **12:00** · _Breaking news_ — My left sock is now running on YAML. Nobody knows how.
- **15:00** · _Todo_ — Find out who keeps moving the fridge.
```

## How it works

| Piece | Job |
|---|---|
| `notebot.py` | Adds one random note to `NOTES.md`, under a heading for the day |
| `scripts/commit.sh` | Pulls, runs `notebot.py`, commits only `NOTES.md`, then pushes over SSH (with retries) |
| `scripts/install.sh` | Checks your setup and adds the cron job (default: 09:00, 12:00, 15:00, 18:00, 21:00) |

If a push fails, for example because you're offline, the commit stays on your machine and goes out with the next run.

## Install

You need `git`, `python3` (standard library only) and cron. On Fedora, cron comes from the `cronie` package:

```bash
sudo dnf install cronie
```

```bash
sudo systemctl enable --now crond
```

Clone over SSH and run the installer:

```bash
git clone git@github.com:<you>/Notes.git && cd Notes
```

```bash
scripts/install.sh
```

If the clone used an HTTPS GitHub URL, the installer switches `origin` to the SSH form for you.

### SSH key for cron

Cron jobs don't get your ssh-agent, so the key cron uses can't have a passphrase. The installer tests the connection the same way cron will, without the agent, and stops if that fails.

If your normal key has a passphrase, make a separate key just for this repo and add it on GitHub under **Repo → Settings → Deploy keys**, with write access:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/notebot -C notebot
```

```bash
scripts/install.sh --key ~/.ssh/notebot
```

The key path is saved in `.notebot.env`, which git ignores.

## Options

```bash
scripts/install.sh --hours 8,11,14,17,20 --minute 15   # pick your own times
```

```bash
scripts/install.sh --uninstall                         # remove the cron job
```

```bash
scripts/commit.sh                                      # write and push one note now
```

```bash
scripts/commit.sh --check                              # only test SSH access
```

Each run writes to `logs/notebot.log`.

`.notebot.env` can also set `NOTES_FILE` (default `NOTES.md`), `NOTES_REMOTE` (default `origin`), `NOTES_PUSH_RETRIES` (default 3) and `NOTES_RETRY_DELAY` in seconds (default 15).

To add your own nonsense, edit `NoteGenerator.WORDS` and `NoteGenerator.CATEGORIES` in `notebot.py`.

## Things to know

- Cron only runs while the machine is on. If it's off or asleep at 12:00, the 12:00 note doesn't happen that day.
- Only `NOTES.md` is ever committed. Anything else you're working on in the repo is left alone.
- Two runs never overlap. If one is still pushing when the next one starts, the second one skips.

## Tests

```bash
python3 -m unittest discover -s tests
```

The script tests use a local bare repo as "GitHub", a fake `ssh` and a fake `crontab`, so they never touch the network or your real crontab.
