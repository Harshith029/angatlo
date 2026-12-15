# Angatlo: what the team needs to set up (by 30 November)

Claude is building the code. These are the things only you can do, because they need your own accounts, phones or eyes.

## 1. WhatsApp (one person, about 30 minutes)
1. Make a Meta developer account at developers.facebook.com and create an app of type **Business**.
2. Add the **WhatsApp** product to the app. Note the **Phone number ID** and the **WhatsApp Business Account ID** of the free test number.
3. Add your test phones as recipients (each teammate's phone and the demo phone), and verify each one with the code WhatsApp sends. The test number can message only a few verified phones, so check the limit WhatsApp Manager shows.
4. The temporary access token stops working after 24 hours. Instead:
   - In Business Settings, create a **System User**.
   - Give it a **permanent token** with the `whatsapp_business_messaging` and `whatsapp_business_management` permissions.
5. Note the **App Secret** (App settings → Basic). It lets our server check that messages really come from WhatsApp.

## 2. Sarvam (voice, translation and understanding answers)
- Sign up at dashboard.sarvam.ai and create an **API key**.
- Note how many free credits you get.

## 3. Google Gemini (backup for reading label photos)
- Create a free API key at aistudio.google.com.
- Use it only on **test labels**. Free-tier data may be used by Google, so never send real makers' data to it.

## Keeping keys safe
- Never paste keys into chat, WhatsApp groups or GitHub.
- Put them in a file named `.env` in the `angatlo` folder on the laptop. Copy `.env.example`, which lists each name, and fill in the values. `.env` never goes to GitHub.
- For `WHATSAPP_VERIFY_TOKEN`, make up any long random string. On the day of the first phone run you type the same string into the webhook settings of the Meta app.
- To check the keys, run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.check` in PowerShell from the `angatlo` folder. It says what is missing or wrong, tests each key with one free call, asks Meta whether it will deliver the bot's replies, and never shows a key. Even when everything passes, send the bot one message from a phone: Meta can hold back replies in ways the check can't see, as it did on 2–3 December.

## 4. Label photos for the accuracy test (by 1 December)
- Photograph **20 real packaged-food labels** from shops: pickles, masalas and snacks.
- For each product, take the front, the back and every side with writing. Hold the phone steady, in good light.
- On an iPhone, first set Settings > Camera > Formats to Most Compatible, so the photos save as JPEG. HEIC photos cannot be read.
- Don't photograph people, bills or ID cards.
- Keep the photos in a private shared folder, never on GitHub.
- Also copy them into one folder on the laptop. The photo check is tuned on them. It can still send back a photo that is readable, so look at any photo it sends back before you take it again.

## 5. Blind grading (5 labels by 2 December, 15 by 8 December)
- Two teammates grade each label's 15 items (fine / missing / unclear) **from the photos alone**, before seeing any AI result.
- The sheets:
  - Put each label's photos in a folder of its own inside one folder, for example `bakeoff\label-01\`, `bakeoff\label-02\`.
  - Then, in PowerShell from the `angatlo` folder, run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.bakeoff template C:\angatlo-labels\bakeoff`, giving the folder that holds the label folders. It writes two sheets there, which open in Excel or Google Sheets.
  - `labels.csv`: write each label's product type (pickle, spice_mix, snack...) and whether it has a single ingredient.
  - `grades.csv`: one row per item. The first grader fills `grader_a` and the second `grader_b`, each with fine, missing or unclear (f, m or u is enough). Where the two disagree, decide together and write it in `agreed`.
  - What counts as fine, missing or unclear for each item is in [the grading guide](docs/grading-guide.md).
- 5 labels pick the best label reader (2 December). The other 15 stay hidden until the final accuracy test.

## 6. Check the bot's messages in Kannada, Telugu and Hindi (by 6 December, before the user tests)
The bot writes its messages in English, and Sarvam translates them. One speaker of each language should read them before makers do: about 30 minutes each. If nobody in the team reads Kannada, ask a Kannada-speaking friend; until then, Kannada makers get Sarvam's words as they are.

1. On the laptop that runs the bot, in PowerShell, from the `angatlo` folder, make a sheet. This costs nothing:
   `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.phrases sheet te-IN`
   Use `kn-IN` for Kannada and `hi-IN` for Hindi. It writes `phrases-te-IN.csv` and says how many messages the bot has translated so far.
2. An empty `sent_now` means the bot has not sent that message in this language yet. To see every message as the bot would send it, run the same line with `--fill` at the end. Sarvam then translates the rest first, within the day's cap: at most about ₹8 for a language, and the line says the exact amount before it starts.
3. Open the sheet in Excel or Google Sheets. In each row, read `english` and `sent_now`. If `sent_now` is wrong or doesn't sound natural to a home food maker, write better words in `corrected`. Leave `corrected` empty when it reads well.
   - Follow the `rules` column: keep every number and /command exactly as the English has them, add no other /command, and keep a button to 20 characters.
   - Write in the language's own letters, not in English letters.
   - Don't change the other columns.
   - The rows that start with `page:` are the chat page's own buttons and notices. Correct them the same way. They are part of the page's code, so send the sheet to Claude as well.
4. Save it as **CSV UTF-8**. In Excel: File, Save As, "CSV UTF-8 (Comma delimited)". In Google Sheets: File, Download, "Comma-separated values". A plain CSV from Excel turns the letters into question marks.
5. Save the corrections into the bot:
   `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.phrases apply phrases-te-IN.csv`
   If a row breaks a rule, it names the row and saves nothing. Fix that row, save again and run it again. The bot sends the corrections from its next message on; no restart is needed.

To start a language over, `py -3.11 -m angatlo.cli.phrases forget te-IN` drops Sarvam's kept translations, and the bot asks Sarvam again the next time it sends each one. The team's corrections stay.

## 7. Real users (7 and 8 December)
- Line up **3 to 5 makers** and **2 to 3 shops** for short tests.
- Ask for consent before any photo or recording, and keep their names and numbers only in the private lead list.

## 8. GitHub (when you are ready)
- Tell Claude, and it will create a **private** repository and push the code. Nothing is published without your OK.

## 9. Run the bot on WhatsApp (ANGATLO_CHANNEL=whatsapp; Meta has restricted it since 2 December)
1. Install the tunnel once: `winget install --id Cloudflare.cloudflared -e`.
2. Start the bot in PowerShell, from the `angatlo` folder: `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.app`. It listens only on this laptop (127.0.0.1, port 8000). Leave the window open; Ctrl+C stops it.
3. In a second PowerShell window, open the tunnel: `cloudflared tunnel --url http://127.0.0.1:8000`. Copy the `https://….trycloudflare.com` address it prints.
4. In the Meta app, open **WhatsApp**, then **Configuration**:
   - Callback URL: that address followed by `/webhook`;
   - Verify token: your `WHATSAPP_VERIFY_TOKEN`;
   - click **Verify and save**, then subscribe to the `messages` field.
5. The tunnel's address changes each time it starts, so repeat step 4 whenever you restart the tunnel.

Good to know:
- The bot keeps cases, waiting messages, timers and spending in `%LOCALAPPDATA%\Angatlo\angatlo.db`, and its log in `%LOCALAPPDATA%\Angatlo\logs\angatlo.log`. Neither is in OneDrive or on GitHub. The log never holds what a maker said.
- If the bot stops, start it again: it carries on where each maker was.
- **The helper console** is at http://127.0.0.1:8001 on this laptop, never through the tunnel. It lists what waits for a person, such as the FSSAI check. Open a task, do what it says, and save it: her case moves on and she gets the next message.
- Sarvam spending stops at ₹25 a day (`SARVAM_DAILY_RUPEES` in `.env`). Past that, replies are English text only, and label photos go to a café helper.
- Each case may also spend at most ₹25 in all (`SARVAM_CASE_RUPEES`), however long she chats or however often she changes language. Past that, the same happens for her case only. Messages the bot has already kept still go out in her language. She is told why her photos went to a helper, and a voice note gets "please type it instead".
- **Her shop profile.** Every task page links to "Her shop profile": her shop as buyers on ONDC will see it. Fill it in once: the shop name, address and PIN code, her city's STD code, her location pin (latitude,longitude from the map), the shop phone and email, the days and hours she takes orders, one https link to a photo of her product, customer care, and the barcode number if her pack has one. Type her state's full name, or its two-letter code such as AP: the console saves it as India Post spells it, and refuses a PIN code that India Post lists only in another state. The console checks it with ONDC's own rules, then shows whether her listing passes the check. Every shop is listed through Angatlo's **test** seller app, so nothing goes live on ONDC.
- **Where her listing reaches.** Without GST registration she may sell only inside her own state, so her listing covers just her state's PIN codes, taken from India Post's PIN code directory (`src/angatlo/india_post/`). With GST registration it covers all of India. India Post updates the directory monthly: to refresh it, put a data.gov.in API key in `.env` as `DATA_GOV_IN_API_KEY` (data.gov.in > My Account > Generate API key), then run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.pincodes --api` from the `angatlo` folder, and update the counts in `src/angatlo/india_post/README.md`.
- **If she presses Change on her label.** A "Correct her label" task opens with her label's name, ingredients, allergen line, and maker name and address, as they are now. Call her, change only what she says is wrong, and save. Empty the allergen line only if her label needs none. The bot draws her label again and asks her to approve it.
- This version upgrades the database file to version 2 the first time any part of it opens the file: the bot, the smoke test, and the `phrases` and `cost_report` commands all do, but the key check does not. The upgrade adds the shops table and keeps every case. An older copy of the bot then refuses that file, so update the code on every laptop that shares it. Before you run any of them for the first time, stop the bot and copy `angatlo.db` somewhere safe, with the `angatlo.db-wal` file beside it if there is one: that copy is the only way back to an older copy of the bot, and going back to it loses everything kept since (cases, messages and spending).
- **Her test listing.** When she approves her listing, the bot keeps it on this laptop as a test listing, with a reference such as `TEST-20261203-1`, and tells her plainly that it is not live on ONDC. It needs her shop profile first; without one, a café helper gets the task. Deleting her case deletes her test listings too.
- **Her corrected label.** Once her label has no gaps left, the bot draws it with the Microsoft Edge on this laptop (no other browser is needed). She gets it as a picture, and as a PDF with four A6 labels on an A4 sheet to print and cut. If Edge is missing, a café helper gets the task, and the bot's start-up log says so.
- **The FSSAI logo.** Until the official logo file from FSSAI is added as `src/angatlo/label_assets/fssai-logo.png`, every label is a draft: a dashed box stands where the logo goes, and the label says it is not ready to print. Never use a redrawn or third-party copy.

## 10. Run the web chat (the main channel since 3 December)
Meta restricted the Angatlo WhatsApp business on 2 December, so makers now chat on a web page. It is the same bot: the same questions, label check, corrected label, helper console and spending cap.

**The first time this version runs on a laptop**, before step 1: stop the old bot, then copy `%LOCALAPPDATA%\Angatlo\angatlo.db` somewhere safe, with the `angatlo.db-wal` file beside it if there is one. The smoke test (step 3) and the bot (step 4) both upgrade that file to version 2, and the copy is the only way back to an older copy of the bot (see section 9, "Good to know").

1. In `.env`, leave `ANGATLO_CHANNEL` empty, or set it to `web`. The WhatsApp values are not needed.
2. Check the keys: `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.check`. In web mode it checks Sarvam only and says WhatsApp is off.
3. Before each live session, run the smoke test: `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.smoke`. It makes one real call to each Sarvam service the bot uses and prints ok or FAILED for each, with the reason:
   - translation into Telugu;
   - speech;
   - hearing a voice note;
   - reading a test label.

   It costs about ₹1.41, counted in the day's cap. Fix anything that fails before makers arrive.
4. Start the bot in PowerShell, from the `angatlo` folder: `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.app`. If another program already uses port 8000 on this laptop (another project's Docker can), first run `$env:ANGATLO_PORT = "8010"`.
5. In a second PowerShell window, open the tunnel to the same port: `cloudflared tunnel --url http://127.0.0.1:8000` (or 8010). Keep this window open: closing it ends every maker's link.
6. Send makers the `https://….trycloudflare.com` address it prints. Or open that address on this laptop: the page then shows **Scan to open on your phone** with a QR code on the right, and a maker scans it with her phone's camera. The code needs a wide window: if it does not show, press F11 for full screen. On this laptop the page is also at http://127.0.0.1:8000 (or 8010), but without the QR code, because a phone cannot open that address.
7. On this laptop, keep the helper console open at http://127.0.0.1:8001. It lists what waits for a café helper. **Cases**, at the top, lists the latest cases with what each cost, and each case's page shows every step the bot took for her.
8. After a session, write down what each case cost, for the submission: `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.cost_report --out docs/cost-report.md`. It names no maker, only case ids.

What she sees:
- Angatlo's logo and four big buttons, one per language: ಕನ್ನಡ, తెలుగు, हिन्दी and English. Each starts the chat in that language.
- After she agrees to start: **Take a photo**, **Choose photos** and **Speak**. Before that, the page takes no photos or voice notes.
- Above her chat, once she agrees: her four steps, **Label photos**, **Questions**, **New label** and **Sell online**. The step she is on is yellow, and the steps she has finished are green with a tick. Her price questions come after her yes to the label, so they count as **Sell online**.
- Replies come as text and as a short voice note in her language. Her own voice notes stop at 28 seconds.
- Her corrected label shows as a picture she can open full size, with **Download to print (PDF)**.
- The **Menu** has: Start, or carry on; How it works; Talk to a helper; Delete my data.

Good to know:
- **No login.** The page knows her by a cookie on her phone, kept for 30 days from her last visit. On another phone or browser she starts a new chat.
- **Keep the same tunnel running** during user tests, and keep the laptop awake. A new tunnel address starts every maker's chat over, because her cookie belongs to the old address. Her case stays in the helper console.
- **Replies that come later**, such as after a helper's FSSAI check, wait in her chat until she opens the page. There are no notifications. While the page is open, it checks for replies every 2 seconds for a minute after she sends something, then every 10 seconds.
- **Write to her.** A web maker has no phone number, so her task page in the helper console has a **Write to her** box. What you type goes into her chat as from the JanAI Café helper, after anything the bot is still sending her. Write in her language. Her task page also shows her last 20 chat lines, and the task list shows her as "Web chat …" with the last four letters of her id.
- **WhatsApp makers** show "(nothing reaches her now)" in the console while the web chat runs. Their cases, timers and waiting messages are kept, not run, so switching back to `ANGATLO_CHANNEL=whatsapp` carries on where they were.
- **Limits on the public link.** Anyone with the link can open a chat, so one network address (one phone on mobile data, or everyone on one Wi-Fi) gets at most:
  - 120 messages and 600 page reads a minute;
  - 20 new chats an hour;
  - 100 MB of uploads an hour, and 300 MB a day;
  - about ₹100 of Sarvam work an hour, which is about five full cases (`ANGATLO_ADDRESS_RUPEES_PER_HOUR`). Each message is counted at an estimate of what it may cost before the bot takes it.

  Past a limit, she sees "Too many messages at once. Please wait a minute." Each maker may upload 200 files and 50 MB in all: photos up to 5 MB each, and voice notes up to 2 MB each. Uploads stop when all web chat files together reach 2 GB; the console's top bar shows the total. The bot also serves at most 100 connections at once, for everyone together. Past that, her page says the message was not sent and offers to send it again. If makers keep seeing that while few are testing, someone may be flooding the link: close the tunnel and start a new one.

  ₹100 an hour is more than the day's usual cap of ₹25, so one address alone can use up the day's Sarvam spending. Then voice, translation and label reading stop for every maker until the next day. So share the link only with makers, never in a public group.
- **Her photos** are saved again without their hidden data, such as the phone's name and the GPS position of her kitchen.
- **Delete my data** removes her case, her chat and her files. Only the goodbye stays on her screen.
- **Idle web chats are deleted after 30 days.** A web chat with no new line, no new file and no change to her case or shop for 30 days is deleted the same way. This runs when the bot starts, then once a day. Opening the chat only to read it does not count. WhatsApp makers are never deleted this way, and neither is a web chat with a message the bot took but has not finished: that message runs first. Each run deletes at most 100 chats, so if more than 100 are due, some go a day or more after their 30 days. The web chat started on 4 Dec, so nothing is deleted before 3 Jan 2027. The bot's log says how many chats were deleted, never whose. A log line "deleted rows not yet erased from the database files" means the erase after a delete did not finish, so older copies of the deleted rows are still on disk, in `angatlo.db` and `angatlo.db-wal`. The end of the line says why: `reason=busy` means something else was using the database at that moment; any other reason means SQLite itself failed, for example on a full disk or a file it cannot write. Until an erase finishes, the console's top bar also says "Deleted rows not yet erased, since" and the time it first failed. The next delete or the next day's run tries again. If the top bar keeps showing it, or a day later the log line turns into an error: for `reason=busy`, something is holding the database open, such as a database viewer, a backup copy in progress or another `angatlo` command, so close it; for any other reason, check the laptop's free disk space and the log lines just before it.
- **Spending.** Fixed messages, such as the guide, the question to start and the button titles, are translated and spoken once per language and then reused, so only the first chat in each language pays for them. A full case costs about ₹10 to ₹15 of Sarvam. When Sarvam is down, the bot tries each voice note up to three times, and the cap counts every try even when Sarvam charged nothing, so a long outage can use up the day's cap. Raising `SARVAM_DAILY_RUPEES` for the user-test days is the team leader's decision. If the console's spend keeps rising while nobody is testing, someone else may have the link: close the tunnel and start a new one. Every maker then starts over, but her case stays in the console.

### The public demo on Render's free plan

The same web chat can run in a container on Render, for the judges (README "Deploy on Render", ADR 0005). The settings it uses, all optional and empty on this laptop (`.env.example` has them):

| Setting | What it does | On this laptop | On Render |
|---|---|---|---|
| `ANGATLO_HOST` | the address the chat listens on; the helper console always stays on 127.0.0.1 | `127.0.0.1` | `0.0.0.0` |
| `ANGATLO_BROWSER_CHANNEL` | the browser that draws labels | `msedge` | `chromium` (the light headless shell) |
| `ANGATLO_DEMO_HELPER` | `on`: a stand-in closes the two café-helper tasks a judge would wait on, and says the step is simulated | `off` | `on` |
| `ANGATLO_TRUST_FORWARDED` | `on`: her address for the limits comes from Render's `X-Forwarded-For` | `off` | `on` |
| `PORT`, `RENDER_EXTERNAL_HOSTNAME` | Render's own; used when `ANGATLO_PORT` and `ANGATLO_PUBLIC_HOST` are empty | not set | set by Render |
| `SARVAM_DAILY_RUPEES` | the day's Sarvam cap; on Render a restart starts the count again | `25` | `50` |
| `SARVAM_CASE_RUPEES` | what one case may spend on Sarvam in all; on Render a restart forgets it, with her chat | `25` | `25` |
| `ANGATLO_ADDRESS_RUPEES_PER_HOUR` | what one address's messages may cost in an hour, at an estimate | `100` | `100` |

The Sarvam key is pasted into Render's page by the user, never into a file.

## 11. The accuracy run (9 December)
This gives the number we publish: how often Angatlo calls a label item fine when the graders found it missing or unclear (the false-pass rate). It runs once, on the 15 held-out labels, after they are graded as in section 5.

1. Check that every item of every held-out label has one grade: `grader_a` and `grader_b` match, or `agreed` is filled in.
2. In PowerShell, from the `angatlo` folder, run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.evaluate C:\angatlo-labels\heldout --frozen bc1b6760dff1`. Give the folder that holds the held-out label folders. `bc1b6760dff1` is the version of the reader's instructions that the bake-off report of 1 December names. The run must use those instructions, never ones changed after seeing these labels.
3. Before any photo is sent, it stops and says why if:
   - a grade is missing;
   - the graders disagree and `agreed` is empty;
   - a label folder has no row in the sheets;
   - the instructions changed since the bake-off.

   Fix the sheet and run it again. Nothing is read until everything is ready.
4. It reads only with Sarvam's reader, which won the bake-off. It costs about ₹2 a photo, about ₹90 for 15 labels of 3 photos. Like the bake-off, it is not counted in the bot's daily cap. Each reading is saved in the folder, so after a crash or Ctrl+C, running it again reads only the labels not yet read.
5. It writes `docs/eval-report.md` and prints it:
   - the false-pass rate and its 95% range;
   - the false alarms and how often Angatlo and the graders agree;
   - the same three numbers for each label item;
   - every false pass;
   - each label that could not be read.

   Put the report in the submission as it is. With only 15 labels the range is wide, and the report says so.
