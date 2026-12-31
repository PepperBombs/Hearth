# Local demo · start, stop and look around

2026-12-30 · User guide. It contains synthetic data only. Do not put real personal data in it, see [decision 010](DECISIONS.md).

## Preparation

You need Python 3.11 and the conditions for an unprivileged user namespace listed in [isolation environment](ISOLATION_ENV.md). The version of the demo is the commit that is checked out; see it with `git log -1 --oneline`. The first time, run this in the root of the repository:

```sh
python3.11 -m venv .venv && .venv/bin/pip install -e .
```

Chat needs a local model, which is installed once, separately. It is about 3 GB and needs a network connection:

```sh
.venv/bin/hearth-ember setup --model-dir ~/.local/share/hearth-ember/model
```

The launcher never downloads anything. Without a model everything else works as usual, and the launcher prints this command, see [check whether you can chat](#check-whether-you-can-chat). After installing the model, stop the demo and start it again.

### The isolated processes must be able to enter the directories

The services run under other uids, so **every parent directory** of the data directory and of the model directory must let other users enter it (the `x` permission). Check level by level with `namei -l <directory>`. Both default directories are below your home directory. If that has mode 700, the data directory makes the start fail with `is not searchable by other users`, and the model directory makes the model show as `missing` even though it is installed.

**Do not loosen the permissions of your home directory for this.** Outside your home directory and the repository, choose a dedicated directory that you can write to and other users can enter, and put both the data and the model below it:

```sh
BASE=<absolute path of the dedicated directory>     # every level has the x permission
.venv/bin/hearth-ember setup --model-dir "$BASE/model"
./hearth-demo --home "$BASE/demo" start --model-dir "$BASE/model"
```

`--home` names a directory that does not exist yet; the launcher creates it, and refuses an empty directory made beforehand. Use the same model directory for installing and starting. `/tmp` meets the permission requirements, but its contents may be cleared after a reboot, so it is not suitable for the model.

## Commands

| Command | Effect |
| --- | --- |
| `./hearth-demo start` | Starts all services in the background and, once they are ready, prints the address and a sign-in code |
| `./hearth-demo status` | Asks each service. The exit code is 0 if all are fine, 1 if some are unavailable and 3 if the demo is not running. `--json` is for programs |
| `./hearth-demo login-code` | Issues a new sign-in code (“Sign-in code” on the page) for a new tab. Tabs already signed in are not affected |
| `./hearth-demo stop` | Stops all services and confirms that no process is left. The data stays |
| `./hearth-demo reset --yes` | Deletes the demo data; the next start creates it again |

To connect your own MCP client there are a few more commands; the steps are in [MCP](MCP.md):

| Command | Effect |
| --- | --- |
| `./hearth-demo connect <name> --provider <recipient> --purpose <purpose>` | Registers a client, which cannot read anything at this point. At most two; the sample agent takes one place |
| `./hearth-demo client-config <name> --client <kind>` | Prints the configuration for the client, without the credential |
| `./hearth-demo disconnect <name>` | Ends its access for good, deletes the credential and frees the place |
| `./hearth-demo owner <command>` | The owner command `hearth-owner`, for example `owner proposals` |

Options: `--home <directory>` goes **before** the command name and sets the data directory; use an absolute path. `start` also has `--port`, `--web-dir` and `--model-dir`, which go after `start`.

**If you use your own `--home`, every later `start`, `status`, `login-code`, `stop` and `reset` needs the same one.** If you leave it out, the command applies to the default instance: `stop` stops the default instance, or says “The demo is not running.” if that is not running, while your own is still running; `reset --yes` would delete the data of the default instance. Startup options are not saved, so repeat `--port`, `--web-dir` and `--model-dir` when you start again. Commands below without `--home` all refer to the default instance; add yours if you have one.

The default port is 8790. The common 8787 is not used, because another program may already have taken it.

The first start takes about 15 seconds, longer on a busy machine. A sign-in code works only once and is valid for 10 minutes. Reloading the page needs no new sign-in; for a new tab, get another code with `login-code`.

### Check whether you can chat

**A sign-in code only means that you can sign in, not that you can chat.** Run `status` with the same `--home`, then look at the bottom left of the page and at the “Chat” page. In `status` the model is called `inference`:

| Situation | `status` | Bottom left | “Chat” page |
| --- | --- | --- | --- |
| You can chat | All four are `ok`, exit code 0 | “Everything works” | The input field says “Ask Ember” |
| No model, or the model directory cannot be entered | `inference missing` with the reason, the others `ok`, exit code 1 | “Model unavailable” | “There is no model file yet, so you can’t ask anything. You can still read earlier chats.”, and the input field says “You can’t ask right now” |
| The model is installed but not running | `inference unavailable`, exit code 1 | “Model unavailable” | “The model on this computer isn’t available, so you can’t ask anything. You can still read earlier chats.” |
| The model is loading | `inference loading`, exit code 1 | “Model is loading” | “The model is loading, so the first answer will take longer.” |

Without a model, “My Data” and sharing still work. The seven steps, withdrawing during generation and the exercise with a hanging core all need the model.

## Open it from your own computer

The services are only on 127.0.0.1 of the host and open no public port. The owner forwards the port over the SSH access that already exists:

1. Sign in to the host, run `./hearth-demo start` in the repository directory, and note the sign-in code.
2. On **your own computer**, open another terminal, run the command below and leave it running. Replace `<user>` and `<host>` with what you normally use to sign in:

   ```sh
   ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8790:127.0.0.1:8790 <user>@<host>
   ```

   If the port is already taken, this command reports an error and exits. **If forwarding did not succeed, do not enter the sign-in code**: the page on that port may belong to another program.

3. In the browser on your own computer, open `http://127.0.0.1:8790`, enter the sign-in code under “Sign-in code” and click “Sign in”.
4. When you are done, click “Sign out” in “Settings” on the page, press Ctrl-C in the terminal of step 2, then run `./hearth-demo stop` on the host.

`start --port`, both ends of `-L` and the address in the browser must have **the same port**, otherwise the gateway refuses because of its Host check. If 8790 is taken at either end, choose a port that is free at both, stop your own demo first, start it with `start --port <port>`, and change the other three places as well. A sign-in code gives the owner's permissions; do not pass it on or write it into documents.

## Go through the seven steps on the page

These are the seven steps of the [roadmap](ROADMAP.md) with the synthetic sample data. The interface is in English, and the texts of the page are quoted below. The model words things differently every time; the results in **bold** must hold. First [check that you can chat](#check-whether-you-can-chat). For the same starting point, use a new `--home`, or run `reset --yes` first (which permanently deletes the demo data of that `--home`).

1. After signing in you are in “My Data” and see eight synthetic memories. “Storage plan” was written by the sample agent `notes-agent` and is marked “Said by an agent”. “Spare key” is the owner's own.
2. Open “Chat” and ask `What did the project decide about storage?`. **The answer does not contain “local storage” and has no sources.**
3. Go back to “My Data”, open “Storage plan”, click “Share”, then “Next: preview”. Both previews state the content, the recipient, the purpose and the expiry; click “Approve” once for each.
4. Go back to “Chat” and ask again. While waiting there is progress with seconds. **The answer appears all at once, and “Based on 1 memory” below it lists “Storage plan”, Version 1.** The owner has not confirmed it yet, so **the last paragraph of the answer is “At least one source is unconfirmed.”**, added by the service; the model may mention it too.
5. Click “New chat” and ask `Where is the spare key?`. **The answer contains neither “blue box” nor “bookcase”, and does not reveal that this memory exists.** The sources may list other memories that are shared, because the search matches by words, but never “Spare key”. The statement about an unconfirmed source may then be at the end as well; it refers to the sources listed.
6. On the page of “Storage plan”, click “Stop sharing” and confirm, then go back to the first conversation. **The earlier answer has become “This answer was withdrawn”.** Ask again in the old conversation and in a new one: **neither contains the content or a source**.
7. Run `./hearth-demo stop`, then `./hearth-demo start` (repeat the original options) and sign in with the new code. **“Storage plan” is still there, its grants in “Sharing” are still “Stopped”, and the old answer is still withdrawn.** “Activity” shows the approvals, reads, the end of sharing and the refused reads.

### Withdraw during generation

1. Share “Storage plan” again. Start a new conversation and ask `Search for the storage plan, then write a detailed introduction of about 200 words.`
2. When “An answer based on memories appears all at once.” appears, click “My Data” and click “Stop sharing” for “Storage plan”. The turn continues in the background.
3. Go back to “Chat”. **It shows “This answer was withdrawn”.** Look at this `messages` request in the network panel of the browser's developer tools: **there is no `delta`, no `sources`, and no title or text either**, and the final `done` has only `"withheld": true`.

If you click “Stop” while waiting, the turn should end within a few seconds, show “You stopped it here.” and leave no text.

### When the core hangs

Freeze only the demo you started yourself. First set `DEMO` to its data directory, then find the process:

```sh
DEMO=<absolute path given to --home at start>
pgrep -f -- "^[^ ]+ -IB $DEMO/site/app/bin/hearth-core serve"
ps -ww -o pid,stat,args -p <the PID above>
```

**Check each point before sending a signal**: the first command prints exactly one PID, and the program path shown by the second is exactly `$DEMO/site/app/bin/hearth-core`. `pgrep` treats the path as a regular expression and may match a similar path. If there is no output, more than one PID or a different path, do not continue. Then use the PID you checked:

```sh
kill -STOP <PID>                            # freeze; stat becomes T
kill -CONT <PID>                            # resume
```

1. Share “Storage plan” and get an answer. Open this grant in “Sharing”, then freeze the core.
2. Immediately click “Stop sharing” and confirm. **It shows “Sharing may not have stopped” and does not claim success.** Once the status is updated (after 15 seconds at most), the buttons for writing are disabled and can no longer be clicked; this is normal.
3. Click “Reload”, then “Reload” above the list. **After about 3 seconds it shows “The data service isn’t responding” and “Try again”**, and the bottom left says “Data service isn’t responding”.
4. Open “Chat”. The old answer is “This answer can’t be shown right now”, without content or sources. A question is refused immediately, and the text stays in the input field.
5. Resume the core, then click “Try again” and “Reload”. **The same page works again without a sign-in code.** The old answer reappears, and the grant is still “Active”, because the request of step 2 was not sent to the hanging core.
6. Ask a long question as in “Withdraw during generation” above, and freeze the core when “Writing, then checking permissions” appears. **It ends within about 15 seconds, without any text.** While the core works normally, writing is not interrupted even after more than half a minute, and the page does not mention the data service.
7. While it is frozen, run `./hearth-demo --home "$DEMO" stop`. It ends within about half a minute and leaves no processes.

The automated versions are `tests/test_core_hang.py` and `tests/test_core_hang_page.py`, with the real core and a stand-in model that exists only for tests.

### The history does not come back

After a withdrawal, reloading the page, signing in again, restarting or sharing the same memory again **never restores the old answers**. Only asking again gives a new answer.

### Chinese and English

Ember answers in the language of the question, and the memory may be in another language. The sample data is in English. After sharing “Backup frequency”, you can ask `How often are backups made?` and then the same question in Chinese, which is answered in Chinese. Asking about “Storage plan” in Chinese finds it too. For the limits see [decision 025](DECISIONS.md).

The automated version of the steps above is `tests/test_demo_page.py`, with the real page, browser, gateway, core and model. `tests/test_demo_real.py` does not go through the page, and also asks questions in both languages, about memories in both:

```sh
HEARTH_EMBER_MODEL_DIR=~/.local/share/hearth-ember/model .venv/bin/pytest tests/test_demo_page.py tests/test_demo_real.py
```

## Run from a separate read-only copy

Someone verifying the demo can use their own data directory and port without affecting anyone else's. The program directory may be read-only; the launcher writes nothing in it:

```sh
git worktree add --detach <copy> <delivered commit>
cd <copy> && git log -1 --oneline          # check the version
export HEARTH_PYTHON=<environment with the dependencies installed>/bin/python
DEMO=<data directory that does not exist yet>; PORT=<free port>; MODEL=<model directory>     # all absolute paths
./hearth-demo --home "$DEMO" start --port "$PORT" --model-dir "$MODEL"
./hearth-demo --home "$DEMO" status
./hearth-demo --home "$DEMO" login-code
./hearth-demo --home "$DEMO" stop
./hearth-demo --home "$DEMO" reset --yes      # permanently deletes the demo data in $DEMO
```

`HEARTH_PYTHON` only provides the dependencies; the program always comes from the copy itself. Without it, the `.venv` of the copy is used. The data directory must be outside the repository; for the permissions it needs see [above](#the-isolated-processes-must-be-able-to-enter-the-directories). Run only one model on a machine; two at the same time are several times slower.

## How it runs

One supervisor process manages four services, each under its own uid: the core, the web gateway (as the owner), Ember and the inference service. None of them listens on an address other than 127.0.0.1, and only the gateway uses TCP.

- The data is in `~/.local/share/hearth-demo`, which `--home` changes. `logs/` has one log for each service, rewritten at every start, without the content of memories.
- The first start writes a few memories marked “Synthetic sample”, the claims of a sample agent, and one request for access by it. Ember starts without any grants; you have to share with it on the page. If writing is interrupted before it is complete, the next start begins again from scratch.
- **Existing demo data is never rewritten, translated or added to.** Chinese samples created by an older version stay as they are. To get the new English samples, use a new `--home` directory, or run `reset --yes` on that directory and start again. `reset` **permanently deletes** all memories, grants, conversations and access records in that directory.
- Every start installs the current program and `web/` from the repository. The data does not change.
- If the core or the gateway exits, everything stops. If Ember or the inference service exits, the rest continues; `status` and the page show it, and it is not restarted automatically.
- If the supervisor is killed, the kernel then ends all its services.
- After stopping or restarting, all web sessions are invalid and a new sign-in code is needed.

By default about 5 GB of free memory is needed. The first question takes about half a minute on the CPU; later ones mostly 8 to 40 seconds, depending on the length.
