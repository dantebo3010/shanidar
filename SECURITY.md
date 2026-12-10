# Security policy

Shanidar runs other people's code on other people's computers, so security reports are among the most
valuable contributions you can make. Thank you for taking the time.

## Reporting a vulnerability

**Please report privately. Do not open a public issue, pull request or discussion for a security problem.**

- Preferred: GitHub's private vulnerability reporting (the **"Report a vulnerability"** button on this
  repository's **Security** tab).
- Or email **[INSERT SECURITY CONTACT EMAIL]**.

Please include what you found, the steps to reproduce it, what an attacker could do with it, and the commit
you tested. A small proof of concept helps a lot. Don't include other people's data.

What happens next:

- We acknowledge your report within **7 days** and keep you updated as we investigate.
- We agree a fix and a disclosure date with you; by default we aim to publish within **90 days**.
- We credit you in the release notes unless you prefer not to be named.

## Supported versions

Shanidar is an early prototype. Only the latest commit on the default branch receives security fixes.

## In scope

These matter most to us:

- **Sandbox escape:** code in a batch job, script plugin or agent `run_python` step reading or changing the
  worker machine, reaching the network, or affecting other jobs.
- **Data leaking to volunteers:** anything marked private (files in workspaces, agent tool data, plugin input
  run as "trusted only", private chats) reaching a volunteer (untrusted) worker, or a volunteer seeing more
  of a public job than the job itself.
- **Authentication and authorization:** using the API, files, plugins, agent runs, jobs or credits of another
  account; escalating to admin; forging or reusing worker tokens; spending another account's quota or credits.
- **Secrets:** exposure of stored provider API keys, user API keys, password hashes or `data/admin.key`.
- **Credits and verification:** a worker earning credits for work it didn't do, or getting results accepted
  without passing verification.
- **Plugin review:** running an unreviewed version of a public plugin, or a reviewed version being swapped
  after approval.
- **Files:** path traversal, writing outside a user's storage folder, quota bypass, content served in a way
  that runs script on the Shanidar origin.

## Out of scope

- **Known design limits, documented in the docs:** volunteers *can* see the input of public jobs they run;
  local models on your own PC are only as private as your PC.
- Vulnerabilities in third-party software (Docker, Ollama, the browser, model weights): please report those
  upstream, though we're glad to hear if Shanidar's use of them makes things worse.
- Denial of service by sheer volume, spam sign-ups, or social engineering of maintainers.
- A coordinator you deployed yourself on the open internet without HTTPS or with open sign-up turned on.
- Findings from automated scanners without a demonstrated impact.

## Safe harbor

Research done in good faith under this policy is welcome: test only against your own installation or
accounts you're allowed to use, don't access or keep other people's data, and don't degrade a service other
people depend on. We won't pursue or support legal action for research that follows these rules.
