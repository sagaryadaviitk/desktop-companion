# Release notes

## Unreleased

- **Mac status** adds an on-demand CPU, memory and disk snapshot. Mobile power checks skip desktop-only preferences. The idle guard skips battery commands for fixed policies, and local-only supervision skips tunnel network checks. The Mac app updates its freshness indicator only when it changes. Follow the [update table](README.md#after-pulling-an-update) for the web process, supervisor and native app. Existing release archives are unchanged.

- Dispatch messages before redrawing the chat, reuse the prepared client for queued photos, and wake active conversation reads on macOS session changes. Run `python3 service.py restart-web` after updating, then refresh the phone.

- After pairing verification, display a recent inbox while the Mac refreshes it. First visits can show a longer text excerpt immediately. The complete transcript and actions still require a live read.

- Open chats with a recent message preview and start drafting while the Mac refreshes. The web service compresses large chat reads for compatible clients and reuses unchanged history pages. Run `python3 service.py restart-web` after updating and refresh the phone.

- Reload app restores saved drafts without asking for confirmation. If a draft cannot be restored, the tab stays open with an inline notice.

- [Enable mobile answers](SETUP.md#mobile-question-replies) once per Mac with `manage.py enable-mobile-answers` and start a new Codex chat. Doctor and setup flag a missing or stale reader instruction. The reader now waits briefly for newly asked questions to appear in the same turn. Mobile history marks confirmed replies after reload. Update the Python bridge with `service.py restart-web` and refresh the phone.

- Question replies require a live recipient. The optional local `wait-for-replies` command lets a waiting agent receive ordinary answers without steering or a second chat. Disconnected attempts preserve the draft and leave the follow-up queue empty. Approval handling stays separate.
- The mobile composer supports full-width drafting, expansion, and model and reasoning selection. When live controls are unavailable, review and explicitly confirm a separate copy of a finished chat.
- Rename verification accepts the saved desktop title when the native name is empty. Phone access lists every active browser even after the history of inactive browsers reaches its limit.

- Applying a change to closed-lid mode now waits for the previous macOS helper to finish shutting down before loading its replacement.

- Unattended mode adds **Prevent Mac sleep** and an optional 20% cutoff for idle and closed-lid sleep. The original cutoff stays enabled on existing installations until changed. Rebuild the native app, restart the supervisor once and apply settings on the Mac. With the cutoff disabled, the battery can drain completely.

- Removed Steer from the mobile composer, queued messages and question replies. The composer now explains that follow-ups wait for the current reply to finish. Live actions check chat metadata without rendering a second transcript.
- While drafting a queued message, the browser can request one short-lived, empty CLI client. It sends no draft content. A prepared text submission skips CLI startup and still waits for Codex to pick up the queued message.

- During an offline period the supervisor checks for network recovery before relaunching the connector. DNS recovery clears the previous outage’s retry delay. The first missed public check is rechecked after three seconds. Connector logs cannot extend a successful check’s freshness.
- The mobile app retries a transient gateway read once within the existing timeout. Going offline disables the chat’s send controls immediately, preserves drafts, and lets pending writes settle without replay.
- Applying these changes requires one coordinated full service restart for the supervisor and a browser refresh for the web update. Existing pairing and native builds can stay in place. [Update instructions](README.md#after-pulling-an-update)

## Current main

GitHub `main` includes the changes in this section. The newest published ZIP is the earlier prerelease `v2026.12.03-rc.4`. Use the current source for the complete feature set. [Install and upgrade instructions](SETUP.md) · [Published packages](https://github.com/sagaryadaviitk/desktop-companion/releases)

The new web bridge needs a Companion web-service restart and the updated Phone access panel needs a native rebuild. Use the ZIP upgrade procedure if you installed from a ZIP. Use the changed-file table for an installation that predates the prerelease. [Update table](README.md#after-pulling-an-update)

### Archive result in the confirmation dialog

- Archive waits for the Mac to verify saved state and shows the result in the same dialog. If Codex still owns the chat on the Mac, the dialog reports that refusal immediately. Interrupted connections can check the original request without sending it again.
- Apply the update with a Companion web-service restart. [Archive confirmation change](https://github.com/sagaryadaviitk/desktop-companion/pull/30)

### Swipe to archive and compact Phone access

- Swipe an idle chat card left to reveal Archive. Tap Archive to review and confirm.
- Phone access keeps **Create new code** at the top. Active, used, revoked, and expired codes are grouped in expandable sections. Browser connections have separate Active and Previous lists.
- Rebuild and reopen Desktop Companion to apply the Mac interface update. Paired web browsers can reload to pick up the updated archive gesture. [Swipe and pairing change](https://github.com/sagaryadaviitk/desktop-companion/pull/29)

### Mobile Send, queue editing and archive

- Send checks the Mac at delivery time. An idle chat starts directly when its live connection is available. A working chat or a chat with earlier messages uses its existing queue. The queue remains available on Macs where live controls are offline. In that case the Mac's queue check can still take several seconds.
- The queue offers Steer only when the Mac confirms live steering for that turn. The queue editor keeps Save changes above the phone keyboard.
- This version introduced Archive for idle chats. The swipe-only reveal above supersedes its original row button. Chats with a running reply or queued work cannot be archived from Companion.
- This update requires a Companion web-service restart. Existing paired browsers keep their pairing.

### Mobile chat controls

Removed the standalone **Stop reply** action from Companion web. On the standard Mac setup it could appear during a running reply even when Companion had no connection capable of stopping it. Use Stop in the desktop app to end a reply. Updating the installed gateway requires a Companion web-service restart.

### Independent sends in each chat

- Companion accepts mobile messages in the order they reach each chat. A slow desktop acknowledgement in one chat leaves other chats available to send. If a new Send finds earlier work in its chat, it joins that chat’s native queue.
- After a lost acknowledgement, checking the original request preserves a newer draft. The Mac reuses the original receipt on retry.
- This update requires a Companion web-service restart. Existing paired browsers keep their pairing.

### Mobile timestamps, form choices and portable assets

- Chat messages and progress updates display the recorded seconds in the browser’s local time. Queued messages identify their queue time.
- Approval forms display the option labels supplied by the desktop and return the corresponding option value.
- Editing a queued message restores its actions when the Mac acknowledges the change, including when a chat refresh arrives first.
- Shared HTML can include explicitly selected relative stylesheets, scripts and images. Shared documents and downloads retain their filenames. See the [sharing instructions](README.md#images-reports-and-files).
- Updating from the consolidated release requires a web-service restart to load the response and timestamp handlers. The desktop app and phone tunnel can keep running.

### Consolidated main release

Mobile Details now refreshes the displayed chat title, project name and live model when they change. Reload guidance describes which drafts the paired browser restores. This update removes styles and refresh handling left over from the retired Activity tab.

This release includes the selected-chat history, navigation and question fixes from #23. It keeps response links, images, graphs and shared HTML. The independent remote desktop-browser controller proposed in #15 is outside its scope. The private local-model flows and their dependencies were removed from the product in the December 2 changes below.

The #24 changes from rc.4 consisted of static web assets. Existing tabs can pick up the update with their normal reload. Follow the upgrade instructions below for earlier versions. The normal Mac queue can still take several seconds to start an idle reply. See the newer entries above for the current Steer and Stop behavior.

## Desktop Companion v2026.12.03-rc.4

This candidate packages the mobile chat and Mac service fixes for installation on another Mac. Tests live in `tests/`. Runtime entry points, the service’s working directory and private data paths are the same as in the December 2 release.

- This revision adds the pre- and post-deployment acceptance procedure for the real phone gateway and installed Mac app. The runtime matches release candidate 3.
- Packages include only the paths in `distribution/files.txt`. A missing required file stops the build. Tagged packages include the exact source commit and SHA-256 checksums. ZIP installations can verify every file without a Git checkout.
- The phone gateway authentication check preserves a configured hostname while it checks access and closes every denied HTTP response. A fresh, unconfigured gateway returns to local-only mode after the check.
- CI builds the tagged-source package and runs the Python and mobile web suites from the extracted directory. It also compiles the native Mac app there.
- On desktop build 26.1123.101703, use mobile Send for a new message or a queued follow-up. A queue entry can take several seconds to start. Live Steer and Stop are unavailable on the tested standard desktop configuration. Desktop sign-in, pairing, hostname and tunnel setup are per Mac.

**Fresh install.** Download the packaged ZIP and its matching checksum from this release. Verify the download, unpack it in the permanent install location, and follow [the installation guide](CODEX-INSTALL.md). Git users can clone with `--branch v2026.12.03-rc.4`.

**Upgrade.** From a clean installed Git checkout, run `git fetch origin tag v2026.12.03-rc.4`, then `git merge --ff-only v2026.12.03-rc.4`. From December 2’s tagged release, schedule one full Companion restart to pick up the tunnel recovery fix. From maintenance commit `265690e`, the updated authentication check takes effect the next time the tunnel controller starts. The running tunnel can continue serving phones. Follow the [ZIP upgrade procedure](SETUP.md#update-validate-and-export) for an extracted install.

## December 2 maintenance history

These entries describe the older build. The current mobile interface omits Stop and Steer.

- If the web service restarts and clears the configured phone hostname, the named tunnel now runs its authentication checks again. Previously the phone could keep receiving HTTP 403 while the tunnel still reported connected.

- During a reply, **Stop reply** in the conversation header asks the live owner to interrupt that exact turn. It works through the shared desktop control socket. On a Mac without that connection, **Open chat on Mac** opens the conversation so you can press Stop there. Queued follow-ups can still run afterward.

- If the Mac last recorded an active reply and refused the live connection, its queued messages and question answers now offer **Try Steer**. Tapping checks the owning chat and original turn again. A refused connection leaves the entry in the queue and displays the reason. When connected, **Steer now** uses the existing live action. The phone keeps each tap tied to the turn shown when the button appeared.
- If the native Mac action acknowledges a newer turn during a rollover, Companion reports that outcome. The ordinary desktop launch on the Mac used for testing still refuses the live connection.

## Desktop Companion v2026.12.02

This release updates the mobile web chat, Mac delivery path and setup guides. Each installation uses the desktop account, history and phone pairing on its own Mac.

### Changes

- Idle Send uses direct input when Companion can verify a writable desktop owner. Otherwise it queues the message and opens the selected chat in the configured Mac app. The queue path validates the chat without loading its transcript. Opening a chat preserves the app’s launch mode. The local protocol reader processes partial responses incrementally, avoiding repeated scans and copies as large messages arrive.
- Mobile keeps the outgoing message visible while its delivery is being confirmed and reconciles it with Mac history. Retrying the same accepted request uses its receipt. Queued Steer checks the current chat and live action at tap time. The queue distinguishes pending follow-ups from earlier edits. Answered questions clear from the conversation and inbox.
- New Chat checks the chosen project and folder before submitting the first message. The conversation view shows supported chat images, graphs, linked outputs and explicitly shared local HTML. Self-contained HTML reports retain their interactions. Desktop browser snapshots and internal browser-completion markers are excluded.
- Working and conversation status distinguish recent activity from a verified active owner. The Changes tab is conditional on recorded changes. Chat and workspace refreshes pause in the background. Tunnel recovery can retry after edge DNS returns.
- Local LLM setup, routing and UI have been removed. Desktop chats continue using the Mac’s configured models.

### Delivery compatibility

On ChatGPT 26.1123.92249 with bundled CLI 0.173.0-alpha.4.1, the ordinary desktop launch consumed queued sends. During verification, retries with the same request ID produced one user message. Starting an idle turn from the queue can still take several seconds. The upstream queue service checks external writes every ten seconds. [Codex queue implementation](https://github.com/openai/codex/blob/76d282ae2ee10d1f8bd297eb29ffb2a3809dd3b8/codex-rs/ext/queue/src/service.rs#L90-L102)

Live Steer needs a writable connection to the owner of the active turn. The standard launch on the tested Mac did not expose that connection. A queued follow-up then runs as a later turn. A shared-server trial interfered with desktop app and browser tools, so this release preserves the normal desktop launch configuration. Check live delivery on each Mac after installation.

### Install on a new Mac

Clone the tag into a new, permanent folder. The packaged release ZIP is also available for installation without Git.

```sh
mkdir -p ~/Projects
cd ~/Projects
git clone --branch v2026.12.02 https://github.com/sagaryadaviitk/desktop-companion.git
cd desktop-companion
```

Select Python 3.11 or newer, open the intended desktop app, sign in, and follow the local setup and phone pairing steps. Each Mac needs its own hostname and tunnel for off-network access. [Setup](https://github.com/sagaryadaviitk/desktop-companion/blob/v2026.12.02/SETUP.md) · [ZIP installation](https://github.com/sagaryadaviitk/desktop-companion/blob/v2026.12.02/CODEX-INSTALL.md)

### Upgrade an existing Mac

From the permanent installed Git checkout, check that the working tree is clean and the installed commit is an ancestor of the release. The following commands update that checkout only by fast-forward. If the branches have diverged, keep the existing install and review its local changes.

```sh
git status --short --branch
git fetch origin tag v2026.12.02
git merge --ff-only v2026.12.02
```

When upgrading from the preceding main branch, rebuild the native control app if installed, then schedule one service restart. The restart briefly disconnects the phone tunnel.

```sh
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" build_app.py
"$COMPANION_PYTHON" service.py restart
"$COMPANION_PYTHON" service.py status
```

Reopen Desktop Companion and reload the phone page when drafts are safe. Headless installations use `doctor --without-app` and skip the native build. For installations still using the old pre-recovery LaunchAgent, follow the README’s one-time job update in place of the service restart. ZIP installations should follow the bundle upgrade procedure in SETUP. Verify a uniquely worded Send appears once on both devices and check that a new chat lands in the selected project. [Mac acceptance checklist](https://github.com/sagaryadaviitk/desktop-companion/blob/v2026.12.02/COMPATIBILITY.md#destination-mac-acceptance-checklist)
