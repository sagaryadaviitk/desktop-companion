# Set up on another Mac

This is a local companion for the desktop app’s own chats. It uses macOS APIs and version-specific local protocols. Each Mac runs its own desktop app, history, and Companion service. Use `main` for the features documented here, or verify the source revision included in the bundle you were given. [Release notes](RELEASE_NOTES.md)

## Prerequisites

- **Source** is available from the public [GitHub repository](https://github.com/sagaryadaviitk/desktop-companion) and [tagged releases](https://github.com/sagaryadaviitk/desktop-companion/releases). Anonymous HTTPS cloning works. Each Mac needs its own desktop sign-in and phone pairing.
- **Compatible Mac and desktop app:** the native app declares macOS 13.0 as its minimum, but older OS/SDK combinations are not certified by that declaration. Read the [tested baseline and limits](COMPATIBILITY.md#compatibility-baseline). Install and sign in to the intended desktop app normally, then create or open a local chat. It must provide this adapter's supported local history and native owner protocols; an unrelated desktop app or a cloud-only chat is insufficient.
- **Python 3.11 or newer:** select the actual interpreter below. The macOS-provided `python3` can still be older even when a newer Python is installed. The legacy connection uses the Python standard library. The optional shared connection uses one pinned, pure-Python WebSocket client.
- **Git** for cloning/updating; **Apple command-line tools and a usable Swift/macOS SDK** for building the optional native app. Install Apple tools with `xcode-select --install`, complete any normal setup prompts, and let `doctor` check them. Raycast is optional; Finder or `open` can launch the app.
- **Remote phone access only:** `cloudflared`, your own Cloudflare account, and a domain configured on Cloudflare with a hostname you control. Each Mac needs its own locally managed tunnel and credential. A temporary Quick Tunnel is not the configured, paired HTTPS-origin workflow described here.
- **Tests only:** Node 24 for the JavaScript suite. Node is not needed by the running service.

Install dependencies through your trusted package manager or official installers. If you already use [Homebrew](https://brew.sh), one option is:

```sh
brew install python@3.14 gh
# Only for remote phone access:
brew install cloudflared
# Only for JavaScript tests:
brew install node@24
```

See the official formula pages for [Python](https://formulae.brew.sh/formula/python@3.14), [GitHub CLI](https://formulae.brew.sh/formula/gh), [cloudflared](https://formulae.brew.sh/formula/cloudflared), and [Node 24](https://formulae.brew.sh/formula/node@24). Use installers/package versions compatible with the destination Mac; current Homebrew support can be narrower than the app's declared OS floor. Companion supervises its own tunnel process; do not install an additional `cloudflared` background service for the same tunnel.

Select Python in each new terminal. For the Homebrew example:

```sh
COMPANION_PYTHON="$(brew --prefix python@3.14)/bin/python3.14"
"$COMPANION_PYTHON" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"; print(sys.executable); print(sys.version)'
```

With an official Python installer or another environment, set `COMPANION_PYTHON` to that interpreter's absolute path instead. All Python commands below use this selected interpreter. If you skip the native control app, append `--without-app` to every `manage.py doctor` command throughout this guide, phone configuration and future updates; other prerequisites still apply. For Node installed through Homebrew, add its versioned bin directory to this terminal before tests: `export PATH="$(brew --prefix node@24)/bin:$PATH"`, then confirm `node --version` reports 24.x.

## Install

1. From your permanent source parent folder, run `git clone --branch main https://github.com/sagaryadaviitk/desktop-companion.git`, then `cd desktop-companion`. For a supplied source bundle, verify the checksum, extract it and enter `desktop_companion`. The control app and LaunchAgent refer to this folder, so keep it in place. Use this Mac’s own private data, settings, sign-in, and tunnel. [Verify an installation bundle](CODEX-INSTALL.md)
2. If the desktop app is outside the usual Applications folders, or both ChatGPT and Codex are installed, choose the intended app **before doctor/setup**: `"$COMPANION_PYTHON" manage.py configure --desktop-app /absolute/path/ChatGPT.app`. Automatic detection prefers ChatGPT and does not verify that it is the app you intended. The default history home is `~/.codex`; a custom history home is not transferred from another Mac by setup.
3. Check prerequisites and prepare the app:

```sh
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" manage.py setup
```

For optional Movies access, add `--with-movies` to the setup command above after reviewing which files to share. Every paired browser can open supported files under this Mac’s `~/Movies` linked in past and future assistant replies. The directory must exist without symlinks. If another policy exists, [edit the folder list](README.md#automatic-chat-outputs-on-this-mac) instead. Omit the flag to leave access unchanged.

Doctor reads schema metadata and checks required CLI queue flags with bounded `--help`; it does not send a question, read credential files, change history, or certify current sign-in/live IPC. Required history-column failures need a compatible app/adapter, not manual database edits. If you will not build the control app, use `manage.py doctor --without-app` and `manage.py setup --without-app` instead of the two commands above. A successful doctor run is the start of the [acceptance checklist](COMPATIBILITY.md#destination-mac-acceptance-checklist).

The setup prepares local configuration and builds **Desktop Companion.app** in your own Applications folder. It does not create login startup or start the web service. Raycast can open the app by name. `"$COMPANION_PYTHON" manage.py setup --without-app` skips the native build; background installation remains a separate explicit step below.

The native build check runs the Swift compiler and verifies the selected macOS SDK. Finding `xcrun` alone is insufficient on a Mac whose command-line tools have not finished setup. Failed checks leave installation for you to resolve through Apple's normal tools.

Native app updates copy the completed build into a temporary folder beside the destination before replacing the installed app. A failed copy leaves the working app untouched; a failed activation restores it. The previous version is retained at `~/Applications/.Desktop Companion.previous`. Because the replacement renames stay on the destination disk, the source folder can live on a different volume. A running copy is not restarted by this installer; reopen the control app after a successful update.

A clean copy is configured **locally only**; after explicit service installation, the dashboard is <http://127.0.0.1:8765>. Setup does not change sleep, passwords, FileVault, or Locked Use. For remote work with the display off or lid closed, open **Unattended mode → Keep working when the lid is closed → Apply settings…** and authenticate in macOS on this Mac. Use **Prevent Mac sleep** for background work. **Allow sleep below 20% on battery** defaults on. Turning it off can drain the battery completely. **Keep working when the lid is closed** installs a system helper using the same cutoff. Apply the selections on each Mac. The defaults turn the screen off after 5 minutes on battery and 10 minutes on power. These behaviors ship with the source, but administrator authorization is local to each Mac. Before uninstalling, turn the setting off and apply to remove the helper. The setup check reads history metadata and checks dependencies; it does not read credentials or send chat instructions.

## Mobile question replies

Set up each Mac separately. A fresh checkout does not include the Codex instructions from another Mac. If the desktop cannot deliver directly to the active chat, an ordinary question needs a reader in the asking turn. The optional reader check in `doctor` and `setup` reports missing or stale instructions without changing them. A passing preflight alone cannot confirm delivery.

To opt in across projects, run this once in the permanent Companion installation with the Python interpreter selected above.

```sh
"$COMPANION_PYTHON" manage.py enable-mobile-answers
```

This adds a **Desktop Companion mobile answers** section to `~/.codex/AGENTS.md` (or the selected `CODEX_HOME`). It asks Codex to run this installation’s reader for up to five minutes after asking ordinary questions in local chats with `CODEX_THREAD_ID`. It cannot grant approvals or handle secrets. Repeating the command repairs a moved installation or interpreter. Review conflicting instructions, overrides or symlinks manually. Remove just that section to opt out.

For an upgrade with Python bridge changes, wait for pending sends to finish, then run `"$COMPANION_PYTHON" service.py restart-web`. Reload the phone when drafts are safe. Open a **new local Codex chat** and follow the [question test](COMPATIBILITY.md#mobile-questions-and-model-settings). Confirm the agent repeats a unique answer and the phone shows a receipt after reload. A receipt confirms delivery to the reader or desktop, not that the agent has acted on the answer.

If the phone says **Not sent**, keep the tab open. Have the asking agent run `manage.py wait-for-replies --seconds 300` with that Python interpreter in the same active turn, then retry once when connected. If that turn has ended, use the Mac to continue. For an uncertain receipt check the Mac before doing anything else. Never queue a second copy.

## Shared desktop connection

Keep the normal desktop launch for everyday use. It supports saved history and queued delivery on the tested build. Live Send requires a writable desktop owner. The shared app-server setup below is experimental. The trial restored same-turn steering but broke desktop and browser tools, so it was rolled back. [Compatibility evidence](COMPATIBILITY.md#december-3-standard-desktop-check)

For a controlled test on a compatible ChatGPT build, prepare the private client and start the daemon using the CLI bundled with the selected desktop app. These commands run from the permanent Companion checkout and require Python 3.11 or later.

```sh
"$COMPANION_PYTHON" -m pip download --require-hashes --no-deps -r requirements-shared.txt -d .state/shared-client
cli_path=$("$COMPANION_PYTHON" -c 'from configuration import load; print(load().codex_path())')
"$cli_path" app-server daemon start
"$cli_path" app-server daemon version
```

Save active work and quit ChatGPT normally. On the next launch run `/usr/bin/open --env CODEX_APP_SERVER_USE_LOCAL_DAEMON=1 -a /Applications/ChatGPT.app` (adjust the app path if configured elsewhere). This setting applies to that launch. Companion also supplies it when you use **Sync with Mac** with the prepared client and running daemon. Open the intended chat on the Mac. Companion checks the exact chat identity and the server's direct-input capability before offering immediate Send. Some desktop configurations keep the local chat server on private stdio even with this launch setting. A running daemon alone cannot confirm a chat connection. The daemon uses a private Unix socket. The phone continues to use the existing paired HTTPS gateway. In a disposable chat, verify idle Send, queued follow-ups and both desktop and browser tools. If a check fails, quit ChatGPT and return to its normal launch.

## Background installation and security recovery

On a managed Mac, confirm your organization permits this background service before installing it. If endpoint protection quarantines any app, source or helper, stop here: retain the security incident evidence and use your approved IT/Security recovery process. Do not restore flagged files from Git or a ZIP, copy them to another location, keep reinstalling the job, or disable protection to regain access. The commands below are for an approved installation, not a quarantine workaround.

Once approved, opt in explicitly:

```sh
"$COMPANION_PYTHON" service.py install --background-install-approved
"$COMPANION_PYTHON" service.py status
```

Alternatively, `"$COMPANION_PYTHON" manage.py setup --install-service` performs preparation plus the explicit background install. The native **Start system** action starts an existing approved job; it never creates a missing one. The flag expresses operator intent and grants no system permission or security exception. No recurring SSO/session-refresh job is installed by Companion.

The job stops retrying when its entrypoint or Python executable is missing, a required import/configuration is unavailable, or authenticated gateway startup fails. Its shell guard passes file paths as positional arguments, preserving spaces without evaluating them. These conditions require operator repair. Unexpected supervisor failures remain throttled by launchd to 60 seconds. The web and awake guard have independent failure budgets. While online, tunnel network failures keep retrying with a five-minute maximum delay. If macOS reports no active network and edge DNS is unavailable, connectivity checks continue without repeated connector launches. On DNS recovery the tunnel retry delay resets. As before, permanent local errors pause instead. For all components, inspect private `~/Library/Logs/Desktop Companion/service.log` and `service-error.log` when a component pauses. These login logs live outside the source directory, so a removed source folder cannot prevent the missing-runtime guard from starting. Older installations retain their earlier `.state/` logs. A fixed tunnel repair notice also appears in component status. Supervisor recovery does not launch ChatGPT. An explicit phone action such as **Open chat on Mac** can open the selected chat.

Existing jobs retain their old definition until explicitly reinstalled. When an update changes that definition, use the one-time job update in the [update table](README.md#after-pulling-an-update). Keep source in a permanent location and make feature changes in a separate checkout.

## Phone access

Follow Cloudflare's [locally managed tunnel prerequisites](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/create-local-tunnel/), including domain/DNS setup. Give each Mac a distinct hostname and tunnel. Obtain the credential on this Mac under `~/.cloudflared`; reusing another Mac's active tunnel can route a phone to the wrong laptop.

Replace the example hostname with one **you control**, and replace the UUID with the value returned by `tunnel create`:

```sh
COMPANION_HOSTNAME=companion.your-domain.example
cloudflared tunnel login
cloudflared tunnel create desktop-companion-this-mac
cloudflared tunnel route dns desktop-companion-this-mac "$COMPANION_HOSTNAME"
COMPANION_TUNNEL_ID=REPLACE_WITH_TUNNEL_UUID
"$COMPANION_PYTHON" manage.py configure --hostname "$COMPANION_HOSTNAME" --tunnel-id "$COMPANION_TUNNEL_ID"
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" service.py restart
```

The placeholder values are not working credentials or DNS records. Complete the explicit background installation above before restarting. Companion manages the gateway and tunnel: do not create another tunnel service or route directly to unauthenticated port 8765. Its public route must target the authenticated gateway on loopback port 8766.

Verify local service and public authentication before pairing:

```sh
curl --fail --max-time 10 http://127.0.0.1:8765/healthz
curl --fail --max-time 10 http://127.0.0.1:8766/healthz
curl --max-time 15 -s -o /dev/null -w '%{http_code}\n' "https://$COMPANION_HOSTNAME/api/chats"
```

Both local endpoints should return healthy JSON; the gateway reports `authentication_required: true`. The public request, without browser cookies, must return **401**. A TLS failure, redirect, timeout or HTTP 200 is not a successful authentication check. Keep TLS verification enabled. Open `https://YOUR-ACTUAL-HOSTNAME` on your phone, then **Desktop Companion → Phone access → Create new code**. Enter the one-use code in the phone browser within five minutes. Confirm a harmless message reaches the intended desktop chat exactly once. The bundle does not move sign-ins or pairing access.

Expand **Active codes**, **Recently used codes**, or **Recently revoked codes** as needed. **Expired codes** appears when there are expired codes. To revoke a paired browser or change its expiry, open **Active browsers**. Previous browser sessions are listed separately. [Phone access and duration settings](README.md#phone-access-and-pairing)

### Pair without the native control app

For a service prepared with `manage.py setup --without-app`, use the same configured hostname, explicit service installation and health checks. Apple native-build tools are not required for this mode. Use `manage.py doctor --without-app` for preflight; both that command and `setup --without-app` skip the native-build-tools check while retaining the other prerequisites. From the owning checkout:

```sh
"$COMPANION_PYTHON" service.py status
"$COMPANION_PYTHON" control.py status
"$COMPANION_PYTHON" control.py pair
```

`pair` prints the one-use code locally only after the public route is protected. Enter it in the phone's connection screen within five minutes; do not paste it into an issue, chat or shared log. `control.py status` reports access records; use the relevant record's ID for `control.py revoke --id BROWSER_RECORD_ID` or `control.py cancel_code --id PAIRING_RECORD_ID`. These commands change only Companion access records. Pairing failure needs component/status investigation, not repeated replays of chat commands.

On iPhone, you can save the paired site to the Home Screen using the browser’s Share menu. In that app, pull down from the app header to **reload the full page** (release at “Release to reload app”), or pull inside a list/conversation at its top for a **soft refresh**. The header reload keeps the chat URL, restores saved drafts without a prompt, and pauses during an active operation or when a draft cannot be restored. The **↻** button works from any scroll position. Use **… → This browser → Reload app** for a full interface reload with the same safeguards. With the keyboard open, swipe down on ordinary message text to dismiss it without sending or refreshing; drafts and photos stay intact. The arrows/Done bar above the keyboard is native iOS UI. The mobile shell reserves the device’s safe area and uses solid header/composer backgrounds. Soft refresh has a visible spinner and completion tick; iPhone WebKit does not support standard web vibration. The app does not install a service worker or cache private conversations for offline use.

For a recovery page that remains reachable independently of the Mac, follow [cloudflare_fallback/README.md](cloudflare_fallback/README.md). It is optional and uses separate per-hostname routes. It does not carry API requests or repair a blocked tunnel transport. An inspection proxy or network policy may require an approved IT exception before Cloudflare Tunnel can connect.

If an existing tunnel stops working after deployment, distinguish an established connection from a new handshake. A full-system restart closes existing tunnel connections; web-only deployment should preserve them. Verify local service health, component freshness, tunnel registration, and anonymous public authentication separately before declaring recovery. A public-probe failure with registered edges is not, by itself, a tunnel disconnect; see [Running and recovery](README.md#running-and-recovery).

Managed-proxy/security investigations apply only to the affected Mac. Keep that Mac's diagnostics and any approved network adjustments local. A Mac without Zscaler does not need another Mac's Zscaler configuration. Source updates do not change system proxies, certificate trust or managed security policies. Inspection observed during a failed handshake is evidence to correlate with policy logs, not proof that inspection caused the failure.

Use the private `tunnel-events.jsonl` lifecycle history to check why a connection was replaced. Network metadata changes now preserve an existing controller. The watchdog also preserves registered edge connections and gives an edge-less connector a five-minute recovery grace period; authentication bypass remains an immediate stop. Keep the tunnel client current through its trusted package manager. A successful reboot alone does not establish sustained connectivity or explain a later failure.

If you later change the configured desktop app path, rerun doctor and rebuild with `"$COMPANION_PYTHON" build_app.py`, then reopen the control app. If the app/CLI path changes, update the approved login job once with `"$COMPANION_PYTHON" service.py install --background-install-approved` so its stored CLI PATH changes too; a plain restart cannot rewrite that definition. This operation already restarts the service once. Do not change apps during an active delivery.

To return to local-only mode, run `"$COMPANION_PYTHON" manage.py configure --local` and restart the service.

## Update, validate, and export

Use the [release notes](RELEASE_NOTES.md) to identify which components changed since your installed revision. The newer Send and Archive handlers require loading updated Python code, and the new Phone access layout requires a native rebuild. Use the table in [After pulling an update](README.md#after-pulling-an-update) for a Git install or the ZIP procedure below.

For a Git clone, follow [After pulling an update](README.md#after-pulling-an-update), including its one-time action for installations upgrading from `999f022` or the old recovery service. Keep `config.local.json` and `.state/` on the destination Mac; they contain machine settings and private runtime data. A source pull does not require copying another Mac's configuration, rerunning setup or changing its hostname.

For a ZIP upgrade, extract the new package to an unused staging folder and verify its outer checksum and `SHA256SUMS`. Run doctor and the regression suites there. Schedule the switch when the queue is empty and no command is pending. From the permanent installed folder, stop the service with `service.py stop` and quit the Companion control app. Keep a private backup of the complete installed folder, including hidden local state. Copy the verified release files into the permanent folder, preserving `.state/`, `config.local.json`, and all other local data. Run doctor from the permanent folder, rebuild the native app there if the release changed native code, then use `service.py restart` and verify both health endpoints and a paired Send. For rollback, stop the service, preserve the failed installation and its current private state, restore the prior source at the same path, and repeat the applicable build and health checks. Keep the prior ZIP and backup until acceptance is complete.

Rebuild the control app only after native changes. Python/web-server updates use `"$COMPANION_PYTHON" service.py restart-web` (or the native component's **Restart service** action), preserving the tunnel and awake guard. Static web assets and documentation need no service restart. Supervisor behavior or intentional machine-configuration changes require one full `"$COMPANION_PYTHON" service.py restart`. Changes to the installed LaunchAgent definition, startup guard, Python path or login-log location instead require `"$COMPANION_PYTHON" service.py install --background-install-approved`; it replaces the approved job and already restarts once. `restart` alone cannot update a job definition, and an additional restart after installation is unnecessary. Both full operations disconnect this Mac's tunnel briefly. Open tabs detect web updates; an older tab without update detection needs one full browser reload.

```sh
"$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py'
node --test tests/test_*.cjs
"$COMPANION_PYTHON" manage.py bundle --output Desktop-Companion-source.zip
```

The bundle command above exports the current checkout. Record its source commit separately and ship the ZIP with its checksum. For a published release with a commit manifest, use the [tagged build procedure](CONTRIBUTING.md#build-a-release). The allowlisted export includes source, documentation, example configuration, and tests. It excludes `.state`, local configuration, conversations, photos, browser sessions, pairing codes, tunnel credentials, logs, compiled apps, and old Slack setup artifacts. Build and pair independently on every new Mac.

## Layout

- `web/`: the browser UI; clipboard attachments, prompt-first creation, appearance, component status, refresh gestures, Home Screen shell/caret behavior, and version updates have separate modules. Light/dark tokens and shared typography are in `theme.css`.
- `companion.py`: HTTP routes and the read-only history adapter.
- `desktop_runtime.py`, `runtime.py`, `new_chat.py`: bounded desktop/CLI integrations.
- `access.py`, `inbox.py`, `photos.py`, `promotions.py`: Companion-owned private stores.
- `configuration.py`, `service.py`, `control.py`, `manage.py`: machine configuration, supervision, and setup.
- `system_status.py`: bounded tunnel health records and freshness checks, with no raw logs or credentials exposed.
- `native/`, `build_app.py`: the locally built Raycast control app.
- `native/Appearance.swift`: shared native colors and material fallbacks. The control app follows the Mac appearance, with a sidebar override. macOS 26+ builds use Liquid Glass for navigation/secondary controls when available; older compiler/runtime versions retain solid controls.
- `tests/` contains the Python and JavaScript regression suites.
- `distribution/` contains the reviewed file list and ZIP builder.

Desktop app updates can change the local history schema and coordination protocol. Run doctor and the tests after an update, then exercise the affected flow with a disposable chat. See [desktop capability limits and acceptance tests](COMPATIBILITY.md) and [day-to-day Send, queue and Archive](README.md#send-queue-and-archive).

Personal chats use this Mac’s own `~/Library/Application Support/Desktop Companion/Chats` folder. Saved project targets are discovered from this Mac’s desktop history and verified before the first question runs. Browser appearance preferences are local to each browser; chats, photo drafts, pairing, request journals, and private configuration are not carried in the source export.

## Optional mobile permission hook

Use this only for a trusted private installation. The hook sends supported permission requests to Companion on this Mac while Codex waits. Check every paired browser and revoke anything you no longer control. Install this version of the web service first. The service state directory must belong to you with mode 0700. No daemon migration or approval-policy change is required.

Following the [Codex hook instructions](https://developers.openai.com/codex/hooks/), add this matcher to the user hooks.json under CODEX_HOME. Merge with existing entries and substitute absolute paths for Python 3.11+ and the installed script. Do not register twice.

```json
{"hooks":{"PermissionRequest":[{"matcher":"^(Bash|apply_patch)$","hooks":[{"type":"command","command":"/absolute/python3 -I -B /absolute/desktop-companion/permission_bridge.py","timeout":135,"statusMessage":"Review the request in Desktop Companion"}]}]}}
```

Review the exact command and matcher using `/hooks` in Codex. Only the user can trust the hook. Check a fresh turn with a harmless request and confirm the outcome in both clients. Do not approve a test against a real command you have not reviewed. To disable, disable this entry in `/hooks` or remove only this matcher from the user configuration. The listener is a private Unix socket. It holds pending request details only in memory. The normal command journal retains a fingerprint and receipt. Missing, unsupported or timed-out requests defer to Codex. For a live supported Terminal or file request with hidden details, the phone can only decline. No command or patch details are shown in that case. Neither this hook nor the ordinary question reader can answer secure OS prompts.
