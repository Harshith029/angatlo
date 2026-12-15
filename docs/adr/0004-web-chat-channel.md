# ADR 0004: Chat on a web page while Meta keeps WhatsApp restricted

- **Status:** Accepted
- **Date:** 3 Dec 2026, with the approved web chat plan; updated 6 Dec 2026 after the code and security reviews
- **Related:** [Architecture](../architecture.md) · [PRD](../PRD.md) · [Team setup](../../TEAM-SETUP.md), section 10

## Context

- Angatlo was built as a WhatsApp agent, because home food makers already use WhatsApp. The first full live run went through it on 2 Dec (`TEST-20261202-1`).
- On 2 Dec, Meta restricted the "Angatlo" WhatsApp business for "automation", as a matter of account integrity. Meta's review on 3 Dec kept the restriction.
- Since then, Meta refuses every reply the bot sends, with error 131031. Meta's own health check, which the key check asks, did not show the restriction.
- The user tests are on 7–8 Dec, the prototype is due on 13 Dec, and the finale is on 27 Dec. None of them can wait for Meta.
- The team will not work around the restriction: no new Meta accounts or apps, and no automated use of WhatsApp Web or of Meta's pages.
- The engine reaches her only through the `Messenger` port (`runtime/ports.py`). So another channel can take WhatsApp's place, while the agent, Sarvam's voice and translation, the label reader, the label maker, the listing check, the helper console and the spend cap stay as they are.
- A web page loses four things WhatsApp did for us:
  - **Who she is.** WhatsApp gave us her number. A page has no login.
  - **A front door.** Meta's servers faced the internet. The web chat runs on the team laptop behind a Cloudflare quick tunnel, so anyone with the link can open a chat, and every message can spend the team's Sarvam credit.
  - **Clean photos.** WhatsApp removed a photo's hidden data (the phone, the time, often the GPS position of her kitchen) before the bot saw it. A browser uploads the file as the phone saved it.
  - **One voice format.** WhatsApp sends and plays Ogg Opus voice notes. Phone browsers record WebM (Android) or MP4 (iPhone). Every phone browser plays MP3, while iPhone Safari's support for Ogg is uncertain.

## Decision

1. **One channel at a time.** `ANGATLO_CHANNEL` is `web`, the default, or `whatsapp`. In web mode the WhatsApp keys are not needed, and `/webhook` does not exist. The WhatsApp code and its tests stay, and switching back is one line in `.env`. Running both at once would need a router, which is not worth building while WhatsApp is locked.
2. **The web chat is a `Messenger` adapter.** `adapters/webchat.py` (`WebChat`) writes each reply into her chat in SQLite: text, buttons, a voice reply, the label picture and the print sheet. It reads her uploads back, so the photo check, the label reader and speech to text work unchanged. Her page asks for new lines every 2 s for a minute after she sends something, then every 10 s, and not while the page is hidden.
3. **`Messenger.reaches(maker_id)`.** The engine asks it before writing a message, and the timers and the restart skip makers this channel cannot reach. So a WhatsApp maker's timer neither runs nor spends credit while the web chat runs. Her timers and waiting messages are kept for when WhatsApp is back.
4. **She is known by a cookie, with no login.** Her first visit sets a random secret in the cookie `__Host-angatlo` (HttpOnly, Secure, SameSite=Lax, 30 days, renewed at each visit). Her maker id is `web:` and 24 characters of the secret's SHA-256 hash. The secret itself is never kept or logged, so neither the database nor a log line can open her chat. Nothing is stored until she sends something, so a link preview or a crawler costs nothing.
5. **Her messages take WhatsApp's path.** Her line is written into her chat first, so it shows before the reply. Then her message passes the same intake steps as a webhook message (`admit` in `server.create_app`): the journal, her own queue and the retries. A message the bot does not take comes back out of her chat, so her page can offer to send it again. One sent again with the same id runs once.
6. **Safety rules for a public link** (`webchat.py`):
   - Only the listed host names are served: 127.0.0.1, localhost, `*.trycloudflare.com` and `ANGATLO_PUBLIC_HOST`. This stops DNS rebinding.
   - Every POST must come from her own page. Its Origin must match the Host header, and Sec-Fetch-Site must say same-origin when the browser sends it. Uploads also carry a header of their own, so a browser asks this site first before sending one from another site, and this site never agrees.
   - Photos and voice notes are refused until she agrees to start (G0).
   - A file's type comes from its first bytes, never from what the browser says. Each photo is saved again from its pixels alone (`photo_check.resave`), so its hidden data is gone.
   - Her files go only to her own cookie: anyone else gets a 404. They are served in byte ranges, which iPhone Safari needs for audio, and never cached.
   - Every answer carries the safety headers: a Content-Security-Policy for this site alone, no frames, `nosniff`, no referrer, and the camera and microphone for this site only.
   - Logs hold event names, error types and status codes: never her words, her id, her cookie or a file.
7. **Limits for one network address** (Cloudflare's `CF-Connecting-IP`; an IPv6 phone counts by its /64):
   - 120 messages and 600 page reads a minute;
   - 20 new chats an hour;
   - 100 MB of uploads an hour, and 300 MB a day;
   - ₹100 of Sarvam work an hour. Each message is counted at an estimate of what it may cost before the bot takes it, and given back when the bot does not take it. The estimate is a limit, not a bill: one long reply costs more than it counts, though over a whole case the estimate is above the cost. The day's spend guard is what caps the money (decision 9 says what that assumes about Sarvam's billing).

   Each maker also has the intake's 20 messages a minute, and at most 200 files and 50 MB of uploads. Uploads stop when all web chat files together reach 2 GB. The server takes at most 100 connections at once, for everyone together (`app.MAX_CONNECTIONS`). Past that it answers 503, and her page offers to send again. An upload is held whole until it ends, so slow uploads can take at most about 500 MB of memory.
8. **Voice.** Her voice notes are recorded in the phone's own format, which Sarvam takes, and stop at 28 s, inside Sarvam's 30 s limit. In web mode, replies are spoken as MP3 (`SarvamConfig.voice_codec`).
9. **Saving credit, on both channels.**
   - Fixed messages, such as the guide, the question to start and the button titles, are translated and spoken once per language, then kept (`runtime/phrases.py`). A message that carries her details is never kept.
   - The spend guard checks Sarvam's own limits before it charges (`runtime/spend.py`), so a call Sarvam would refuse costs nothing.
   - Since 15 Dec, each case may spend at most ₹25 in all (`SARVAM_CASE_RUPEES`), however long she chats or however often she changes language. That keeps one chat from using up the day for everyone only while the case limit is below the day's cap. On Render the cap is ₹50 (`render.yaml`), so one chat can use at most half of it. With the code's defaults, ₹25 a day and ₹25 a case, one chat can still use the whole day. A new chat gets a new limit, so one visitor who keeps starting new chats can still use up the day; the address limit below does not stop that. The demo helper's note to her is paid from her chat's limit too. The address limit stays at ₹100 an hour for the café Wi-Fi reason below, and `ANGATLO_ADDRESS_RUPEES_PER_HOUR` changes it.
   - A Sarvam call that may already have been worked on, after a timeout or an HTTP 500, is not sent again at once, because Sarvam may have charged for it (`adapters/http.py`). The failure goes back to the bot's own retries, and the spend guard counts each try. Before 6 Dec, one charge in the guard could hide up to three charges by Sarvam. So the rule holds within one call, not across the bot's tries. Only her voice note is tried again: the server runs her message up to three times (`server.RETRY_PAUSES`), so Sarvam can still bill one voice note up to three times, the same most as before, but the guard now charges each of them. Once Sarvam has heard or translated her words, a failure to count that call in the usage figures is only logged: run again for it, her message would pay Sarvam a second time. Only one message waits to run again at a time (`server.RERUNS_AT_ONCE`), as each holds one of the bot's four workers while it waits. While one does, another that fails is given up at once, and she is asked to send it again, so a long Sarvam outage cannot hold every worker. All this rests on Sarvam not billing a request it turned away (HTTP 408, 425, 429 or 503), which is sent again within one charge, up to three times. Sarvam's docs tell clients to retry a 429 or a 503 with backoff, but do not say whether those are billed (read 6 Dec 2026). If they were, the guard could count fewer calls than Sarvam bills.
10. **The helper console.** A web maker has no number to call. So her task page has a **Write to her** box, whose text reaches her chat through her queue, and it shows her last 20 chat lines. In her queue, the words first check that her task is still there and still hers, with the same case and kind (SQLite can give a deleted task's number to the next new task), so they never bring back a chat that was just deleted. Every console form (closing a task, Write to her, her shop profile) also carries the case and kind it was opened for, so a page opened before her task's number went to another maker's task sends and saves nothing. The console stays on 127.0.0.1:8001, never on the tunnel.
11. **Delete.** Her chat, her files, and her case's helper tasks and timeline go with her case, in one transaction (`SqliteCaseStore.purge`). So does a task that asked a helper to reach her before any case of hers was saved (her first message was lost, and "send it again" could not reach her either): no case leads to it, so it is found by her id in it. Only the goodbye stays on her screen.
    - **Idle web chats.** A web chat left idle for 30 days is deleted the same way, when the bot starts and then once a day (`runtime/idle_chats.py`). Idle means no new line in her chat, no new file, and no change to her case or her shop. Opening her chat to read it does not count. A message her page sends again does count, as its line's time moves on. Without that, a message whose first try stopped before the bot kept it could be sent again just as her chat was deleted, and point to a file already gone. It counts even if the bot then turns the message away, as too busy or as another message under the same id: her page is in use, and a message the bot was too busy for stays in it, marked not sent, for her to send again. A WhatsApp maker is never deleted for being idle.
    - Each run deletes at most 100 chats, one after another, each through her own queue, so a deletion never runs at the same time as a message of hers. Each delete is queued only once the one before it has run, so the clean-up holds one of the bot's four workers at most, and a maker's message waits behind one delete at most. If she wrote something since the check, her chat is kept. The log gives counts only, never whose chat. With more than 100 due, the rest wait for the next day, so a chat can stay a day or more past its 30 days.
    - A chat with a message the bot took but did not finish (kept in the intake journal) is not idle. That message runs at the next start in web mode; deleted first, the chat would come back with it as a new case. A message that ran, but whose row the bot could not then clear from the journal (the log says so), is told apart by its inbox claim, held from when it ran until the next start. It does not keep her chat: its row goes with her, so a restart cannot run it again into a new case.
    - SQLite overwrites deleted rows (`secure_delete`). Once all her rows are deleted, one checkpoint copies the overwritten pages into the database file and empties its write-ahead file (`angatlo.db-wal`). While it waits for a reader or writer, the checkpoint holds back every other writer, so it waits at most a quarter of a second (`ERASE_WAIT_SECONDS`). If it cannot finish, because the database is busy, SQLite reports an error or any other error comes up, the log says "deleted rows not yet erased from the database files" with that reason (no error goes up to the delete, which stands either way), the console's top bar says since when, and the next delete or the next day's run tries again. A day's run erases only then: with no erase left unfinished, a reader could keep it waiting, and the console would warn of rows left behind when none were. If a day passes with no erase finished, the log line is an error. One erase runs at a time, so one that finished never hides a later one's failure. A delete that comes while one runs does not wait for it: the running erase goes once more when it ends, so her rows are still erased, and erases hold one of the bot's four workers at most. Until one succeeds, the older copies stay on disk. The time is kept in memory only: after a restart, the clean-up's first run erases again and sets it anew if that fails. Rows deleted before this change can still be in the file's free space: one `VACUUM`, run with the bot stopped, clears them.

## Consequences

**Good**

- The user tests and the finale no longer depend on Meta.
- The agent, the rules, the label maker and the listing check did not change, so all their tests still hold.
- She needs only a phone browser: no app and no account.
- Her photos' hidden data, such as her kitchen's location, never reaches the database.
- The phrase cache and the spend guard fix save Sarvam credit on WhatsApp too.

**Costs and risks**

- **No notifications.** A reply that comes later, such as after a helper's FSSAI check, waits until she opens the page. Web push could come later.
- **The address changes.** A quick tunnel's address changes each time it starts, and her cookie belongs to the old address. So every maker starts over, though her case stays in the console. A fixed address needs a named tunnel and a domain, or another tunnel service with an account. That is the team leader's decision.
- **Anyone with the link can open a chat.** The limits make abuse slow and visible, not impossible.
  - One address alone can use up the day's Sarvam cap. Its ₹100 an hour is more than the usual cap of ₹25 a day, and as much as the user-test days' cap of ₹100. The spend guard then refuses every Sarvam call until the next day, for every maker. The money stays capped (with decision 9's assumption about Sarvam's billing), but voice, translation and label reading stop.
  - Everyone on one Wi-Fi shares one address, which allows about five full cases an hour. A lower limit per address would stall a group of makers on one café's Wi-Fi. So the team shares the link only with makers, watches the console's spend, and starts a new tunnel if spend climbs while nobody is testing ([Team setup](../../TEAM-SETUP.md), section 10).
  - There is no CAPTCHA and no proof of work.
- **The Origin check needs the public name.** It relies on the quick tunnel passing its `trycloudflare.com` name through as the Host header. Cloudflare's docs give `httpHostHeader` an empty default, which leaves the Host header as it came. The live run on 4 Dec confirmed it: through a quick tunnel, the page's own requests passed the Origin check, and a request with another site's Origin got 403.
- **iPhone.** Edge cannot stand in for iPhone Safari, so one check on a real iPhone is needed.
- **Known limits from the code and security reviews of 3 Dec.** Four were fixed on 4 Dec:
  - The team can now correct a kept translation, or forget a language's kept translations after Sarvam changes its model (`python -m angatlo.cli.phrases`). The team's language review uses it.
  - A body that has not all arrived in time is refused (408): 2 minutes for a photo or a voice note, 20 seconds for anything else. Her page offers to send it again.
  - The answer to a crash (500) carries the safety headers too.
  - The console's health bar counts only the timers of the makers the channel in use reaches. While the web chat runs, a WhatsApp maker's timers wait, unfired, until WhatsApp is back.

  These are left, each for the reason given:
  - A WebM or MP4 voice note's length is not read before Sarvam is paid. Her page stops at 28 s, so only a script sends a longer one. It is charged 25 paise, then refused, and counted against its address's spend.
  - With her chat open in two tabs, one tab can show a line that is then taken back. The next check for new lines puts it right.
  - A button's title in her chat comes from her page. The console shows it ("tapped …"), but the bot acts on the button's id only.
  - Voice notes are kept with their container's own data, such as the recording app's name. Only photos are cleaned, as a photo can carry the place it was taken.
  - On the laptop, `__Host-` cookies for localhost are shared by every port. Through the tunnel, each address has its own.
  - The translation model is not part of a kept translation's key. After Sarvam changes the model, the team runs `forget` for each language.
- **From the code and security reviews of 6 Dec**, fixed the same day:
  - Web chats left idle for 30 days are deleted, and deleted rows are overwritten in the database file and its write-ahead file (decision 11).
  - A helper's words never bring back a chat deleted just before them (decision 10).
  - The server takes at most 100 connections at once (decision 7).
  - A Sarvam call that may have been charged is not sent again at once (decision 9).
  - When Sarvam is busy for a moment, her voice note is heard again a little later, instead of the bot saying it did not understand.

  Left:
  - One address can use up the day's Sarvam cap (see above).
  - The spend guard gives nothing back when Sarvam turns a call away, so it counts high: while Sarvam is down, each voice note counts up to three times against the day's cap, even when Sarvam charged nothing (decision 9). A long outage can use up the cap, and then voice, translation and label reading stop until the next day. It could count low only if Sarvam bills a call it turned away, which decision 9 assumes it does not: the up to three sends inside one charge would then count as one.
  - Whether Sarvam bills a request it turned away is not confirmed (decision 9). Only Sarvam can say, and a refund for such calls would rest on the same answer.
  - The 100 connections are shared by everyone. A flood can fill them, and then every maker's page says "not sent, send again" until it passes. The cap is there so that a flood cannot use up the laptop's memory and stop the bot. Keeping a share for each address would need a new limiter, which is left for after judging. Until then the team starts a new tunnel ([Team setup](../../TEAM-SETUP.md), section 10).

## Sources

- **Meta's restriction notice** for the "Angatlo" business (2 Dec 2026), as pasted by the team leader, and Meta's review of 3 Dec 2026, which kept it. They are not public, so they are not linked or quoted.
- **The bot's log**, 3 Dec 2026: Meta's error 131031 on every send.
- **Sarvam**, "Saaras" model page, section "Limits" (at most 30 seconds on the real-time REST endpoint; the formats include MP4, M4A, OGG and WebM), read through Context7's copy of Sarvam's docs on 3 Dec 2026: <https://docs.sarvam.ai/api/api-guides-tutorials/models/saaras>
- **Sarvam**, "Speech to Text" overview, section "Supported Audio Formats & MIME Types", read the same way on the same day: <https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/overview>
- **Sarvam**, "Set audio format for output" (text to speech: `output_audio_codec` takes `mp3`, among others, for `bulbul:v3`), read the same way on the same day: <https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/how-to/set-audio-format-for-output>
- **Sarvam** pricing, read on 30 Nov 2026 (the spend guard's prices): <https://www.sarvam.ai/api-pricing>
- **Sarvam**, "Errors & Troubleshooting", section "HTTP status quick reference" (retry 429, 500, 502 and 503 with backoff; nothing on whether those are billed), and "Billing & payments", read through Context7's copy of Sarvam's docs on 6 Dec 2026: <https://docs.sarvam.ai/api/getting-started/errors-troubleshooting>, <https://docs.sarvam.ai/api/platform/billing>
- **Cloudflare One** docs, "Origin parameters", `httpHostHeader` (empty by default: the Host header is not changed), found by a web search on 3 Dec 2026, and confirmed by the live run on 4 Dec: <https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/cloudflared-parameters/origin-parameters/>
- **The web chat plan** approved on 3 Dec 2026, and the code and security reviews of the build on 3 Dec 2026.
