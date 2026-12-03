# Desktop Companion contributor guidance

This repository contains the Python desktop bridge, static mobile web UI, Swift macOS control app, optional Cloudflare outage page, and isolated regression tests. Read README.md and SETUP.md before changing installation or runtime behavior.

## Shared work across Macs

- Inspect `git status` and the current branch before editing. Preserve other work and local configuration. Use a separate feature worktree when the installed service uses this checkout; merge through a reviewed pull request.
- Pull `main` with `git pull --ff-only` from a clean checkout. Do not reset another Mac's work, force-push shared history, or automatically deploy a remote commit.
- Commit explicit source paths. Never commit `.state/`, photos, conversations, logs, pairing/browser records, credentials, `.env` files, compiled apps, archives, or `config.local.json`. Tests use fake credentials and temporary stores.
- Each Mac has its own desktop sign-in, history, app build, configuration, hostname/tunnel, and pairing. Git shares source, not active chat sessions or machine settings.

## Runtime boundaries

- Keep history adapters read-only. Mutations must go through the existing bounded native/CLI controls and Companion-owned journals.
- Do not replay an accepted or uncertain command. Preserve exact chat/turn identity, acknowledgement checks, and duplicate protection.
- Keep TLS verification, pairing, origin/CSRF checks, and security software enabled. Do not silently change permissions, power settings, or Locked Use setup.
- Static web changes need no service restart. Python HTTP/bridge changes use `python3 service.py restart-web`, preserving the tunnel and awake guard. Supervisor or machine-configuration changes require an explicit, coordinated full restart. Do not restart a working tunnel just to ship UI changes.
- Native changes use `python3 build_app.py`, followed by reopening the control app. Do not replace a running install for a read-only review.

## Validation

- Run meaningful focused tests while iterating; run the Python and JavaScript suites before merging shared behavior changes:
  - `python3 -m unittest discover -s tests -t . -p 'test_*.py' -q`
  - `node --test tests/test_*.cjs`
- Keep tests independent of the host's app installation, history, remote configuration, network, and credentials. Use temporary fixtures and bounded fakes.
- CI compiles the native app without installing it. Passing CI does not verify actual phone delivery, the physical keyboard, native haptics, lid-close connectivity, or interaction with a locked Mac. Report those separately from synthetic tests.
- Keep user-facing guides in sync with changes to install commands, UI labels, supported actions, and deployment steps. Check relative links and anchors after documentation edits. Keep live acceptance results separate from CI, and distinguish the current source from the published tagged bundle. See [the documentation map](CONTRIBUTING.md#keep-the-guides-current).
- Check relevant light/dark phone layouts after UI changes. Preserve accessible text contrast, touch targets, drafts, and selected photos.

### Visible Codex browser acceptance

- For every Companion update, open the candidate in the **visible Codex in-app browser** in the working chat. Use `cua.createBrowserTab("iab", url, { visible: true })` or select an existing visible `iab` tab. Confirm the page rendered and leave the tab available for the user to watch. Identify the build under test and exercise the affected flow through its on-screen controls. For an installer or service change, exercise the phone flow it enables.
- For production-readiness checks, inventory every user-facing touchpoint and its supported states. For each flow, list its happy path, failure paths, recovery and retry paths, and every applicable combination of those states. Record the expected outcome, observed outcome and result for each case. Explain why a combination is inapplicable. Use disposable chats and isolated fixtures for failure cases that could otherwise interrupt active work.
- For actions that change state, verify the result in the browser and at its destination. For example, confirm the selected project on the Mac, count matching messages after a retry, and check that the queue clears. Identify which cases used the live service and which used fixtures or a physical device.
- Headless WebKit and CI supplement the visible run. If the Codex browser is unavailable, the panel is only queued, or the candidate cannot be exercised there, record the visible check as blocked, continue independent checks, and report the gap before declaring readiness.

### Before and after a production deployment

- Before updating the installed service, exercise the affected user flows on the current release through this Mac's real public HTTPS phone hostname, normal tunnel and paired browser. Open the installed **Desktop Companion.app** and exercise its relevant controls. For chat delivery, also verify the user-visible result in the intended chat in the desktop chat app.
- After an authorized deployment, repeat the same cases through the same hostname and installed apps. Record both revisions, device, browser and network, pairing continuity, errors, and what appeared on both devices. For Send, time the tap to acknowledgement, to the message appearing on the Mac, and to the reply appearing back on mobile. Use a disposable chat and distinct messages for the two runs.
- Distinguish desktop access to the public hostname from physical phone tests on Wi-Fi and cellular. Record localhost, emulated, and fixture results separately. If a build is already deployed, use dated baseline evidence when available and mark missing comparisons or device access as untested. Avoid interrupting an active installation just to reconstruct a baseline.

See CONTRIBUTING.md for the two-Mac workflow and update commands.
