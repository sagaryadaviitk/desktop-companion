# Desktop Companion

Desktop Companion connects a Mac’s local ChatGPT or Codex chats to a paired phone browser. Find projects and chats, start a conversation in a selected project, send text and photos, manage queued messages, and respond to supported questions and approvals. View progress, recorded file changes, images, graphs, and interactive shared reports from the same chat.

For the current features, install from GitHub `main`. Start with the [setup guide](SETUP.md) and [destination-Mac acceptance checklist](COMPATIBILITY.md). If you want Codex to walk through an installation, give it the [Codex installation handoff](CODEX-INSTALL.md). Each Mac keeps its own settings, history, pairing, and tunnel.

Use the [update table](#after-pulling-an-update) for an existing installation and [release notes](RELEASE_NOTES.md) for changes by version. The published `v2026.12.03-rc.4` ZIP is an older snapshot. The current Send, Archive, and Phone access changes described here are on `main`. [GitHub Releases](https://github.com/sagaryadaviitk/desktop-companion/releases)

## Responsive updates and recovery

On macOS a visible busy chat can wait for a session file change. After a short delay (160 ms, increasing for repeated writes without a visible change), the Mac waits up to 1.05 seconds for a write before refreshing the transcript and controls. Only four requests can wait at once. A file change triggers a fresh read and never counts as a delivery receipt. Without notifications, active chats refresh after 750–1,000 ms. Idle chats refresh after one second on the shared desktop server or three seconds on the legacy connection. The workspace checks every 2 seconds in Working, every 5 seconds on the other list views, and every 15 seconds inside a conversation. Hidden/offline views pause and resume with a fresh check. A dropped connection or HTTP 502, 504 or 530 during a visible chat, list, session or status read can trigger one retry after 150–300 ms within the same eight-second timeout. The browser skips this retry when offline, hidden, rate limited or given a Retry-After header. Failed polls use capped exponential backoff with equal jitter (up to 30 seconds), honoring bounded server `Retry-After` guidance. The browser never automatically resubmits a Send, approval, or uncertain command.

When switching chats, the browser can show a preview while the Mac checks for updates. The tab remembers up to 24 messages and file references per chat for six recent chats for up to five minutes. Locking Companion clears these previews. On a first visit, a recent chat can display up to 1,200 characters of the latest text from the inbox while loading the transcript. Longer lists share a limit of 40,960 extra characters. You can draft while waiting. Previews cannot acknowledge unread messages, send commands or answer requests. The Mac reuses public message pages for up to 30 seconds only when the complete history revision matches. Live state is checked separately.

After pairing is verified, a reload can show up to 40 recent chats marked **Updating…**. One display-only snapshot in browser tab session storage contains titles, project labels, timestamps, pinned flags, identifiers and text excerpts. Its serialized size is capped at 48,000 characters. The app ignores snapshots five minutes or more old and clears them on sign-out. If session storage is unavailable, the inbox still works. A new tab can receive ten short previews from the last minute of normal Mac inbox reads during the pairing check. No background transcript downloads or additional media files are needed. When both previews are unavailable the first list waits for the Mac.

The inbox displays recent chats independently of live Mac status. On a phone, each page shows up to 40 more conversations. Search, filters, and **To reply** check the full history. Clearing a search returns to the recent pages you had open. A failed first read shows **Try again**. The opening screen always offers **Reload page**. If a required script fails or takes more than eight seconds after the startup guard loads, a visible, online page retries once and preserves the requested chat or media link. A second failure leaves the reload action available. A fully cached page from an older release may need a manual reload to pick up the guard. Leaving the page cancels pending refresh reads. Sending and approval requests keep their own acknowledgements.

Inbox reads use the desktop history indexes when available. Overlapping first-page requests share results for up to three seconds while source files and receipts are unchanged. A complete desktop item revision lets the Mac reuse the matching preview and last activity time for up to ten minutes in memory. Older formats use a one-minute limit for indexed update ordinals or recalculate the result. Two sets of redacted plans and file changes can be reused for up to 15 seconds when their revisions still match. The Mac rechecks active turns, pending questions, queued messages and live controls separately.

To investigate a delay, open **System status** and check **Conversation history**. It shows available space on the Companion volume and timing for up to 20 inbox reads from the last ten minutes across both listeners. These timings measure work on the Mac before response encoding. Network transfers and browser rendering take additional time. Timing samples live only in memory and contain no chat details.

Connection interruptions preserve the last conversation and unsent draft. If the browser loses the gateway connection, sending remains disabled until it reconnects. A reachable gateway can still queue a message when live desktop controls are unavailable. GET requests time out after 8 seconds.

The native app reads status through a local-only HTTP endpoint, with a bounded process fallback when the web service is unavailable. Active status refreshes every 2 seconds, inactive status every 15 seconds, and failures back off with jitter. Readiness checks do not enumerate active chat owners. Concurrent observational reads share short-lived results (750 ms for execution observations, 1 second for component snapshots), retain their original timestamps, and are invalidated after authenticated writes. The status check waits up to 550 ms for desktop activity probes. While a slower probe is outstanding, the inbox can keep a previously observed **Needs reply** count for up to 20 seconds. Opening a chat fetches its current requests. Authorization and command preflight always use their existing live checks. Supervisor failure recovery also adds jitter while retaining its retry budget and circuit breaker.

Use the [update table](#after-pulling-an-update) to apply a release. Setup/doctor and documentation changes alone do not require restarting a working service or rebuilding the native app. Per-Mac configuration and pairing stay local.

### Chat connection and large activity snapshots

**Sync with Mac** opens the selected chat once and waits up to 15 seconds for fresh owner confirmation, showing **Syncing with Mac…** while waiting. After one confirmed connection, explicitly selecting another chat in the same phone tab opens that chat on the Mac once if needed. Reloading the page or signing out clears this preference. Background polling never opens chats. Switching chats or signing out cancels the confirmation; a failed or uncertain open is never automatically replayed.

A verified, resumed desktop owner is connected even if its activity snapshot is too large or temporarily unreadable. The button disappears in that case, while activity is explicitly unknown. Queue and verified model controls remain available. Send and live approvals require fresh state checks. Oversized activity observations retain the 32 MiB frame limit and use a bounded, per-owner 30-second cooldown to avoid repeatedly serializing a huge history. This cooldown never substitutes for action preflight.

## Internal approval reviews in the chat list

Guardian approval-review sessions are excluded from Companion catalogs, unread counts, project totals, and live-status candidates. Both current `guardian_review` metadata and older Guardian subagent sources are recognized. Delegated subagents without an agent path are classified from desktop source metadata and remain available under **Subagent chats**. User, automation, and agent-created main chats remain visible; titles do not determine visibility. Desktop history is retained read-only, including direct diagnostic access to review sessions.

## Install on a second Mac

Clone the public repository at `main` for the feature set in this guide. If you need an offline source bundle of the same code, create one from the reviewed checkout. [Source and bundle instructions](SETUP.md#update-validate-and-export)

1. Follow [prerequisites and interpreter selection](SETUP.md#prerequisites) first. You need a compatible, signed-in desktop app with local history, Python **3.11+**, Git/GitHub CLI and Apple command-line tools for the native app. Raycast is optional; Finder can open `~/Applications/Desktop Companion.app`. The default desktop bridge uses the Python standard library. The optional shared-server connection uses a pinned WebSocket client. Node **24** is only for JavaScript tests.
2. In the terminal where you selected `COMPANION_PYTHON`, choose a permanent source location.

```sh
mkdir -p ~/Projects
cd ~/Projects
git clone --branch main https://github.com/sagaryadaviitk/desktop-companion.git
cd desktop-companion
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" manage.py setup
```

For ordinary question replies, [enable the mobile answer reader on each Mac](SETUP.md#mobile-question-replies) with `"$COMPANION_PYTHON" manage.py enable-mobile-answers`. Open a new local Codex chat to test it.

Doctor checks local prerequisites, the required history columns and CLI queue support. It does not certify sign-in, live owner/protocol compatibility, phone delivery, or lock/lid behavior. If both ChatGPT and Codex apps are installed, explicitly choose the app before these commands; see [SETUP.md](SETUP.md#install). For an installation without the native control app, use `manage.py doctor --without-app` and `manage.py setup --without-app` instead.

Setup prepares local configuration and builds the native app; it **does not install or start a background service**. After reviewing [background installation and security recovery](SETUP.md#background-installation-and-security-recovery), opt in with:

```sh
"$COMPANION_PYTHON" service.py install --background-install-approved
"$COMPANION_PYTHON" service.py status
curl --fail http://127.0.0.1:8765/healthz
open "$HOME/Applications/Desktop Companion.app"
```

The installation flag records operator intent, not an IT exception. Keep the source folder in place. `manage.py setup --without-app` skips the native build; use the [CLI pairing instructions](SETUP.md#pair-without-the-native-control-app) if needed. Setup does not change power, password or Locked Use settings.

3. For remote phone access, follow the complete [Cloudflare and pairing recipe](SETUP.md#phone-access). You need your own Cloudflare account, a domain configured there, a hostname you control, and a separate tunnel for each Mac. The gateway listens on loopback; never point a public tunnel at the unauthenticated local dashboard.
4. Complete the [destination-Mac acceptance checklist](COMPATIBILITY.md#destination-mac-acceptance-checklist). Check local health, anonymous public **401**, paired-browser delivery exactly once, and photos/queue/approval paths separately. Keeping the Mac awake and operating native apps while locked require independent checks.

## After pulling an update

These Git commands apply to cloned repositories. For a source ZIP, follow [the bundle upgrade guidance](SETUP.md#update-validate-and-export). Run them from the clean installation branch in the permanent source folder on **that Mac**. If your existing install is checked out at a detached tag, create a local installation branch at that tag before fast-forwarding. If the fast-forward fails, check the branch history before applying the update. First run `git status --short`; if it reports changes, preserve that work before switching branches or pulling. Select the same supported `COMPANION_PYTHON` as in [SETUP.md](SETUP.md#prerequisites) in each new terminal. Append `--without-app` to doctor when the native app was skipped. Then:

```sh
git fetch origin main
git merge --ff-only origin/main
git log -1 --oneline
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py' -q
node --test tests/test_*.cjs
```

Apply only the action required by the changed files or the release note below. Avoid a full-system restart for every pull: it closes established phone-tunnel connections.

| Change pulled | Action on this Mac |
| --- | --- |
| Documentation or tests only | No runtime action. |
| Static assets in `web/` | No service restart. Refresh the browser when its draft/photos are safe. |
| Python HTTP/desktop bridge | `"$COMPANION_PYTHON" service.py restart-web`; the tunnel and awake guard stay running. |
| Native Swift or `build_app.py` | `"$COMPANION_PYTHON" build_app.py`, then reopen Desktop Companion from Applications or Raycast. |
| Supervisor behavior in `service.py`, or intentional machine configuration changes | One coordinated `"$COMPANION_PYTHON" service.py restart`. |
| LaunchAgent definition, startup guard, Python path or login-log location | `"$COMPANION_PYTHON" service.py install --background-install-approved` updates the approved job and restarts it once. No additional `restart` is needed. |
| Optional Cloudflare outage page | Follow [its separate deployment instructions](cloudflare_fallback/README.md) for this Mac's hostname. |

When an update changes both supervisor behavior and its LaunchAgent definition, use the installation action once; it covers both changes.

### One-time upgrade from `999f022` or an older recovery service

The recovery-hardening release `3f10e4f` (#8), included with media review in `21499f3`, changes both the supervisor and the installed LaunchAgent definition. Existing installations that have not applied that definition must run this **once after pulling**:

```sh
"$COMPANION_PYTHON" service.py install --background-install-approved
"$COMPANION_PYTHON" service.py status
```

This replaces the existing approved Companion job and briefly disconnects this Mac's phone tunnel. `restart-web` or `restart` alone cannot rewrite the old job definition. This release has no native Swift change, so it does not require rebuilding the native app. Later documentation-only pulls do not require repeating the installation.

Keep this Mac's `config.local.json`, `.state/`, hostname, tunnel credentials and pairing. An existing installation does not need to run `manage.py setup` or reconfigure its hostname just to apply this update. The approval flag expresses operator intent; it does not grant a security exception.

After the applicable action, check `"$COMPANION_PYTHON" service.py status`, both local health endpoints, and **System status**. An anonymous request to **this Mac's** public `/api/chats` should return **401**. Verify an actual paired-phone message separately if command-delivery behavior changed. A green health panel is not an end-to-end delivery test.

### Shared code and per-Mac network settings

Recovery isolation and safe startup are general improvements for every Mac. Proxy settings, corporate security policy, certificate trust, Cloudflare client installations and any approved network-specific adjustments belong to the individual Mac. Pulling source does not install Zscaler or apply another Mac's network settings. A Mac without Zscaler does not need the managed Mac's Zscaler investigation or policy changes.

Keep machine-specific diagnostics in ignored/private local files. Never copy them into shared configuration or apply a managed-network workaround to all Macs. [CONTRIBUTING.md](CONTRIBUTING.md) covers feature worktrees and PRs; [SETUP.md](SETUP.md) covers independent installation and troubleshooting.

## Everyday use

### Send, queue, and Archive

- Tap the composer arrow on an idle chat to send. Companion attempts a direct start if the Mac confirms a writable owner. When the chat is working, has earlier queued messages, or the live connection is unavailable, Send joins that chat’s native queue. Other chats continue independently.
- For new ordinary sends (including first messages and photos), the Mac records a pickup request alongside the verified queue receipt. It waits for recorded work to finish and checks the exact chat and queue IDs again before asking the running desktop to open that chat, or resuming it through its existing shared server. It never creates a second execution server. Automatic pickup pauses for unrelated or edited items. Attempts back off with jitter, up to five per item per desktop process within 24 hours. A web restart retains the attempt count. An unresponsive desktop can still leave a message queued. Do not send another copy.
- **Queued on Mac** confirms storage. Confirm delivery when the message appears in the conversation. On the tested standard Mac launch the live owner refused the connection, so idle delivery used the desktop queue and took a few seconds. [Measured behavior and test scope](COMPATIBILITY.md#december-3-standard-desktop-check)
- While you type a queued follow-up, the phone can ask Companion to prepare an empty queue client for up to one minute. The request contains no draft text, photos or chat ID. The next text or photo queue submission can reuse this client once. Sending starts before the conversation is redrawn. Acknowledgement wakes the conversation refresh immediately. Codex controls when it picks up the message.
- While a reply is in progress, the same arrow queues a follow-up for after the current reply. The composer explains when it will run. To stop the current reply, use Stop in the desktop app.
- Swipe an eligible idle main chat from right to left on the chat list. Tap **Archive** to open the confirmation, then confirm. With a keyboard, focus the card and press Left Arrow to reveal Archive. The dialog waits for the saved result and shows **Chat archived** or an error in place. If the desktop still has the chat open and declines the archive, use Archive on the Mac. After a connection interruption, **Check status** checks the original request. Find archived chats under **Projects & filters → Archived** and restore them on the Mac.

### Videos in chat

Open a video from its conversation. The in-chat viewer supports playback, seeking and download. Project videos linked from an approved output folder stream from their original files on demand. Prefer those links for new work to avoid saving another copy. See [Images, reports, and files](#images-reports-and-files).

The standalone Media review library and its listing API have been retired. Existing `/media?item=…` links still open the requested clip, including its captions when present. The old `/media` bookmark returns to chats. If a script previously checked `GET /api/media`, use an authenticated `GET /api/media/<id>/info` for the published video and validate its versioned links. For a standalone image, check the returned poster URL directly. The phone checks pairing before fetching a clip. Opening the inbox never reads the private snapshot index.

Existing publishing scripts can still use `media.py` for an explicitly selected, fixed version. That command stores private snapshots under `.state/media/` and returns a direct review link. On compatible Mac volumes, it uses copy-on-write clones. Other sources use a streamed copy. Existing snapshots remain available to earlier links. Each Mac keeps its own files.

Media responses are streamed with byte ranges for seeking, carry private/no-store headers, and are reauthenticated on every request. Signing out or revoking a browser prevents subsequent media reads. It cannot erase bytes already downloaded to that browser. Keep browser pairing, TLS, and origin checks enabled when extending these routes.

### Images, reports, and files

Open a chat on a paired phone to see its generated images, attached photos, and linked files. Shared reports open as interactive HTML. Saved browser snapshots are optional. A desktop browser attachment with an actual HTTPS destination can open the original site on your phone.

To attach a local HTML report or another supported file, run this in the installed Companion folder. The optional preview URL connects an existing loopback link in the chat to the shared report on mobile. For a touch-friendly report, include a device-width viewport and controls sized for a finger. Companion serves the authored HTML and preserves its layout.

```sh
"$COMPANION_PYTHON" manage.py share-response --chat "$CHAT_ID" \
  --file "/absolute/path/to/report.html" \
  --preview-url "http://127.0.0.1:8000/report.html"
```

The returned link opens through the configured phone gateway. The Mac keeps the selected file in its private response store, up to 32 MiB per file. HTML can use inline styles, scripts, and embedded images. Use repeatable `--asset` arguments for local stylesheets, scripts, and images. PDFs, office files, images, audio and video are also supported. For larger videos, link the original in [an approved output folder](#automatic-chat-outputs-on-this-mac). External images in Markdown have a tap-to-open link.

### Automatic chat outputs on this Mac

On a fresh Mac, run `manage.py setup --with-movies` using your Companion Python to allow supported assistant-linked files under `~/Movies` for all paired browsers. This is optional. It streams originals and leaves existing folder policies unchanged.

To make existing and future assistant links work on paired browsers, create a private `.state/chat-outputs.json` in the installed checkout. Replace the sample folder with a dedicated output directory. Only include folders whose linked files you want every paired browser to see.

```json
{
  "folders": ["/Users/example/Projects/Reports"],
  "browser_snapshots": false
}
```

Use absolute paths without symlinks. Keep this file owned by the service user and set its permissions to `600`. Removing a folder revokes access through automatic links. The service rechecks the saved assistant message, file identity and folder on each request. Hidden paths, sensitive names, hard links and unsupported types are excluded. The browser cannot list folders or request an arbitrary local path.

Tap a picture in a reply, the chat file list, a queue item or a draft to preview it. Use **Close**, browser Back or Escape to return. Zoom with the controls or pinch, then drag to pan. **Fit** restores the full picture. The arrows move through the images in the current group. The download icon saves a private file. Audio and video play on demand with seeking. Tap cloud files to fetch them through the Mac. Self-contained HTML works directly. Use `share-response` with `--asset` for reports that need separate resources. Deleted files need to be restored or regenerated. Supported queued photos can be previewed independently of whether the queue item can be edited.

Set `browser_snapshots` to `true` to include saved browser screenshots attached to the chat. They can contain private page contents. A snapshot shows what was recorded. Interactive sites require a reachable URL and may require their own sign-in.

### Phone access and pairing

Open **Desktop Companion** from Applications or Raycast. It shows the web server, desktop connection, tunnel, battery/lid state, unattended settings, pairing-code history, and browser sessions. It can start or restart the installed service even if the dashboard is unavailable. Closing the control app leaves the background service running.

The local dashboard is <http://127.0.0.1:8765>. Phone access uses the hostname configured for that Mac and an authenticated gateway on loopback port 8766. Open **Phone access → Create new code**, enter the code in your phone browser, and bookmark that Mac’s HTTPS address. Expand **Active codes**, **Recently used codes**, or **Recently revoked codes** as needed. **Expired codes** appears when applicable. Paired devices are grouped under **Active browsers** and **Previous browsers**. Pairing codes are one-use and expire after five minutes. Browser sessions default to seven days; in **Phone access → Default browser duration**, choose 1–365 days or **Never expires** for future pairings. Each Mac stores its own setting. Changing the default preserves existing browser expiry dates.

Under **Phone access → Active browsers → Change expiry…**, set an active browser's expiry to a duration from now or **Never expires**. Refresh that browser before its previous expiry to receive an extension: the Mac cannot update an offline browser's cookie. Expired or revoked browsers must pair again. Never expires removes Companion's scheduled token expiry; its persistent cookie is renewed for a year on authenticated requests, and the browser may independently clear or limit cookies. You can revoke either kind of session immediately from the Mac. Duration changes use the native Mac controls; a paired remote browser cannot extend its own access. Code/token values are never recoverable from history.

### Conversation and chat list

On the phone:

- **Recent** sorts by the latest recorded action in each chat. Unread badges never reorder the list. Search and project/folder filters include all available local chats; archived and subagent chats have separate filters.
- The device icon returns to Home. A blue dot marks **unread** chats. Each card shows the project or folder and the current status. **Question** and **Approval** take priority when a response is needed. **Needs reply** means the Mac has a pending request whose type is not yet available in the list. **In progress** indicates live activity and **Last seen working** means live confirmation is pending. Today’s chats show the time and older chats show the date. Empty filter counts stay hidden.
- The Mac battery and weekly allowance stay visible across the inbox and conversations, including while typing. Inbox filters stay available during search. The gear opens browser settings and the three dots beside the chat title open chat options.
- The conversation header shows the project and turn status. Tap the folder to search loaded files, links, generated images and message photos. Load earlier messages to include older attachments. The list uses references for message photos and generated images. If a temporary clipboard PNG is missing, Companion checks a bounded part of the matching local session for an embedded user image with the exact turn and attachment path. It keeps only file offsets in memory. Expired attachments without a match remain unavailable. When you scroll up, **Latest messages** appears at the bottom center above the composer. Tap it to resume following the conversation. Open **Chat options** for **Details**, Mac status, usage, refresh and settings. **Changes** appears when the Mac recorded a file patch. Details contains the saved plan and any previous queue versions. On phones the newest 24 messages appear first. **Load earlier messages** reveals older batches. The back arrow returns to the list even during a slow refresh.
- Completed replies group earlier text progress updates into an expandable row. Open the row to read or copy them. Live updates, questions and files stay in the conversation.
- In **Changes**, very large sets of patches can show just the file name and recorded status. Companion limits preview processing so that generated files cannot hold up the conversation. Open the full change on your Mac.
- Use the filter button beside search for projects, archived chats and **Mark seen**. Tap the active filter below search to clear it. **Load more chats** is at the end of the list.
- **New chat** floats over the bottom right of the inbox. The list scrolls past it, and the button hides while the search keyboard is open. Choose a project from the picker, which lists recent projects first. Leave **Model** on **Mac default** or choose a model for this chat only. Add a first message or photos, then press **Start chat**. If the picker fails, **Retry projects** reloads destinations without sending anything. The initial name comes from the question; a photo-only chat starts as “Photo question.” The Mac verifies an explicit model choice before sending or queuing the first message. Desktop permission defaults still apply.
- The project picker uses the current project when opening a new draft. It cannot silently fall back to Personal if that project is unavailable. Existing drafts keep their selected destination and model. If a model is unavailable, choose a replacement before starting the chat. The Mac project and folder are verified before delivery. Start chat opens that conversation and delivers its first question through live controls or its native queue. Acknowledged questions do not reappear as drafts.
- **Chat options → Rename chat** updates the saved desktop name. The same menu offers **New chat in this project** and **Copy chat link**; copied phone links still require a paired browser.
- Paste a photo directly into the message box, or use **+ → Paste photo / Choose photos**. Tap a thumbnail to preview it or the × on its top-right corner to remove it. Swipe down beside the photos to dismiss the keyboard in a new chat or a reply. The menu shows how many of the three photo slots are in use.
- Queued messages show photo counts/previews with **Send now** when the Mac confirms the chat is idle and ready, plus **Edit** and **Delete** for supported text and Companion photos. Editing keeps the same entry/client identity, position and photos. Deletion has a review step. Requests check the displayed revision and re-read native contents before mutation; lost acknowledgements are never automatically replayed. Edit/delete preserve the last observed version under **Details → Previous queue versions**, where **Copy to draft** restores text/photos without sending. Replacing an existing draft asks first. Confirmed backups older than seven days are removed during a later queue change; uncertain recovery stays until reviewed. Unsupported attachments still require the Mac.
- Native concurrency limit: queue update/delete have no atomic content precondition spanning the preflight and mutation. Two simultaneous Mac/phone edits can still race; avoid editing the same entry on both devices at once. Saved versions preserve what Companion observed, not an unseen intervening Mac edit. This is an optimistic native-API integration, not a transaction or CAS guarantee. **Send now** verifies and removes the queue entry, then rechecks that the chat is idle and sends with the original client identity. If the chat changes after removal or delivery becomes uncertain, the saved recovery item remains for manual review and is never resent automatically.
- A submitted message appears immediately with **Sending to your Mac**, then **Accepted by Mac · Syncing conversation** after verified Send acknowledgement. It merges into saved history only by the exact desktop client message ID. Queue entries stay in the queue panel; rejected or uncertain requests keep the draft. This feedback is local to the current browser tab and never sends another command. Only in-flight sends block Reload app; accepted receipts waiting for history in another chat do not.
- **Working on your Mac…** appears at the end only for a recently confirmed active desktop turn. The open conversation refreshes independently (750 ms while working or syncing, 1 second when idle on the shared server, 3 seconds on the legacy connection), with no overlapping polls and no reads while hidden. Conditional reads recheck live controls but omit unchanged transcript bodies.
- Opening a chat also checks the selected local session and its available desktop owner for newer public messages while the saved history index catches up. Reopening a chat starts at the latest message and follows late photo/layout changes. Deliberately scrolling into history or loading earlier messages pauses following; **Latest messages** resumes it.
- A confirmed send clears only the submitted text and photos. New text typed during the request remains. Photo acknowledgements compare normalized image bytes; an uncertain result keeps the draft and never automatically resends it.
- **Questions for you → View & reply** offers the saved choices and a free-text answer. **Connect & send** can open the exact conversation on the Mac and recheck its owner. A question needs a live recipient. If the Mac can’t receive the answer, the draft stays in this browser tab and the panel explains how to retry. No answer goes into the ordinary follow-up queue. The original question stays in the transcript. A receipt below it identifies confirmed replies even after reload. Older queued replies stay available for review.
- A structured answer or recorded skip removes only its own question. If you continue the same turn by sending a regular text reply, earlier ordinary questions in that turn leave **To reply** and the open form. The original messages remain in history. This does not submit answers, grant approvals or dismiss questions asked later. A skip kept only in a desktop window cannot be observed until the Mac reports a change.
- When the desktop refuses live control, the asking agent can run `python3 manage.py wait-for-replies` in the installed Companion folder, from the same local Codex turn after asking a question. This optional command uses the current `CODEX_THREAD_ID` and the local server on port 8765. It waits up to 120 seconds by default (`--seconds 300` extends that window). Keep the command running while answering. The agent reads the structured result as tool output. This can leave the original question visible in the native UI. The phone confirms only after the reader has printed and acknowledged the reply. Installing Companion alone does not start a reader in every chat. No automatic hook, desktop relaunch or permission change is required. Use this only for ordinary questions. A tool result cannot grant a permission or replace a required approval.
- **Requests from your Mac → Review** displays live command, network, file-change, extra-permission and app/tool approvals, plus native runtime questions. The home list marks these chats **Needs response** and includes them in **To reply**. Review the command, working folder, complete patch or exact requested permissions before choosing a response. Conversation and turn scopes are explicit; no approval is automatic or queued as a follow-up message.
- Approval responses go through the running desktop owner's existing request handler, with a fresh owner/request/content check, exact typed request ID, a persistent cross-browser duplicate journal and a subsequent check that the request cleared. This confirms desktop handling, not successful completion of the approved action. A lost acknowledgement locks that request against automatic replay. Opening/reloading the page never approves anything. The final answered request closes its panel automatically.
- Secure macOS dialogs, passwords, sign-ins, verification challenges, execution-bound confirmations, unsupported forms, permanent grants/policy amendments, and approvals with hidden/incomplete details still need the Mac. Pending requests exposed by the owner are listed with that limitation. A macOS system dialog outside the owner's request stream cannot be mirrored by this adapter. Browser pairing grants access to this approval surface; revoke a paired browser if it is no longer trusted.
- On phones the message box opens to the full width when you start writing. The toolbar keeps photos, model settings, **Expand draft** and Send available together. Use the sliders in the composer or **Chat options → Model & reasoning** to choose a model and reasoning effort. **Apply to this chat** requires a connected owner and verifies the saved setting. If the owner is unavailable, a completed main chat with an empty queue can offer **Review copy** followed by **Confirm & open copy**. This forks the saved history, checks the new chat, project, model and effort, and copies the unsent text. Photos stay with the original draft. Neither action sends your message or changes global defaults. Check Recent after an uncertain result before trying again.
- For an older unloaded chat, **Sync with Mac** opens that existing chat in the Mac app. Companion checks which live controls are available. **Chat options → Open chat on Mac** opens the conversation independently of live control.
- Tap the Mac battery indicator or **Chat options → Mac status** to see a snapshot of CPU across all cores, estimated memory in use, and used and free space on the Companion volume. Tap **Refresh** for another reading. The panel also checks on return to the foreground. A sample can be reused for five seconds. There is no periodic resource polling or stored usage history.
- Memory counts anonymous, wired and physically compressed pages, excluding purgeable pages. Treat it as an estimate. On shared APFS storage, disk usage includes space unavailable to this volume. An unavailable reading stays labeled **Unavailable**.
- Weekly allowance remaining stays inline beside Mac status. Tap it for reset time and freshness details. Unknown or stale usage is labeled accordingly.
- **… → Appearance** offers Light, Dark, and System. System follows the viewing device. The choice is remembered per browser and updates other open tabs on the same origin. System fonts and local assets require no external font or theme service.
- Dark mode follows the desktop reference: charcoal canvas, gray navigation/controls, soft white text, blue user bubbles and primary actions. Project/activity colors stay restrained. Questions use blue; amber and red indicate attention or failure. Translucent web materials are limited to navigation and floating controls; messages and forms stay opaque. Reduced transparency and increased contrast preferences remove those blur effects where supported.
- Mac percentage turns yellow when plugged in without active charging, green with a lightning icon while charging, and red below 20%. Low battery takes precedence over the charging color. Weekly remaining allowance is green above 25%, yellow from 11–25%, and red at 10% or less. Stale readings use neutral colors.
- **… → System status** shows a live system map, component-ready count, linked connection path, and supporting services. Tap any node for its current check, or expand **All component details**. Checks refresh every 15 seconds only while visible; unchanged checks keep the same node elements and focus. Interrupted checks are marked as last known. Recovery controls remain in the Raycast app on the Mac; an unreachable service cannot be restarted through its own web page.
- **Public phone access** checks the protected HTTPS route. **Paired inbox** separately checks for a visible paired browser that rendered a fresh list within the last minute. It shows **Unconfirmed** with no recent report, **Loading** during startup and a warning for a stale build, a failed refresh or an opening that goes unconfirmed for 20 seconds. A browser that cannot reach the Mac cannot report the failure. Reports are temporary, contain no conversation content and expire when inactive.
- **ChatGPT & live controls** checks whether an existing desktop connection accepts a handshake. Individual chats still check their own controls. A chat can show **Last seen working** from saved history even when its live state is unavailable.
- Sign out is under **… → This browser**, separated from refresh. Signing out clears this tab’s saved drafts and the browser’s access, while desktop work continues.

Shared HTML can include local stylesheets, classic scripts and images. Supply each resource explicitly, relative to the report’s directory. For example, `manage.py share-response --chat CHAT_ID --file report.html --asset assets/report.css --asset assets/report.js --asset assets/graph.png` packages these files into the chat’s portable copy. Stylesheets can reference included images. Network calls, dynamic imports, and links to other local pages require a separately hosted application. Shared documents and archives keep their filenames on download.

User messages, replies and progress updates display seconds when the desktop records an event time. A queued entry shows its queue time. Older records with only minute precision retain it, and a turn timestamp alone cannot supply an individual message time.

## Refresh, updates, and seen state

Scheduler trigger instructions are omitted from the conversation and last-message preview; human messages and assistant reminders/results remain. The reader uses `user.heartbeat` provenance when present. The current history projection omits that metadata, so the fallback requires the complete scheduler envelope, scheduler fields, and absence of a human client receipt. Quoted/fenced examples and ordinary text mentioning heartbeat remain visible. This does not change the scheduler or its execution.

Pull down inside the chat list or reader **when it is at the top** for a soft refresh that keeps drafts and selected photos. From any scroll position, use the gear and **Refresh conversations**, or **Chat options → Refresh**. In a normal browser tab, pulling from the header leaves the browser’s own refresh gesture intact. In an app saved to the **Home Screen**, pulling from the app header reloads the **entire page**, even when the reader is scrolled. It uses the same draft storage and active-operation checks as Reload app, and keeps the current chat URL. The gesture says **Release to reload app**, distinct from the panel’s soft refresh. HTML and private API responses use `Cache-Control: no-store`. Browsers can reuse scripts and styles for one day only when requested with the exact build version. New builds change those URLs. There is no offline service worker. Soft refresh shows a spinner and completion tick; a full reload restarts the page and its connection screen. **… → This browser → Reload app** reloads the interface; it restores saved drafts without a prompt. Reload pauses during active operations or if a draft cannot be restored.

Optional vibration is requested only where the browser supports the standard API. iPhone Safari/WebKit does not support it, so Home Screen mode cannot promise native refresh haptics; see [Vibration API support](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/vibrate#browser_compatibility). Mobile headers and composers use solid backgrounds with safe-area spacing. The DC button and Projects & filters have larger touch targets, and photo uploads re-anchor the current text selection without stealing focus. Physical iPhone keyboard/caret rendering still requires a device check.

When the keyboard is open, swipe down on conversation text or beside an attached photo to dismiss it. This gesture only dismisses the keyboard: it preserves the draft/photos and does not also refresh or reload. Text selection, links/buttons, code/table interactions, upward/horizontal gestures, other dialogs and pinch zoom retain their own behavior. The arrows/checkmark bar above an iPhone keyboard is supplied by iOS; it is not a Companion toolbar or removable through page CSS. Its checkmark remains another way to dismiss the keyboard. Standard web vibration is unavailable in iPhone WebKit; browser-native refresh haptics are not exposed to this Home Screen app.

HTML stamps a frontend build into every asset URL. Visible polling, foregrounding, and refresh compare it with the server. An outdated idle tab reloads once per new build. Drafts, uploads, active operations, focused inputs, and dialogs prevent automatic reload; an update banner lets the user choose when to reload. The server rejects mutations from a known obsolete frontend before submission. Pages restored through Back/Forward fetch fresh data. There is no service worker or offline asset cache. Tabs opened before this mechanism was installed need one full reload to acquire it.

Seen receipts refer to the exact revision displayed at the visible reader’s end. Hidden readers, older history, and open dialogs do not mark newer replies seen. Stale catalog responses cannot undo a same-revision read acknowledgement. Validation/persistence is serialized across paired browsers in Companion’s own store. The desktop databases are never modified.

Working status comes from a bounded snapshot of the running desktop owner. A fresh observation of active work shows **In progress**. When only the saved turn is available, the Working list labels it Last seen working. An unavailable live status is shown as **Status unavailable**. Send checks the live chat state again immediately before delivery.

## Running and recovery

The core uses the Python standard library and the native Swift app. The optional shared-server transport loads its pinned WebSocket client only when used. Recovery runs in the existing supervisor. Photo RPC capability is checked lazily on first use using the installed CLI's read-only schema generator; a successful result is reused.

The supervisor checks both loopback listeners every ten seconds, with a two-second limit per request. Three consecutive failures restart only the web process through its existing bounded backoff; the tunnel and awake guard keep running. Health checks verify the child PID and detect a command stuck for two minutes without waiting for its journal lock. Uncertain command records survive the restart and are never automatically replayed. Runtime RPC deadlines include both pipe writes and reply reads, including large Unicode inputs.

Missing or inaccessible tunnel executables and missing local credentials use a repair exit code, pausing that component instead of retrying them as network outages. After repairing the approved installation, use **Reconnect tunnel**. Normal network interruptions keep retrying automatically, and macOS joining a saved Wi-Fi network triggers the existing reconnection path.

Apply the [update table](#after-pulling-an-update) for the components that changed. Enable the battery helper separately through **Unattended mode → Apply settings…**, using the standard macOS administrator prompt.

Python 3.11+ is required; the legacy bridge uses the standard library. Shared desktop control uses one optional pinned WebSocket client. Select `COMPANION_PYTHON` using [SETUP](SETUP.md#prerequisites) in each terminal. From this folder:

```sh
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" service.py status
"$COMPANION_PYTHON" service.py restart-web
```

The explicitly installed per-user LaunchAgent starts at login and supervises the web server, idle-sleep guard and optional tunnel. It checks desktop-app availability for status but never opens or relaunches ChatGPT. Use **Restart service** in a component's native recovery controls, or `restart-web`, after Python/web-server changes: it replaces only the web server and its authentication gateway, preserving the tunnel and awake guard. A crashed web server recovers independently with increasing backoff. The server and awake guard retry after 3, 6, 12 and 24 seconds; a fifth consecutive rapid failure pauses recovery. A minute of runtime resets that component’s failure budget. Missing-runtime/configuration exit codes pause immediately. Explicit **Restart service** resets the web budget after the cause is repaired. Static web assets need no process restart. Use `"$COMPANION_PYTHON" service.py restart` only for explicit full-system recovery or supervisor/configuration changes; it stops and recreates the whole group, including the tunnel.

An awake-guard failure recovers independently and leaves the web server and tunnel running; once paused, repair the cause and request a full restart to reset its budget. An exited tunnel controller retries after 30, 60, 120 and 240 seconds, then every five minutes, so a temporary network outage never exhausts recovery. Permanent local exit codes and missing, inaccessible or invalid executables pause immediately instead. An explicit tunnel reconnect resumes it after repair. Child spawn errors are contained to the affected component. Recovery notices use fixed component labels in private `~/Library/Logs/Desktop Companion/` logs, separate from the source checkout. A debounced network watcher accelerates recovery of an absent connector after connectivity changes; it preserves a live controller so interface metadata changes cannot discard established edges. When both the network interface check and edge DNS indicate the Mac is offline, the supervisor defers automatic connector launches while continuing to check connectivity. When edge DNS recovers, the next connection gets a fresh network retry budget. A permanent local failure still requires repair. The public watchdog preserves registered edges during failed probes. It checks again three seconds after the first failed probe, then returns to its normal 20-second interval. With no registered edges, it allows five minutes of continuous public failure before requesting recovery; an anonymous HTTP 200 still stops access immediately. TLS verification stays enabled. Network outages still need the underlying connection to recover.

Credential-free lifecycle records in private `.state/tunnel-events.jsonl` distinguish supervisor starts, connector exits, network-change decisions, watchdog recovery, and public health transitions. They rotate at 256 KB with one previous file and accept only fixed event names, numeric process/status fields, and known reason codes. Raw connector logs are retained between attempts instead of being overwritten on every retry. Neither file is included in a source export.

A public health warning does not always mean the tunnel disconnected. `public_degraded` with status `0` means the HTTPS probe did not complete; with registered edges and unchanged connector/controller PIDs, this is a public-reachability uncertainty, not evidence of a connector restart. A subsequent `public_ready` with status `401` confirms that probe recovered. Keep the warning visible while reachability is unverified, and inspect connector exits, edge registrations and public probes separately. A registered edge alone does not prove that a phone request succeeded.

Full-group restarts always close established tunnel connections. A network may preserve an existing connection while resetting a fresh handshake, so repeated group restarts can worsen an intermittent outage. Use web-only recovery when appropriate and retain the actual machine's failure evidence privately. TLS inspection observed on one managed Mac does not establish a fault on another Mac or, by itself, explain a reset.

For foreground debugging, stop the installed service first so copies do not compete for ports. Unlike the login service, a direct server launch uses the terminal PATH; add the configured desktop app’s bundled CLI directory before starting it:

```sh
"$COMPANION_PYTHON" service.py stop
COMPANION_CLI_DIR="$("$COMPANION_PYTHON" -c 'from configuration import load; from pathlib import Path; p=load().codex_path(); assert p, "Run doctor and resolve the missing CLI first"; print(Path(p).parent)')"
PATH="$COMPANION_CLI_DIR:$PATH" "$COMPANION_PYTHON" companion.py
```

After reviewing the security requirements, use `"$COMPANION_PYTHON" service.py install --background-install-approved` to explicitly reinstall login startup, or `"$COMPANION_PYTHON" service.py uninstall` to remove it while retaining private state. Rebuild native changes with `"$COMPANION_PYTHON" build_app.py`, then reopen the control app. Machine settings are in ignored `config.local.json`; source-only exports never include it.

## Unattended operation and lock state

Automatic recovery starts after login/FileVault unlock. On an awake Mac, attaching power resumes the awake guard and returning network connectivity resumes phone access without reopening the control app. While macOS is fully asleep, Companion cannot poll power or Wi-Fi; it resumes after a system/hardware wake. Charger/lid/network wake behavior must be checked on each Mac. Companion does not add periodic wake timers, alter firmware wake settings, enable automatic login, or bypass FileVault. The small root-owned power helper below is the additional macOS background item needed to manage the closed-lid sleep override safely.

Open **Unattended mode** on the Mac, choose your settings, then select **Apply settings…** and authenticate with macOS. The app never reads or stores the administrator password. A new installation keeps the original 20% cutoff until you change it.

- **Prevent Mac sleep** runs the background service’s `caffeinate -is` guard. Switching this off and applying releases Companion’s guard and removes its closed-lid helper. Other apps may still hold sleep assertions.
- **Allow sleep below 20% on battery** releases the guard and the managed closed-lid override below 20% while unplugged, or if the power reading is unavailable. The guard resumes at 20% or on charger power while macOS is awake. With the cutoff off, both stay active at any battery level, even if telemetry is unavailable. **The battery can drain completely.** The phone still warns below 20%.
- **Keep working when the lid is closed** installs a root-owned macOS helper. It checks every 15 seconds, persists across reboot and also blocks manual sleep while active. Turn this off and apply before uninstalling. With the helper off, closing the lid can put your Mac to sleep even if the idle guard is running.
- **Screen off & lock** remains independent. Screen timers default to 5 minutes on battery and 10 minutes plugged in. **Lock screen now** requires immediate password lock. No user activity is simulated.

The service checks the idle preference every five seconds. Mac status on the phone reports the saved preference and the lid helper’s last verified mode separately. Check **System status** for the actual guard. The helper can run even after the control app or service stops. Companion cannot prevent critical shutdown, depleted power or loss of network connectivity. It does not change FileVault, password requirements or automatic login.

The OpenAI Locked Use component can be current and enabled while an automatic unlock is refused. OpenAI scopes unlock to active trusted Computer Use turns and pauses it after local keyboard/pointer input until a manual unlock. The recovery procedure is to unlock manually once, confirm Locked use is enabled, lock again, and start a fresh native-app test from the phone. Companion cannot override that authorization or promise that it will never require manual recovery. A 2026-10-21 check reproduced the refusal, then successfully read native Chrome after a manual unlock and a new user-confirmed lock. This is a bounded test, not continuous certification. See the [official Locked Use guide](https://learn.chatgpt.com/docs/computer-use#locked-use). Mac status shows the component and last check. Physical lid-close/mobile-data continuity and native desktop access must be checked separately on each Mac. Setup on a second Mac does not apply power or security settings automatically.

## Architecture and safety boundaries

- `companion.py`: HTTP routes and a version-specific read-only history adapter.
- `desktop_runtime.py`: owner-routed IPC for bounded live snapshots, Send/model changes and exact request approval replies; owner-routed Steer and optimistic queue mutation checks. It validates the socket owner/mode, method versions, snapshot source/identity, and turn acknowledgements. It never claims ownership, resumes chats through an independent daemon, or forwards arbitrary caller-selected methods.
- `runtime.py`, `new_chat.py`: read-only account queries and bounded queue, new-chat, rename, and archive APIs. A separate app-server never runs an existing chat. The existing native desktop owner starts the first question after the new chat and its destination are verified.
- `access.py`, `inbox.py`, `photos.py`, `promotions.py`: Companion-owned private stores under `.state/`.
- `web/`: the UI, with separate clipboard, queue controls, new-chat, appearance, status, refresh, update, conversation feedback/scrolling, and Markdown modules. `theme.css` owns light/dark design tokens and common typography; `style.css` retains layout and gesture sizing.
- Native overview health becomes **unknown** immediately after a failed read or after 20 seconds without a fresh snapshot. Historical values remain available; neither green map nodes nor “All components are ready” survive a stale reading.
- `system_status.py`: allowlisted tunnel health and freshness; `control.py` assembles component checks shared by the native app and authenticated web viewer.
- `configuration.py`, `manage.py`, `service.py`, `control.py`, `build_app.py`, `native/`: per-Mac configuration, setup/export, supervision, and Raycast control app.

The native control app uses shared adaptive colors in `native/Appearance.swift` and follows the Mac appearance by default. **Appearance** in its sidebar also offers Light and Dark. On macOS 26+ with a supporting SDK, selected navigation and secondary controls use system Liquid Glass; older systems and Reduce Transparency use conventional controls. Primary actions and content cards retain opaque surfaces for predictable contrast. This does not change the desktop ChatGPT app's appearance or system settings.

The loopback phone gateway requires a configured HTTPS origin, session authentication, exact-origin checks, and CSRF for changes. The tunnel targets that gateway exclusively. Cloudflare terminates public TLS and carries pairing traffic, displayed chat text, photos, and commands; application pairing controls access. Conversation bodies are not end-to-end encrypted from Cloudflare.

An optional [independent outage page](cloudflare_fallback/README.md) can explain a tunnel failure even when the Mac is unreachable. It replaces only failed HTML homepage requests and preserves HTTP 503. API traffic keeps its original route and is never replayed. The source bundle includes its dependency-free builder and tests. The certificate diagnostic can identify TLS inspection on a failing connection; that observation alone does not prove the inspection caused an outage or explain its onset. Keep certificate validation and network security software enabled, and ask IT to verify the approved Cloudflare Tunnel policy on port 7844 when fresh connections fail.

Photo uploads are normalized to bounded JPEGs in the browser and decoded/re-encoded by macOS `sips`. Files live outside the web root with private permissions, session-owned draft access, authenticated reads, three-photo/4 MB message bounds, and a 128 MB store cap. Clipboard HTML/remote image URLs are never fetched as attachments. Text drafts, references to uploaded photos, and submission identities survive a reload in the same paired tab. Signing out clears these drafts. After an interrupted send, **Check previous send** looks up the existing receipt. Only an explicit submission can send a message. **… → Photo storage** lists this browser’s recoverable unsent photos and protected storage usage; removing a draft never removes submitted attachments. Unsubmitted drafts expire after seven days during a subsequent upload, recovering abandoned quota. Sent, queued and uncertain photos never expire automatically. The 128 MB bound remains deliberate: if protected attachments fill it, Companion reports the limitation rather than deleting referenced photos to make room. Submission rechecks and protects files under the photo-store lock before delivering a command.

New-chat photos have a separate browser-owned draft scope. They bind only to the verified created chat. Personal chats use `~/Library/Application Support/Desktop Companion/Chats`, outside the Scripts project. Legacy Personal workspaces are recognized without rewriting desktop databases or moving their files. Creation and first delivery have separate durable checkpoints: a connection retry reuses the created chat, and an uncertain first delivery is never automatically repeated. Reload recovery retains the first question, selected project, uploaded-photo references, and original request identity in the paired tab. Opening a recovered request first checks its receipt.

Commands are durably journaled. Accepted or uncertain submissions are never automatically replayed or silently changed from Steer to Queue. Queue edit/delete retain the last observed version for explicit recovery; their revision checks are optimistic and cannot lock simultaneous Mac edits. **Send now** removes the original queue entry before delivery and retains a recovery item if delivery is uncertain. Question answers use native question IDs and the desktop’s answer envelope; native live request replies use the original typed RPC request ID.

`--read-only` disables mutations, and an alternate `--codex-home` cannot mutate another active home. Cloud-only/other-host chats, secure macOS dialogs and unsupported approval forms, Stop, worktree controls, and sending non-photo files still require the desktop app. App updates may change local schemas/protocols; unsupported integration states fail visibly.

## Validation

```sh
"$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py'
node --test tests/test_*.cjs
"$COMPANION_PYTHON" manage.py bundle --output Desktop-Companion-source.zip
```

Tests use isolated databases and fake desktop protocols. They cover authentication/CSRF, origin/TLS enforcement, read-only history, receipts and races, deduplication, active-turn preflight and rollover acknowledgements, stale queue-content rejection and reversible queue edits, stale status overrides, native screen-timer policies, photo normalization and abandoned-draft recovery, setup/export isolation, two refresh zones, clipboard behavior, draft-safe version updates, project verification, first-message retries, naming, theme persistence, status colors, and component freshness.

Use the [GitHub Checks workflow](https://github.com/sagaryadaviitk/desktop-companion/actions/workflows/checks.yml) for the exact commit you install. It verifies the source bundle, runs the Python and JavaScript suites from the extracted ZIP, and compiles the native app. For paired HTTPS, message pickup, Archive, or a physical phone on Wi-Fi or cellular, follow the [destination-Mac checklist](COMPATIBILITY.md#destination-mac-acceptance-checklist).

### Phone decisions when the desktop owner is disconnected

With the optional [Codex permission hook](SETUP.md#optional-mobile-permission-hook), a new supported Terminal or patch prompt can appear under **To reply** even while the conversation says **Viewing Mac history**. Check the session folder and every line of the command or patch. Tap **Review**, then **Allow once** or **Deny**. All paired browsers that can send commands can review these requests. Revoke unused browsers first.

A response applies only to that pending request. A receipt means the hook returned your decision. It cannot guarantee that the action succeeded. An expired request, a stopped turn or a disconnected hook cannot be answered later. If the hook does not decide in two minutes, the normal desktop flow takes over. Already-open prompts, unsupported tools, secure OS dialogs, sign-ins and verification challenges are outside this path. Ordinary question replies and queued messages cannot authorize actions.

### Read-only notices on mobile

**Check Mac** under **To reply** means a chat needs attention or may be waiting. Open **Review** to see what is known. A live Codex waiting flag can identify an approval or input request even when its details are unavailable. When live requests are unavailable, Companion also checks the latest active turn for a recent, unresolved Terminal escalation under user review. After ten seconds it can show the recorded reason as **May need approval on Mac**. A running command can look the same. This hint clears on subsequent activity, turn completion or after 24 hours. It does not require hook trust, run commands or allow a response. Requests that leave neither a live signal nor a supported history record may be invisible.

### Blender progress

For a running chat monitoring a supported Blender project, Companion shows the percentage in the list and frame counts in the conversation. The estimate uses up to 60 recent frame timings and covers the frame render only. **Frames ready** means all numbered files are present. Encoding and review can still be running. **No new frames** means no recent log update for 90 seconds or Blender exited early. It does not prove a crash.

The reader recognizes the local workflow that tails `work/logs/start`, `work/logs/mechanics` or the paired master and mobile logs, with numbered JPEGs under `work/render` and a frame bound in `source/render.py`. It checks the active turn and project directory, skips ambiguous matches and reads only metadata and bounded text. It never executes project scripts, copies frames or controls the render. Other workflows continue to use the normal chat status.

### Declining a request

**Decline** refuses one live action. **Stop turn** interrupts the current turn. Companion only offers the operations supported by the current request. When a supported hook request cannot show its full details, only Decline is available. It requires the reviewed hook described in SETUP.md. History and waiting notices alone have no live response channel. Neither dismissing a notice nor sending a normal message declines a request.

### Header colors

The Mac battery and weekly allowance show remaining percentages. Green starts at 50%. Blue indicates a moderate level. Battery turns amber at 30% and red at 20%. Weekly allowance turns amber at 25% and red at 10%. Missing or stale readings are gray. The lightning symbol indicates active charging independently of the level.
