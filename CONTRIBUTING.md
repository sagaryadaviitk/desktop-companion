# Work on Desktop Companion from multiple Macs

Contributors share source through this public repository.
[sagaryadaviitk/desktop-companion](https://github.com/sagaryadaviitk/desktop-companion).
It contains the native Mac control app, mobile web app, Python bridge, tests, and setup documentation.

Each Mac runs independently. Source changes can be shared; active chats, desktop sign-ins, browser pairing, photos, runtime state, power settings, and tunnel credentials stay on the Mac that owns them.

## Set up the second Mac

Select `COMPANION_PYTHON` as described in the [setup prerequisites](SETUP.md#prerequisites), then clone the public source into a permanent folder.

```sh
git clone https://github.com/sagaryadaviitk/desktop-companion.git
cd desktop-companion
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" manage.py setup
```

Follow [SETUP.md](SETUP.md) for prerequisites and that Mac's phone access. The new checkout defaults to local-only mode. Give each Mac its own hostname and Cloudflare tunnel, then pair its browser independently. Build the native app on its destination Mac; a compiled app contains that Mac's local source and Python paths.

The existing Mac can keep running from its current source folder. Do not move that folder after installation: the LaunchAgent and native control app refer to it.

## Make a change

Before switching branches or pulling, check for unfinished work with `git status --short`. If files are modified, finish/commit that work or choose a separate checkout before updating. Do not discard changes to make a pull succeed.

Keep the installed checkout at a reviewed revision of `main` or a verified release tag. Use a separate feature worktree so editing or switching branches does not change files used by the running Companion service. Do not run `manage.py setup` from a temporary feature worktree: each Mac has one installed service and one set of ports.

Create the feature worktree from your clean installed checkout:

```sh
git fetch origin
git worktree add -b feature/chat-theme ../desktop-companion-theme origin/main
cd ../desktop-companion-theme
```

Edit and test the change. For example, for a theme change:

```sh
node --test tests/test_appearance.cjs
git add web/theme.css
git commit -m "Refine the chat theme"
git push -u origin HEAD
gh pr create --base main --fill
```

Use a distinct branch for each agent's work. Review the diff and CI checks, merge the pull request, and pull `main` on the other Mac when it is ready. Git does not automatically apply changes to the other laptop.

## Apply an update on a Mac

For an installed Git clone, use its clean installation branch. For a detached tag, create a local branch at the installed revision first. Leave a diverged checkout in place for review if fast-forward fails. Source-ZIP users should follow the [bundle upgrade guidance](SETUP.md#update-validate-and-export). After selecting `COMPANION_PYTHON` as described in [SETUP](SETUP.md#prerequisites):

```sh
git fetch origin main
git merge --ff-only origin/main
"$COMPANION_PYTHON" manage.py doctor
"$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py' -q
node --test tests/test_*.cjs
```

Append `--without-app` to doctor for installations that skip the native control app. Node 24 is used by CI; Python 3.11 or newer is required. The default bridge uses the standard library. The optional shared transport uses a pinned WebSocket client. Read the [release-specific action in README](README.md#one-time-upgrade-from-999f022-or-an-older-recovery-service), then use the commands appropriate to the files changed:

| Changed source | Apply locally |
| --- | --- |
| Documentation or tests only | No runtime action. |
| Static files in `web/` | No service restart. Open tabs detect the update; refresh when a draft is safe. |
| Python HTTP/bridge code | `"$COMPANION_PYTHON" service.py restart-web` preserves the tunnel and awake guard. |
| Native Swift code or `build_app.py` | `"$COMPANION_PYTHON" build_app.py`, then reopen Desktop Companion from Applications or Raycast. |
| `service.py` supervisor logic or machine configuration | Schedule one `"$COMPANION_PYTHON" service.py restart`; this recreates the whole group and disconnects the existing tunnel. |
| LaunchAgent definition, startup guard, Python path or login-log location | Update the existing approved job with `"$COMPANION_PYTHON" service.py install --background-install-approved`. This restarts once; an extra `restart` is unnecessary. |
| Optional outage page | Follow [cloudflare_fallback/README.md](cloudflare_fallback/README.md) for that Mac's hostname. |

Check `"$COMPANION_PYTHON" service.py status` and `"$COMPANION_PYTHON" manage.py doctor` afterward. Local health, public authentication, real message delivery, and locked-screen native interaction are separate checks. Record destination-Mac results using [COMPATIBILITY.md](COMPATIBILITY.md#destination-mac-acceptance-checklist).

The recovery-hardening release in `21499f3` requires that one-time job update when upgrading from `999f022` or another installation with the old LaunchAgent definition. Pulling source or restarting the old job does not rewrite its definition. Preserve each Mac's own local configuration and runtime stores. Network-specific diagnostics or managed-proxy changes stay local to that Mac; a documentation update does not authorize or deploy them elsewhere.

The native app's Appearance setting is local to that Mac, and web appearance is local to each browser. Pulling source updates the available design without sharing these preferences.

## Keep the guides current

Put user-facing behavior in the [README](README.md), prerequisites and rollout steps in [SETUP](SETUP.md), and tested versions, observed limits, and acceptance steps in [COMPATIBILITY](COMPATIBILITY.md). Update the [Codex install handoff](CODEX-INSTALL.md) when installation or acceptance changes. Record feature changes in [RELEASE_NOTES.md](RELEASE_NOTES.md), distinguishing source on `main` from features in an existing tagged ZIP. For a documentation change, verify the affected links, commands, and UI labels against the source.

## Tests and CI

Pull requests and pushes to `main` run Python tests on macOS with Python 3.11 and 3.14, JavaScript tests with Node 24, and one native compilation. CI uses fake desktop protocols and temporary stores; it does not need your desktop account, pairing records, tunnel credential, or running Companion service. It does not install the compiled app or deploy anything.

Do not add real chat contents, screenshots, photos, tokens, `.state/`, or local configuration to reproduce a test. Add synthetic fixtures instead. Review `git diff --cached` before pushing. The ignore rules prevent ordinary staging of private/runtime files; they do not override an explicit `git add -f`.

## Build a release

Keep runtime entry points in the permanent installation folder. Put regression tests under `tests/` and update `distribution/files.txt` whenever a distributable path changes. CI builds a ZIP from the tested commit, verifies every file checksum, runs both test suites from the unpacked folder and compiles the native app there.

For a release, use the reviewed Git tag. The following commands write an installable ZIP and the checksum users verify beside it. Run them from the repository with an existing release tag and a separate output directory.

```sh
# Replace with the reviewed, existing tag for the release you intend to package.
release_tag=REPLACE_WITH_RELEASE_TAG
archive="desktop-companion-${release_tag}.zip"
mkdir -p .state/exports
"$COMPANION_PYTHON" manage.py bundle --release-tag "$release_tag" --output ".state/exports/$archive"
(cd .state/exports && shasum -a 256 "$archive" > "$archive.sha256")
```

Upload the ZIP and its checksum together. Check that the commit in the downloaded package's `RELEASE.json` matches the published tag. The automatically generated GitHub source archive has no Companion checksum manifest.
