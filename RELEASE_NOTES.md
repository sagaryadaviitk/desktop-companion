# Updates since v2026.12.02

- If the web service restarts and clears the configured phone hostname, the named tunnel now runs its authentication checks again. Previously the phone could keep receiving HTTP 403 while the tunnel still reported connected.

- During a reply, **Stop reply** in the conversation header asks the live owner to interrupt that exact turn. It works through the shared desktop control socket. On a Mac without that connection, **Open chat on Mac** opens the conversation so you can press Stop there. Queued follow-ups can still run afterward.

- If the Mac last recorded an active reply and refused the live connection, its queued messages and question answers now offer **Try Steer**. Tapping checks the owning chat and original turn again. A refused connection leaves the entry in the queue and displays the reason. When connected, **Steer now** uses the existing live action. The phone keeps each tap tied to the turn shown when the button appeared.
- If the native Mac action acknowledges a newer turn during a rollover, Companion reports that outcome. The ordinary desktop launch on the Mac used for testing still refuses the live connection.

# Desktop Companion v2026.12.02

This release updates the mobile web chat, Mac delivery path and setup guides. Each installation uses the desktop account, history and phone pairing on its own Mac.

## Changes

- Idle Send uses direct input when Companion can verify a writable desktop owner. Otherwise it queues the message and opens the selected chat in the configured Mac app. The queue path validates the chat without loading its transcript. Opening a chat preserves the app’s launch mode. The local protocol reader processes partial responses incrementally, avoiding repeated scans and copies as large messages arrive.
- Mobile keeps the outgoing message visible while its delivery is being confirmed and reconciles it with Mac history. Retrying the same accepted request uses its receipt. Queued Steer checks the current chat and live action at tap time. The queue distinguishes pending follow-ups from earlier edits. Answered questions clear from the conversation and inbox.
- New Chat checks the chosen project and folder before submitting the first message. The conversation view shows supported chat images, graphs, linked outputs and explicitly shared local HTML. Self-contained HTML reports retain their interactions. Desktop browser snapshots and internal browser-completion markers are excluded.
- Working and conversation status distinguish recent activity from a verified active owner. The Changes tab is conditional on recorded changes. Chat and workspace refreshes pause in the background. Tunnel recovery can retry after edge DNS returns.
- Local LLM setup, routing and UI have been removed. Desktop chats continue using the Mac’s configured models.

## Delivery compatibility

On ChatGPT 26.1123.92249 with bundled CLI 0.173.0-alpha.4.1, the ordinary desktop launch consumed queued sends. During verification, retries with the same request ID produced one user message. Starting an idle turn from the queue can still take several seconds. The upstream queue service checks external writes every ten seconds. [Codex queue implementation](https://github.com/openai/codex/blob/76d282ae2ee10d1f8bd297eb29ffb2a3809dd3b8/codex-rs/ext/queue/src/service.rs#L90-L102)

Live Steer needs a writable connection to the owner of the active turn. The standard launch on the tested Mac did not expose that connection. A queued follow-up then runs as a later turn. A shared-server trial interfered with desktop app and browser tools, so this release preserves the normal desktop launch configuration. Check live delivery on each Mac after installation.

## Install on a new Mac

Clone the tag into a new, permanent folder. The packaged release ZIP is also available for installation without Git.

```sh
mkdir -p ~/Projects
cd ~/Projects
git clone --branch v2026.12.02 https://github.com/sagaryadaviitk/desktop-companion.git
cd desktop-companion
```

Select Python 3.11 or newer, open the intended desktop app, sign in, and follow the local setup and phone pairing steps. Each Mac needs its own hostname and tunnel for off-network access. [Setup](https://github.com/sagaryadaviitk/desktop-companion/blob/v2026.12.02/SETUP.md) · [ZIP installation](https://github.com/sagaryadaviitk/desktop-companion/blob/v2026.12.02/CODEX-INSTALL.md)

## Upgrade an existing Mac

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
