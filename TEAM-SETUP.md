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

## 6. Check the Telugu and Hindi messages (by 2 December)
- Claude will share every message the bot sends. Read them and fix anything that doesn't sound natural to a home food maker.

## 7. Real users (7 and 8 December)
- Line up **3 to 5 makers** and **2 to 3 shops** for short tests.
- Ask for consent before any photo or recording, and keep their names and numbers only in the private lead list.

## 8. GitHub (when you are ready)
- Tell Claude, and it will create a **private** repository and push the code. Nothing is published without your OK.

## 9. Run the bot for a phone test (the first one with Claude, 2 December)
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
- **Her shop profile.** Every task page links to "Her shop profile": her shop as buyers on ONDC will see it. Fill it in once: the shop name, address and PIN code, her city's STD code, her location pin (latitude,longitude from the map), the shop phone and email, the days and hours she takes orders, one https link to a photo of her product, customer care, and the barcode number if her pack has one. Type her state's full name, or its two-letter code such as AP: the console saves it as India Post spells it, and refuses a PIN code that India Post lists only in another state. The console checks it with ONDC's own rules, then shows whether her listing passes the check. Every shop is listed through Angatlo's **test** seller app, so nothing goes live on ONDC.
- **Where her listing reaches.** Without GST registration she may sell only inside her own state, so her listing covers just her state's PIN codes, taken from India Post's PIN code directory (`src/angatlo/india_post/`). With GST registration it covers all of India. India Post updates the directory monthly: to refresh it, put a data.gov.in API key in `.env` as `DATA_GOV_IN_API_KEY` (data.gov.in > My Account > Generate API key), then run `$env:PYTHONPATH = "src"; py -3.11 -m angatlo.cli.pincodes --api` from the `angatlo` folder, and update the counts in `src/angatlo/india_post/README.md`.
- **If she presses Change on her label.** A "Correct her label" task opens with her label's name, ingredients, allergen line, and maker name and address, as they are now. Call her, change only what she says is wrong, and save. Empty the allergen line only if her label needs none. The bot draws her label again and asks her to approve it.
- This version upgrades the database file to version 2 the first time it starts (it adds the shops table and keeps every case). An older copy of the bot then refuses that file, so update the code on every laptop that shares it.
- **Her test listing.** When she approves her listing, the bot keeps it on this laptop as a test listing, with a reference such as `TEST-20261203-1`, and tells her plainly that it is not live on ONDC. It needs her shop profile first; without one, a café helper gets the task. Deleting her case deletes her test listings too.
- **Her corrected label.** Once her label has no gaps left, the bot draws it with the Microsoft Edge on this laptop (no other browser is needed). She gets it as a picture, and as a PDF with four A6 labels on an A4 sheet to print and cut. If Edge is missing, a café helper gets the task, and the bot's start-up log says so.
- **The FSSAI logo.** Until the official logo file from FSSAI is added as `src/angatlo/label_assets/fssai-logo.png`, every label is a draft: a dashed box stands where the logo goes, and the label says it is not ready to print. Never use a redrawn or third-party copy.
