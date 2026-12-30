# Releasing MomoBot to the OVH server, and the test copy

Production runs on one OVH server under `/opt/momobot`. This folder holds the release tool for it and a separate test
copy on the same server. Everything is driven from the operator's computer with `momo_release.py`.

```sh
./momo_release.py test COMMIT               # build, send, run on the test copy with every check
./momo_release.py live COMMIT --plan        # put it beside the running app, check everything, stop there
./momo_release.py live COMMIT --yes-live    # release. Main only, and only what passed on the test copy
./momo_release.py back live --yes-live      # return to the build that ran before
./momo_release.py state                     # what runs where
```

## What a release does

`server/release.sh` runs the same steps for the test copy and for live, so every test is a rehearsal.

1. Builds on a build machine from `git archive`, so only committed files can ship. Never on the server.
2. Checks the images on the server are exactly the ones that were built.
3. Refuses if: the running build is not healthy, a backup or release is running, disk is short, someone is mid-chat for
   ten minutes, or `MAINTENANCE` exists. Live also refuses anything that is not on main, has not passed on the test copy
   with the same images in the last 14 days, or changes a file that live covers with its own copy (`/opt/momobot/code`).
4. Takes a backup.
5. Stops the app, copies the stopped database if the new build changes its format, switches, starts.
6. Checks the new build (`server/check.py`): the right images, health, sign-in page, scripts, private pages closed to
   strangers, people and workspaces all present, database format, practice switches unchanged, no workspace able to act
   without approval, page speed, and that nothing restarts afterwards. The test copy adds signed-in checks as an owner
   and a customer, including one chat.
7. If anything fails, it returns to the old build by itself and checks that too. If the new build had changed the database
   format, the copy from step 5 goes back and the failed database is kept in `failed-release/`.

Exit codes: 0 done, 1 refused and nothing changed, 3 the new build failed and the old one is back, 4 the return failed too
and a person is needed. The switch runs as its own service on the server, so a dropped connection does not interrupt it.

Nothing is ever deleted: old images, source trees (`src.<commit>`), backups and failed databases stay. Watch the disk.

### Limits worth knowing

- Going back across a database change is refused, because it would lose newer data. The saved copy is in
  `/opt/momobot/pre-release/` and a person decides.
- When a build with a database change fails its checks, anything written during those few minutes is only in the failed
  database that was kept aside.
- Live uses its own skills folder (`/opt/momobot/data/skills`), so new files under `skills/` do not ship with a build. The
  tool prints a note for each one.
- The first live release replaces `/opt/momobot/ops/stack.sh`. The old one named a single build. The new one runs the
  build in `.release` and asks the app to stop before stopping its container, which takes seconds, not 90. The old file is
  kept as `stack.sh.before-release-tool`.

## The test copy

A second MomoBot with made-up data at `/opt/momobot-test`. First install: `./momo_release.py setup COMMIT` with the commit
live runs, then `./momo_release.py people`. Open it with `./momo_release.py door`, which serves it at
http://127.0.0.1:2036 on your computer until Ctrl-C.

| It shares with production | It does not share |
| --- | --- |
| The server, its disk and its kernel | Container engine, Linux user, network, folder, database, settings, keys |

- Its container engine belongs to `momotest`, an ordinary user with no login. Production's engine is root on the whole
  server, and MomoBot needs an engine to start a container per customer chat, so sharing one was not an option.
- That engine has no network driver. Nothing in it can reach production, the server or the internet. The only way in is
  a unix socket over ssh.
- `momobot-test.slice` caps everything together: 2.6 GB of memory, no swap, one and a half CPUs, lowest disk priority.
  If the server runs short, the test copy is stopped first.
- Practice mode is on for Buffer, Google Business, email, Cloudflare, WordPress and both ads services, and there is no key
  behind any of them.
- Without an AI attached, answers start with `PRACTICE REPLY`. `door --ai PORT` attaches an OpenAI-style server that
  listens on your computer.

**A pass here is not proof for production.** No web search, website reading, Slack, Google sign-in, connected accounts, custom
skills, extensions or real data exist here, and only one customer chat container runs at a time.

## Files

| File | Runs on | Role |
| --- | --- | --- |
| `momo_release.py` | operator's computer | The commands above |
| `server/build.sh` | build machine | Builds both images with a capped builder |
| `server/release.sh`, `server/check.py` | server | The switch, the return, and every check |
| `server/live-stack.sh` | server | Production's start and stop script |
| `test-copy/` | server | Installer, services, limits, settings, made-up people and signed-in checks |

Tests: `backend/tests/test_momentum_ovh_release.py`. The switch tests need Linux.
