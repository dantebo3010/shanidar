# Running a pilot (a class, a lab)

```
shanidar admin invite --count 30 --pilot "Uni Lab 1"          # 30 one-time sign-up codes (shown once)
shanidar admin join-code --uses 10 --pilot "Uni Lab 1"         # one code for up to 10 lab PCs to volunteer
shanidar admin stats --pilot "Uni Lab 1" --since 2026-12-01    # the numbers
```

- **People** sign up on the web page with one of the codes (or `POST /auth/signup` with `"invite"`). Their
  account is tagged with the pilot's name. A code works once and expires after 30 days (`--days`). It also works
  when open sign-up is switched off.
- **Lab PCs** join with the join code (see `docs/join-as-volunteer.md`). The PCs, and the accounts that joining
  creates, count in the pilot.
- **Numbers**: `shanidar admin stats` prints them, `--json` gives every figure with its definition, and the web
  page's admin panel shows the same data (`GET /admin/stats`).

## What the numbers are, and aren't

They're **counts only**: no message text, no prompts, no names, no per-person rows. The admin's own accounts
(your testing) are left out unless you add `--include-admin`. Every answer carries its definitions:

| Figure | Meaning |
| --- | --- |
| accounts / new / active | accounts in scope; created in the window; made at least one AI request, agent run or job in the window |
| AI requests | chat requests in the window (agent runs' model calls included) plus requests to outside providers |
| where | local = the person's own PC, community = other people's PCs, provider = their own key with an outside AI company |
| volunteer PCs / joined / online now / with the AI sandbox | PCs not run by the platform (in a pilot: joined with its codes) |
| online-hours | clock hours in which a volunteer PC sent at least one heartbeat. It means "available", not "busy" |
| jobs moved after a PC failure | jobs put back in the queue because their PC failed or vanished, then run elsewhere; and how many then succeeded |
| handed back by owners | jobs a PC's owner took back (pause), and how many another PC finished |

Honest caveats:
- In a small pilot, a count of 1 or 2 can still point to a person if the room knows who did what. Share the
  totals, not breakdowns of tiny groups.
- Online-hours only exist from the moment this feature was installed.
- Requests that went straight to a provider count from the gateway's log; nothing is known about their content.
