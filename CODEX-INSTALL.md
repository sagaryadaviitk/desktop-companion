# Install Desktop Companion on a fresh Mac

Tell Codex to install GitHub `main` on **this Mac**, or give it the exact Companion ZIP and matching `.sha256` to install. Provide the intended desktop app and, for remote access, a hostname you control. The operator completes desktop sign-in, Cloudflare login, pairing, and macOS permission prompts in their own UI. The current guides cover `main`. Check the release notes for features in an older ZIP. [Release notes](RELEASE_NOTES.md)

1. **Get the source.** Clone the public repository with `git clone --branch main https://github.com/sagaryadaviitk/desktop-companion.git` and record `git rev-parse HEAD`. For a supplied ZIP, compare `shasum -a 256 /path/to/package.zip` with its matching checksum. Extract it and run `shasum -a 256 -c SHA256SUMS` from the folder containing `manage.py`. Tagged Companion ZIPs record the commit in `RELEASE.json`. Local `manage.py bundle` exports have file checksums, so record the source commit separately. GitHub’s automatic source archives omit the generated manifest and checksums. Keep the installation folder at its permanent path.
2. **Check the Mac.** Read the [setup guide](SETUP.md) and [compatibility checklist](COMPATIBILITY.md). Check for an existing Companion LaunchAgent, Desktop Companion.app, and listeners on 8765 and 8766. For an existing install, use the [upgrade procedure](SETUP.md#update-validate-and-export). For managed Macs, follow the organization's background-service and endpoint-security policy.
3. **Prepare locally.** Use Python 3.11+, Apple command-line tools for the native build, Node 24 for tests and cloudflared for remote access. Open the chosen ChatGPT or Codex app, sign in and create a disposable local chat. Set `COMPANION_PYTHON` to the absolute supported interpreter. Set `COMPANION_APP` to the chosen .app path. From the permanent source directory run:

   ```sh
   "$COMPANION_PYTHON" manage.py configure --desktop-app "$COMPANION_APP"
   "$COMPANION_PYTHON" manage.py doctor
   "$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py' -q
   node --test tests/test_*.cjs
   "$COMPANION_PYTHON" manage.py setup
   ```

   **Offer optional Movies access before setup.** Explain that all paired browsers can open supported files linked by assistant replies under this Mac’s `~/Movies`. Only with consent, append `--with-movies` to the setup command. Preserve any existing policy and follow [setup instructions](SETUP.md#install).

   **Offer mobile question replies on fresh installs and upgrades.** Check the optional reader line in doctor. Explain that `"$COMPANION_PYTHON" manage.py enable-mobile-answers` adds a Codex instruction across projects on this Mac. Run it only with the operator’s consent, from the permanent installation. Never copy another Mac’s instructions or use a reader reply as permission. Follow [mobile question setup](SETUP.md#mobile-question-replies) and verify a new local chat with a unique phone answer.

4. **Configure this Mac's tunnel for remote access.** Skip this step for local-only use. Set `COMPANION_HOSTNAME` to the new hostname the operator controls. Confirm it is free in the intended Cloudflare zone. Set `COMPANION_TUNNEL_NAME` to a unique new tunnel name. Use this Mac's Cloudflare session. Capture the UUID reported by the create command as `COMPANION_TUNNEL_ID`. If resuming, verify the existing mapping before continuing. Keep credentials and pairing local.

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create "$COMPANION_TUNNEL_NAME"
   # Set COMPANION_TUNNEL_ID to the UUID returned above before continuing.
   cloudflared tunnel route dns "$COMPANION_TUNNEL_ID" "$COMPANION_HOSTNAME"
   "$COMPANION_PYTHON" manage.py configure --hostname "$COMPANION_HOSTNAME" --tunnel-id "$COMPANION_TUNNEL_ID"
   "$COMPANION_PYTHON" manage.py doctor
   ```

5. **Start and verify.** Install the login service once from the permanent folder after the operator authorizes it. Keep the local dashboard on 127.0.0.1:8765.

   ```sh
   "$COMPANION_PYTHON" service.py install --background-install-approved
   "$COMPANION_PYTHON" service.py status
   curl --fail --max-time 10 http://127.0.0.1:8765/healthz
   curl --fail --max-time 10 http://127.0.0.1:8766/healthz
   open "$HOME/Applications/Desktop Companion.app"
   ```

   Both health responses must show `ok: true` and the same server PID. The gateway must report `authentication_required: true`. For remote access, Companion starts its own cloudflared process. Confirm the hostname routes exclusively to the gateway on 127.0.0.1:8766 and run:

   ```sh
   curl --max-time 15 -sS -o /dev/null -w '%{http_code}\n' "https://$COMPANION_HOSTNAME/api/chats"
   ```

   Require a TLS-verified public 401 before pairing. If chat data is accessible anonymously, stop the newly installed service and correct the route. For intermittent failures check DNS, the Mac's network and outbound TCP 7844. The optional outage Worker has separate [per-host instructions](cloudflare_fallback/README.md).
6. **Accept on a phone.** For remote access, pair using **Phone access → Create new code**. In a disposable idle chat, send a unique message and verify it appears once on the Mac and once on mobile, with one resulting turn. Record how long it took the reply to start and whether the Mac used live controls or its native queue. While a disposable turn is active, check queue order and editing. Try Archive on a separate idle chat and verify the saved result on both surfaces. Use [the acceptance checklist](COMPATIBILITY.md#destination-mac-acceptance-checklist) for questions, approvals, pairing revocation, and shared files.
7. **Accept recovery.** Use the same checklist for Wi-Fi reconnect, post-login recovery and physical lock/lid checks. If the operator wants unattended closed-lid access, use the native Unattended mode and their local administrator authentication. Confirm the chosen **Prevent Mac sleep** and **Allow sleep below 20% on battery** settings. Verify the selected cutoff behavior and charger recovery on the destination Mac. Record the commit, app and CLI versions, hostname and pass/fail/untested checks without credentials or private chat content.
8. **If acceptance fails**, record the exact stage and preserve local state. For a fresh installation, `"$COMPANION_PYTHON" service.py stop` unloads the current job. Use `service.py uninstall` to remove the newly installed login job when retiring the installation. If a power helper was enabled, turn off its setting and apply through the native app first. Remove only this new hostname's DNS/tunnel resources when separately authorized. Retain the release and per-Mac data for diagnosis.
