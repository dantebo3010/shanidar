# Share your PC with Shanidar

Shanidar is a community AI platform: people lend their computers' spare time, and everyone gets to use AI
for free. This page explains how to join with your PC, what will run on it, what we can and can't see,
and how to stop at any time.

## What you need

- A **join code** from the person who runs your Shanidar group (it looks like `K7QM-4XHT-9PRA`), and the
  group's **address** (for example `https://shanidar.example.net`). A code works once (or a few times, for a
  lab) and expires after a few days.
- **uv**, a small tool that installs Python programs. The installer tells you how to get it if it's missing.
- Optional: **Ollama** (lets your PC answer AI chat questions) and **Docker** (lets it run sandboxed
  calculations). Without them your PC can still help with light jobs. The installer never installs these for
  you; it only tells you what's missing and where to get it.

## Join in one command

**Windows** (PowerShell):

```
irm <ADDRESS>/install/worker.ps1 -OutFile install-worker.ps1
powershell -ExecutionPolicy Bypass -File install-worker.ps1 -Url <ADDRESS> -Code <YOUR-CODE>
```

**Linux or macOS** (Terminal):

```
curl -fsSL <ADDRESS>/install/worker.sh -o install-worker.sh
bash install-worker.sh --url <ADDRESS> --code <YOUR-CODE>
```

You can read the installer before running it; it's a plain text file. It:

1. checks what's installed and tells you what's missing;
2. downloads Shanidar **from your group's address** into its own folder
   (Windows: `%LOCALAPPDATA%\Shanidar`, Linux/macOS: `~/.local/share/shanidar`). Nothing is installed
   system-wide and it never asks for administrator rights;
3. joins your PC with the code. You get your own Shanidar account; its key is saved in
   `~/.shanidar/worker/account.key` (keep it private: it lets you use Shanidar yourself);
4. writes a **limits file** you can edit (below);
5. creates a **start-worker** script. Nothing starts by itself when you log in.

Then run the `start-worker` script it shows you. While its window is open, your PC is sharing.

## You stay in control

Your PC always comes first:

- The worker runs at **low priority**, so your own programs get the processor first.
- With `--auto-pause` (the start script uses it), it **stops taking new work as soon as you use the keyboard
  or mouse**, or when another program (a game, for example) uses the graphics card.
- If your PC is **short of memory**, it stops accepting other people's AI jobs until memory frees up.
- Jobs already running are allowed to finish or are handed back. Long jobs save their progress first, so
  nothing is lost and another PC continues them.

### Your limits file

`~/.shanidar/worker/limits.json` (on Windows `C:\Users\<you>\.shanidar\worker\limits.json`). Edit it with any
text editor; changes apply within seconds, with no restart needed:

```json
{
  "max_cpus": 4,
  "max_ram_gb": 4,
  "use_gpu": true,
  "hours": "22:00-07:00",
  "min_free_ram_mb": 1500
}
```

| Setting | Meaning |
| --- | --- |
| `max_cpus` | Processor cores a job may use. Bigger jobs are simply not sent to you. |
| `max_ram_gb` | Memory a job may use. |
| `use_gpu` | `false` = never use your graphics card. |
| `hours` | Only take new work in this time window (your local time; may cross midnight). `null` = any time. |
| `min_free_ram_mb` | Don't start other people's AI jobs when less free memory than this is left. |

If you make a typo, that one setting is ignored and `shanidar worker status` tells you which one.

### Commands

The installer prints the exact path; on Windows it's `...\Shanidar\venv\Scripts\shanidar.exe`.

| Command | What it does |
| --- | --- |
| `shanidar worker status` | Shows whether you're sharing, why not (paused, outside your hours, low memory), your limits, and whether your PC takes AI jobs from others (and what's missing if not). |
| `shanidar worker pause` | Stop taking new work right now. A running job saves its progress and goes back to the queue. |
| `shanidar worker resume` | Start sharing again. |
| `shanidar worker leave` | Leave for good. Your PC is removed from the group, its jobs go back to the queue, and its local files (settings, job folders, saved key) are deleted. Your account stays, so you can rejoin later with a new code. |

**To stop for now:** close the start-worker window (or press Ctrl+C). **To uninstall completely:** run
`shanidar worker leave`, then delete the install folder.

## What runs on your PC

- **AI questions** (chat, embeddings) from other members, but **only inside the AI sandbox** (below), with a
  model you downloaded yourself (`shanidar pull`). Other people's questions never go to your own Ollama or
  your own Shanidar runner. Nobody can install models on your PC except you.
- **Calculations** in a locked **Docker sandbox**, only from images your PC allows (by default just the
  project's own numerical image). The sandbox has **no network access**, can't see your files (only an
  empty folder of its own), has no administrator rights, and is capped to your CPU and memory limits.
- **Never** private or sensitive work. Your PC joins as an *untrusted volunteer*: work marked private never
  goes to volunteer PCs, and some results are re-checked on trusted machines.

## The AI sandbox (to answer other people's AI questions)

Other members' AI questions run on your PC **only** inside the AI sandbox:
- llama.cpp in a locked container, inside the virtual machine Docker Desktop runs on Windows and Mac (on Linux,
  inside gVisor or Kata);
- **no network** except one connection from Shanidar on your own PC, and this is checked before first use;
- the model folder is visible to it **read-only**, and nothing else of your PC is;
- no logs, and **nothing is kept** afterwards.

It's a one-time download, and you're always asked first; it's never downloaded silently:

| Your PC | Sandbox download | AI speed in the sandbox |
| --- | --- | --- |
| NVIDIA graphics card (Docker GPU support) | about 2.5 GB | uses the graphics card |
| AMD graphics on Windows, any Mac, or no graphics card | about 0.3 GB | processor only (slower) |

```
shanidar worker status     # says whether your PC takes AI jobs from others, and what's missing if not
shanidar sandbox pull      # download the sandbox (asks nothing more: running it is your yes)
shanidar sandbox check     # proves the sandbox can't reach the internet
shanidar pull gemma3:4b    # a model for it to answer with (3.3 GB)
```

Without the sandbox your PC still helps with other work. It just takes no AI questions from other people.
If Docker on your PC has **no** virtual-machine layer (plain Docker on Linux), it can't take AI jobs from others
at all; `shanidar worker status` says so and what would change it.

## What the group can see about your PC

- Its **name**, operating system, processor/memory/graphics card sizes, which AI models it has, a speed
  benchmark score, and your limits;
- whether it's **sharing, paused, or low on memory**: only that yes/no, **never what you are doing**.
  Keyboard and mouse activity is checked on your PC only, and just the resulting "paused" flag is sent;
- the jobs it ran and how long they took.

## What the group can't see

- Your files, your screen, your browsing, or anything outside the job's own sandbox folder.
- Your keyboard or mouse activity (only the yes/no "paused" flag).

**One honest note:** a job that runs on your PC is, technically, visible to you as the PC's owner. That's
exactly why private work is never sent to volunteer PCs. Please don't try to read other members' jobs;
treat them as you'd want yours treated.

## Questions

Ask the person who gave you the code. They can see your PC in the group's **Computers** page and can make
you a new code if yours expired.
