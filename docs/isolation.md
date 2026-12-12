# Isolation: what protects whom

When work runs on someone else's PC, two different people need protecting:

- **the PC's owner**, from the job: a job must not be able to touch their files, programs or network;
- **the person who sent the job**, from the PC's owner: their data passes through hardware someone else controls.

A sandbox solves the first. **No sandbox solves the second.** Whoever controls a computer can, with enough
effort, see what runs on it: memory, the screen of a debugger, the GPU. Only special "confidential computing"
hardware (AMD SEV-SNP, Intel TDX, NVIDIA H100 confidential mode) changes that, and ordinary home PCs don't have it.
So we never say "no one can see it". We say what is true: **isolated in a sandbox, not stored on the volunteer's PC.**

## The two isolation levels

Each PC reports one, worked out from its Docker setup (`docker info`). Nothing is assumed; without evidence the
answer is the weaker one. It shows on the **Computers** page.

| Level | What it is | Typical PCs |
| --- | --- | --- |
| **VM sandbox** (`vm`) | The job's container runs inside a virtual machine, or under gVisor, a sandbox kernel that stands in for the real one. Code in the job only ever talks to that VM or sandbox kernel, never to the owner's own operating system. | Windows with Docker Desktop (WSL2 or Hyper-V), any Mac with Docker Desktop/OrbStack/Colima, Linux with gVisor (`runsc`) or Kata Containers installed. |
| **Container** (`container`) | A normal Docker container. It's separated from the rest of the PC by the operating system, but it shares the owner's kernel: a kernel bug could let a job out. | Linux with plain Docker, Docker inside a WSL2 distribution. |

Every job container also gets: no network, a read-only system, no admin rights, CPU/memory/process limits,
only its own two empty folders, and only images the PC's owner allows.

## What each level protects, and what it doesn't

**VM sandbox**
- ✅ The owner's files, programs, accounts and network are out of the job's reach, even through most kernel bugs.
- ✅ The job can't see the owner's other programs or other jobs.
- ❌ It does **not** hide the job from the owner. Inputs, code and results are inside a VM on the owner's
  hardware, and the owner could inspect it.
- ❌ It's not perfect: VM escapes are rare but exist. That's why the other limits (no network, read-only, no
  rights) apply as well.

**Container**
- ✅ The same limits as above, enforced by the operating system.
- ❌ It shares the owner's kernel, so it's a thinner wall for the owner than a VM.
- ❌ Like the VM sandbox, it does not hide the job from the owner.

## Which work goes where

| Work | Trusted PCs, or your own PC | Volunteers' PCs |
| --- | --- | --- |
| Agent runs that use your **Files** (model calls and code) | yes | **never** |
| Agent **model calls** (any agent run, for now) | yes | **never**: a volunteer's model software runs outside any sandbox |
| Agent **code** (Run Python, script plugins) from runs without Files | yes, normal rules | only in a **VM sandbox** |
| Other private work | yes | never |
| Community chat and embeddings (other people's AI jobs) | yes | only in the **sandboxed engine** (VM sandbox, no network, model read-only) |
| Other public jobs (code) | yes | yes (containers; agent code only in a VM sandbox) |

## Nothing is kept on the volunteer's PC

After every job the worker deletes that job's folder: its input, checkpoint and output. Leftovers from a crash
are deleted the next time the worker starts. Job containers are removed when they stop (`--rm`), and their system
is read-only, so nothing is written inside them either. The worker never writes job content (programs, prompts,
outputs) to its own output or log files: only job ids, timings and errors. All of that content goes to the
coordinator, which keeps your chats and agent history; you can also keep your own copy (`shanidar agents sync`).

What this does **not** cover:
- While a job runs, its data is on that PC (in memory, and in the job's folder), and the owner could look.
- **Ollama** is a separate program with its own logs. In normal use it doesn't write prompts to disk, but with
  debug logging switched on it can. Shanidar doesn't control that, which is one reason agent model calls stay
  off volunteers for now.
- Operating-system features outside our control (swap/page file, crash dumps, backup software) could keep
  fragments of memory.

## Your own copy of your history

Chats and agent runs are kept on the coordinator. To keep your own copy on your PC as well:

```
shanidar agents sync                 # into ~/.shanidar/history (Windows: C:\Users\<you>\.shanidar\history)
shanidar agents sync --to D:\my-ai-history
```

It downloads every agent run, with all its steps, and every finished chat, as one JSON file each
(`agents/run-<id>.json`, `chats/chat-<id>.json`). Run it again any time: it only fetches what is new or has
changed since last time, including runs that were still going. The files are readable by your account only.
You only ever get **your own** history (an admin's sync is also just their own). Chats sent straight to a
provider with your own key go from the coordinator to the provider and aren't stored, so they aren't in it.
