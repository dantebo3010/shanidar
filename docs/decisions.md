# Decisions waiting for the founder

Open product/economics questions the code can't settle on its own. Each entry lists options with pros and cons and what the prototype does today. Nothing here changes payouts until a choice is made.

## 1. Credit for partial work when a job moves between PCs

**Decided 2026-12-09: no partial credit (option A kept).** User: "no need for credit, they have to be able to use it for free." Today's rule stays; the options below are kept for reference.

**Situation.** A long job (e.g. training) checkpoints as it goes. If the PC running it drops out, is paused by its owner, or is overtaken by a backup copy, another PC resumes from the last checkpoint and finishes. Example from the live demo: the Linux worker trained epochs 1–3, was frozen, and a backup on another PC finished epochs 4–8.

**Today (prototype):** only the PC that *finishes* is paid, and it is paid for the work **it** measured (wall time × CPU limit × its speed score) — so in the example the finisher is paid for epochs 4–8 only, and epochs 1–3 are paid to nobody. Simple and fraud-resistant, but unfair to the first PC, and it discourages people from offering machines that may be interrupted.

### Option A — Winner only (keep today's rule)
- **How:** credit only the attempt that completes the job.
- **Pros:** simplest; nothing to verify about partial work; no way to earn by starting jobs and quitting.
- **Cons:** honest PCs that get interrupted (owner sits down, power cut) earn nothing for real work; this hits exactly the home PCs the platform depends on, and is worse in places with unreliable power.

### Option B — Pay per accepted checkpoint (recommended to consider first)
- **How:** each time a PC uploads a checkpoint that a later attempt actually **resumes from**, credit that PC for the work since its previous checkpoint (e.g. epochs 1–3 to the first PC, 4–8 to the finisher). Pay only when the **whole job** finally succeeds — if it never finishes, partial work isn't paid.
- **Pros:** fair to interrupted PCs; rewards checkpointing; the total paid for a job stays about the same as one uninterrupted run; "resumed from it and then succeeded" is natural evidence the checkpoint was real.
- **Cons:** more bookkeeping (credit per checkpoint segment); needs care so a PC can't upload a fake or tiny checkpoint — mitigated by paying only segments a later attempt resumed from, and (for volunteers) the existing hold-until-verified rule; jobs without checkpoints (chat, short scripts) still pay the finisher only.

### Option C — Pay for time worked, capped by the job's value
- **How:** every attempt earns for the time it ran, but the total for a job is capped at what one normal run would earn; if attempts overlap (backup copies), the cap is shared by time.
- **Pros:** also pays interrupted PCs; works even without checkpoints.
- **Cons:** pays for work that may have been wasted (an attempt that crashed and left nothing usable); easier to game (start many jobs, drop them); the cap makes payouts hard to predict for contributors.

### Related sub-questions (answer with the choice)
- **Backup copies (stragglers):** should the slow original be paid for its part if the backup resumed from its checkpoint? (Option B: yes; A: no.)
- **Owner pauses mid-job:** should a pause count the same as an interruption? (Suggested: yes — "owner first" is a promise, it shouldn't cost them.)
- **Volunteers (untrusted PCs):** keep the "held until verified" rule for partial credit too? (Suggested: yes.)

**Suggestion:** Option B, paid only when the job finally succeeds, with volunteer segments held until verified. It needs a `checkpoint segments` record per job and a change in the ledger reward step; nothing else in the scheduler changes.

## 2. Free daily limit for community embeddings

**Decided 2026-12-09: embeddings free, no limit.** Default `SHANIDAR_FREE_EMBEDS` is now 0 (= no limit; `GET /me` shows `limit: null`); setting a number re-enables a daily request limit later. The text below is the earlier situation.

**Today:** configurable with `SHANIDAR_FREE_EMBEDS`, default **500 community embedding requests per 24 h** (admin exempt; your own PC and your own provider keys are free and not counted), separate from the 50 chats/day limit. The number is a placeholder: embeddings are far cheaper to compute than chat, but one request can carry up to 256 texts. Options: count requests (today), count texts, or count tokens. Pick the unit and the number.
