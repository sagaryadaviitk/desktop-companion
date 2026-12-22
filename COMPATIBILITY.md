# Compatibility and new-Mac acceptance

Complete these checks on each destination Mac before relying on remote control. Healthy processes, passing tests and a working tunnel are separate from successful instruction delivery.

## Compatibility baseline

- **Access** is public for source downloads. Use your own signed-in desktop account and product entitlements on each Mac.
- **macOS:** the native control app declares **13.0** as its installation floor. That does not certify older OS/SDK combinations, every architecture, or the desktop product's own requirements.
- **Tools:** Python **3.11+**, Git/GitHub CLI for cloning, and Apple Swift/macOS SDK tools for the optional native build. The standard bridge needs no pip packages or separate model API key. The optional shared server uses a pinned, pure-Python WebSocket client. Node **24** is for tests; Raycast is optional.
- **Desktop integration:** a compatible native ChatGPT/Codex app must supply local history, a compatible bundled/PATH Codex CLI and live owner protocols. The adapter requires matching columns in `state_5.sqlite` (`threads`, `projects`, `project_roots`) and `thread_history_1.sqlite` (`thread_items`, `thread_turns`), plus exact IPC method/snapshot versions in `desktop_runtime.py`. Cloud-only/other-host chats are outside this adapter. There is no established desktop-version support range.
- **Phone access:** use `cloudflared`, your own Cloudflare domain/DNS permissions, and a unique hostname, tunnel and credential per Mac. The owning Mac needs an awake, logged-in session and network connectivity.

`doctor` checks prerequisites, history columns and CLI capabilities; it does not certify sign-in, live IPC or delivery. App updates can break internal schemas/protocols. Resolve incompatibility rather than editing desktop databases or disabling security checks.

### December 3 standard desktop check

| Evidence | Scope and observed result |
| --- | --- |
| Mac used for the release checks | macOS 27.2.1 (26B131), arm64, ChatGPT 26.1123.101703, bundled Codex CLI 0.173.0-alpha.4.1. |
| [Isolated checks for the Archive update](https://github.com/sagaryadaviitk/desktop-companion/pull/30/checks) | Hosted macOS 15 Intel, Python 3.11 and 3.14, Node 24, ZIP verification and native compilation. Local run had 467 Python and 124 JavaScript tests. |
| [Paired HTTPS Send and queue check](https://github.com/sagaryadaviitk/desktop-companion/pull/28) | Three warm idle sends started after 2.239, 2.547, and 3.340 seconds. Each appeared once on both surfaces and started one turn. The lost-acknowledgement case reused the original receipt. The desktop and browser tools completed native calls during the working-chat queue check. |
| [Paired HTTPS Archive check](https://github.com/sagaryadaviitk/desktop-companion/pull/30) | The dialog confirmed a disposable archive, and the Mac history moved the chat to Archived. A chat still owned by Codex showed the Mac's refusal and stayed active. A simulated response loss checked the original command without archiving again. |

The standard desktop launch refused Companion’s live control connection. Idle Send used Codex’s queue, which can take several seconds to pick up external writes. The one-second reply-start target was unmet in all three runs. **Open chat on Mac**, queue delivery, and saved history remained available. Stop is available in the desktop app. In a prior shared-server trial, same-turn steering worked but the desktop and browser tools failed, so the Mac was returned to its standard launch.

The public checks used the actual paired HTTPS gateway on the test Mac, including phone-sized WebKit for simulated touch, keyboard, and lost-response cases. A fresh destination-Mac install, physical iPhone keyboard, and physical cellular/lid continuity were outside that run. Check the installed versions and relevant behavior on each Mac.

## Destination-Mac acceptance checklist

Select `COMPANION_PYTHON` in this terminal using [SETUP prerequisites](SETUP.md#prerequisites). Record **pass / fail / not tested**, date, source commit (or supplied ZIP version/checksum), OS/architecture, app build, Python and tunnel-client versions in private notes. Keep codes, tokens, conversations and logs out of shared source. Use disposable chats and harmless synthetic content.

1. **Prepare:** follow [SETUP](SETUP.md), including security requirements, permanent source location and intended app selection. Run `"$COMPANION_PYTHON" manage.py doctor`; for a no-native-app install use `doctor --without-app`, then `setup --without-app`. Resolve failed prerequisites. Verify the native build locally if using it.

2. **Run isolated tests** with Node 24 installed; record these separately from live checks:

   ```sh
   "$COMPANION_PYTHON" -m unittest discover -s tests -t . -p 'test_*.py' -q
   node --test tests/test_*.cjs
   ```

3. **Check local operation** after explicit service installation and opening the desktop app yourself:

   ```sh
   "$COMPANION_PYTHON" service.py status
   curl --fail --max-time 10 http://127.0.0.1:8765/healthz
   curl --fail --max-time 10 http://127.0.0.1:8766/healthz
   ```

   Both responses need `ok: true`; port 8766 also needs `authentication_required: true`, `gateway_version: 1`. Confirm your own chats appear locally. This does not prove delivery.

4. **Check public authentication** after configuring this Mac's tunnel. Replace the placeholder:

   ```sh
   curl --max-time 15 -sS -o /dev/null -w '%{http_code}\n' https://YOUR-PHONE-HOSTNAME/api/chats
   ```

   Expect anonymous **401**. Investigate other results; stop public access on anonymous **200**. A 401 proves protected-route reachability, not pairing.

5. **Pair:** use native **Phone access → Create new code**, or `"$COMPANION_PYTHON" control.py pair`. Enter the one-use code on this Mac's HTTPS site within five minutes. Check paired access and unpaired denial. Follow [CLI access management](SETUP.md#pair-without-the-native-control-app) for status/revoke/cancel commands; test revocation with a disposable browser.

6. **Verify delivery:** send a unique marker from a paired browser to a disposable idle chat. Record tap-to-acknowledgement, tap-to-native reply start, and when the reply appears on mobile. Count one message on the Mac, one on phone, and one resulting turn. Check whether the Mac used direct Send or queued pickup. For a lost acknowledgement, check the original receipt and verify the same command ID produces one delivery. Test two messages to the same working chat in order, and verify a second chat can proceed independently.

7. **Verify selected features:** start a disposable chat in a selected project with a first message and photo. Confirm the project, message and attachment on the Mac and phone. Exercise queue edit and delete, including the editor with a phone keyboard open. Use a harmless pending question or approval, compare options with the desktop, and confirm the intended answer is accepted once and the prompt clears. Open an image or graph, an interactive local HTML report and a named download, and check paired and unpaired access. Swipe an eligible idle card left, confirm Archive, and check that the dialog and both surfaces agree. Exercise a rejection with a disposable chat and verify it stays active. During active work, confirm the composer explains that follow-ups wait, and verify no Steer action appears in the composer, queue or question replies. Record unavailable or unexercised paths distinctly.

8. **Verify recovery:** when no command is pending, follow the [update/restart table](README.md#after-pulling-an-update), then repeat health, public 401, paired access and a new delivery. Full restarts disconnect the tunnel. Verify normal login startup if required; a job definition alone does not prove startup recovery.

9. **Verify unattended use separately:** test mobile-data access with the lid open, then explicitly configured power/Locked Use, a fresh locked native-app turn, and physical lid-close continuity. Check actual setting readback and final outcome. LaunchAgents cannot run before login/FileVault unlock; power, network and authorization can interrupt access. Record failures and untested scope, remove disposable artifacts, and revoke test sessions. Verify each additional Mac independently.


### Loading and recovery

With a paired browser, verify that **Paired inbox** stays unconfirmed until a live list renders. Check a normal open, an old Home Screen page, a missing script, a slow or failed list, a background tab, an expired session and a reconnect. Use isolated fixtures for outages. Verify that only one automatic recovery occurs, the original chat link survives and a failed refresh offers a manual retry. A cached preview or anonymous HTTPS check alone must leave the inbox unconfirmed. Confirm the Mac and phone report the same result. Test a short window with the keyboard, queued messages, an approval and a question present together.

### Mac resources

In a paired browser, open **Mac status** from the battery indicator. Compare the snapshot with Mac activity over the same interval and free space on the installation volume. Refresh after five seconds, then close the panel. Check that ordinary chat reads never request `/api/resources`. Confirm a signed-out browser gets HTTP 401. Use an isolated fixture to verify missing counters, revocation during collection, offline recovery and old-server behavior. Refreshing the panel must leave the selected chat and draft intact.

### Mobile questions and model settings

Keep the question form open on the phone. On the Mac answer one item, continue with a normal chat reply and dismiss the earlier questions. Confirm that only the answered item goes away first, the remaining draft is preserved until the reply and the old form stays closed after a refresh. Verify that a newer question, another chat and an unrelated approval still work. A desktop-only skip that produces no history or live state change cannot be confirmed remotely.

Check the optional reader status with `doctor` on the destination Mac. After [enabling mobile answers](SETUP.md#mobile-question-replies), start a new disposable local main chat. Ask two ordinary questions in the same turn. Try both a suggested choice and a typed response. Verify each unique answer once at its destination without using desktop Steer. Test with a connected owner and separately with the asking agent running `python3 manage.py wait-for-replies`. With both absent, verify the answer remains editable and never enters the queue. Reconnect and retry. Verify a partial receipt after one reply and a complete receipt after both. Reload the phone and verify the cards stay closed and the chat leaves **To reply**. Check that closed questions cannot accept answers and that live approval prompts remain separate.

Expand and collapse a draft in both themes. Change the model and effort in a connected chat and check the next turn on the Mac. With a saved, completed chat, cancel the copy review before confirming one copy. Verify the source is unchanged and the copied history, project, draft text, model and effort are correct. Model readback alone cannot establish account entitlement to run a turn.
