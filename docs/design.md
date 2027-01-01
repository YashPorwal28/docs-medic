# Design

Docs Medic answers one question for a maintainer: does the setup guide still work for someone who has nothing installed? If not, it finds the step that breaks, says why, and proposes a documentation change that has been tested by running the whole guide again.

## Services

```mermaid
flowchart LR
  browser --> web[web :3102]
  web --> api[api :8102<br/>LangGraph]
  api --> pg[(Postgres)]
  api -- MCP --> tools[tools]
  tools --> pg
  tools --> runner[runner<br/>Docker socket]
  runner --> sandbox[sandbox<br/>one per run]
  sandbox -- CONNECT --> egress[egress proxy]
  egress --> registries[PyPI, npm]
```

The runner is the only service that can reach the Docker API, because access to that socket is equivalent to root on the host. Its own API is small: create, upload, exec, read, list, delete. A caller cannot choose the image, mounts, environment, user or limits. It has no published port and no internet access, and only `tools` shares a network with it.

`tools` is an MCP server. The graph uses it for everything it does in a sandbox. The model is offered four of its tools (run a command, read a file, list files, search the docs); creating and destroying sandboxes is not offered, and the sandbox id is filled in by code.

## A run

1. **Fetch.** A GitHub URL is resolved to a commit and downloaded as an archive, with limits on size and file count. No `git`, submodules or LFS.
2. **Plan.** `guide.py` turns the Markdown into ordered steps, each with its file and lines. A model may mark a step as optional or as an alternative. It cannot add or rewrite a command, so text in a README cannot get a new command into the plan.
3. **Execute.** Steps run one at a time in a new sandbox. Directory and exported variables carry over. A step fails on a non-zero exit, a timeout, or when output the guide promises is missing.
4. **Diagnose.** The model gets the guide, compressed output and the four tools. Every quote it gives as evidence must be found in the output or in the named file and be specific enough to mean something; the check is done in code. One retry on the stronger model, then the answer is "unsure". Both attempts share six tool calls.
5. **Repair.** The model proposes text replacements in existing documentation files. `docs_policy.py` applies them and refuses large changes, `sudo`, downloads that are then run, and hosts the repository never mentioned.
6. **Verify.** No model is involved. The patched guide is parsed again and run from the start in another sandbox.
7. **Approve.** The run waits for a person, across restarts if needed. Approval produces a patch and PR text. Nothing is sent to GitHub.

## What stops a fix from cheating

A guide with its failing step deleted passes. So a passing rerun is necessary but not enough: `integrity.py` compares the original steps with the patched ones and refuses the "verified" label when a step was removed, silenced, sent to the background, replaced with something trivial, or lost its expected output. An optional goal check, given by the user, is frozen before the repair and run at the end.

This is a list of known tricks, not a proof. It only warns when a test command is swapped for a different real command, or when the path in a `curl` changes, because honest fixes do that too. The warnings are shown next to the approve button.

It also errs the other way. A repair that sets a variable such as `SKIP_ENV_VALIDATION=1` is refused even when that is the right advice, because the same line with another name would skip the failing test.

## Sandbox

Non-root user, no capabilities, no-new-privileges, read-only root, size-limited tmpfs, no mounts, 1 GB memory, 1 CPU, 256 processes, capped output and time. The seccomp profile is Docker's newer default, which also blocks `AF_ALG` sockets. The main process runs as a different user from the guide's commands: in an earlier version a step could pause it and outlive the time limit.

The network is off unless a step, or a Makefile or script it runs, uses a package manager. Then the sandbox gets its own internal network whose only other member is the proxy. The bridge uses Docker's isolated gateway mode, which needs Engine 28: without it, the sandbox could connect to services on the Docker host through the bridge address. The proxy allows CONNECT to three registry hosts, checks that the address it resolved is public, connects to that address, and requires the TLS server name to match.

Limits of this:

- Containers share a kernel. A kernel bug can break out. For hostile input at scale, use gVisor or a microVM.
- A package registry accepts uploads, so code in the sandbox could publish data there. It has nothing secret to publish.
- The proxy does not see inside TLS, so it cannot check the HTTP host.
- A hostile repository can fake its own success. It only fools its own maintainer.

## Choices

- **Plain SQL and psycopg, no ORM.** Seven tables, and the LangGraph checkpointer uses the same driver.
- **SSE by polling the event table** every half second. It survives reconnects through `Last-Event-ID` and needs no extra moving part. Output appears when a step ends, not line by line.
- **Full-text search first.** Embeddings are added when a key is set, and merged by rank.
- **No LLM judge.** Every benchmark metric is computed from commands, exit codes and text comparison. A repair counts only after the grader has rerun the patched guide itself and run a check the system never saw.
- **A run that was executing when the API stopped is marked failed.** Its sandbox is gone, so there is nothing to resume.
- **Expected output is compared as text.** Times, versions, temporary paths and `<placeholders>` may differ. A commit hash printed in the guide may not, so that guide gets a false alarm; treating every hash as variable would let a wrong checksum pass.
- **Archives keep no file modes.** Files with a shebang are made executable, so a guide that forgets `chmod +x` is not caught.
