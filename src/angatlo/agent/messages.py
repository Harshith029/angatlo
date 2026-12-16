"""English source text for every message and button, translated into her language at send time
(runtime/compose.py). LANGUAGE_HINTS and FIRST_MESSAGES are the texts written in other scripts.

WhatsApp rejects a whole message when a reply button title is over 20 characters or there
are more than 3 buttons, so tests enforce both limits on every catalogue.
"""
from types import MappingProxyType

MAX_BUTTONS = 3
MAX_TITLE = 20
GUIDE = "guide"
GUIDE_WEB = "guide_web"  # the guide on the web chat, whose page has a Menu where WhatsApp has commands
_HOW_IT_WORKS = ("Namaste! I am Angatlo. I help home food makers get their food label right and get ready to sell "
                 "online.\n\n"
                 "How it works:\n"
                 "1. Send clear photos of your label: the front, the back and every side with writing.\n"
                 "2. Answer my questions by voice note or text, in your own language, or tap the buttons.\n"
                 "3. Check the corrected label I make, and approve it.\n"
                 "4. I check your online listing against ONDC's rules.\n\n")

MESSAGES = MappingProxyType({
    # how it works, then consent: her first message gets both (WhatsApp no longer tells a bot that a chat was
    # opened). The commands it names are the ones set on the number (cli/whatsapp_profile.py); the web chat's
    # page has the same three in its Menu (templates/chat.html).
    GUIDE: _HOW_IT_WORKS + ("Any time, send /help to see this again, /helper to talk to a JanAI Café helper, or "
                            "/delete to delete your data."),
    GUIDE_WEB: _HOW_IT_WORKS + ("Any time, open the Menu at the top of this page to see this again, talk to a JanAI "
                                "Café helper, or delete your data."),
    "welcome_consent": ("I keep your label photos and answers only to help you, and you can say 'delete' at any "
                        "time. Shall we start?"),
    "goodbye": "Okay. Message me any time if you change your mind.",
    "ask_photos": ("Please send clear photos of your label: the front, the back, and every side with "
                   "writing. Hold the phone steady, in good light."),
    "photo_problem": "This photo is {problem}. Please take it again, steady and in good light.",
    "reading": "Thank you! I am reading your label now. It takes a minute or two.",
    "summary": ("I checked {total} things on your label. Fine: {fine}. Missing: {missing}. Not clear: {unclear}. "
                "Let us fix them together, one by one."),
    "retake_parts": "I could not read these parts: {items}. Please send a clearer photo of them.",
    # questions
    "ask_category": "What kind of product is this?",
    "ask_food_name": "What is the name of this food? For example: Sambar powder.",
    "ask_ingredients": "Please tell me the ingredients, starting with the one you use most.",
    "ask_veg": "Is this food vegetarian?",
    "ask_additives": "Do you add any preservative, colour or other additive? Tell me which, or press None.",
    "ask_address": "Please tell me your business name and full address with PIN code.",
    "ask_fssai": "Please tell me your 14-digit FSSAI number.",
    "fssai_on_label": "Your label shows FSSAI number {number}. Is that your number?",
    "ask_net_qty": "How much is in one pack? For example: 200 g.",
    "ask_mrp": "What is the MRP, the maximum price, in rupees?",
    "ask_care": "Which phone number or email should customers use for complaints?",
    "ask_batch": "What is the batch number of this lot? Or press New batch and I will make one.",
    "batch_made": "Your batch number is {batch}. I will print it on your label.",
    "ask_packing_date": "On which date did you pack this batch?",
    "ask_shelf_basis": "How do you know how long it stays good?",
    "ask_shelf_days": "How many days does it stay good?",
    "ask_storage": "I will write: '{storage}' Is that right?",  # the storage line ends with its own full stop
    "ask_storage_text": "How should customers store it?",
    "ask_allergens": "Your ingredients include {groups}. I will add '{line}' to the label. Is that right?",
    "ask_nutrition": "Your label needs nutrition values per 100 g from a lab report. Do you have one?",
    "ask_unit_cost": "How much does one pack cost you to make, with ingredients and packing, in rupees?",
    "ask_selling_price": "At what price do you want to sell one pack online, in rupees?",
    "ask_annual_sales": "Roughly how much do you sell in a year, in rupees?",
    "ask_other_states": "Do you want to sell to buyers in other states?",
    "ask_gst_registered": "Do you have GST registration?",
    "readback": "I understood: {value}. Is that correct?",  # fits a typed answer and a voice note alike
    "not_understood": "Sorry, I did not catch that. Please say it again slowly, or type it.",
    "demo_helper_note": "In this demo, the café helper's step is simulated.",  # demo_helper.py, demo only
    # the AI's spending limits are reached (runtime/spend.py): said plainly, never a silent wait
    "ai_budget_used": "The AI cannot read your label just now, because its spending limit is reached.",
    "voice_paused": "I cannot listen to voice notes just now, because the AI's spending limit is reached. "
                    "Please type it instead.",
    "demo_budget_day": "This is a demo, so no café helper will read it. The demo's AI budget for today is used up. "
                       "It starts again at midnight India time: please send your photos again after that.",  # demo only
    "demo_budget_new_day": "This is a demo, so no café helper will read it. A new day has started, so the demo's AI "
                           "budget has started again: please send your photos again now.",  # demo only
    "demo_budget_case": "This is a demo, so no café helper will read it. This chat has used up its AI limit. To try "
                        "again, open the Menu and tap Start a new chat.",  # demo only
    "try_again": "Sorry, something went wrong on my side. Please send that again in a minute.",
    # helpers and waiting
    "helper_takes_over": "A helper at your nearby JanAI Café will help with {topic}. I will message you when it is done.",
    "waiting": "A helper is still working on {topic}. I will message you as soon as it is done.",
    "human_requested": "Okay. A café helper will contact you soon.",
    # label
    "rendering": "Your corrected label is being made now.",
    "label_ready": "Here is your corrected label. Please check it carefully. Shall I use this label?",
    "dates_expired": "A batch packed on {packed} with a shelf life of {days} days is already past its use-by date "
                     "({use_by}), so I cannot make a label for it. Please tell me the packing date and the shelf "
                     "life again.",
    "use_by_passed": "The use-by date on your pack, {use_by}, has already passed, so I cannot make a label for this "
                     "batch. Please tell me the packing date and the shelf life again.",
    "dates_in_future": "The packing date {packed} has not come yet. I make a label only for a batch you have "
                       "already packed. Please tell me the packing date again when it is packed.",
    "batch_not_saved": "I could not save the record of this batch, so your approval is not final yet. "
                       "Please tap the button to approve your label again.",
    # price and where to sell
    "price_review": ("One pack costs you Rs {unit_cost}. After the app's {commission}% commission, the lowest "
                     "safe price is Rs {floor}. You chose Rs {price}. Shall I use Rs {price}?"),
    "price_review_courier": ("One pack costs you Rs {unit_cost}. After the app's {commission}% commission and "
                             "Rs {courier} for the courier, the lowest safe price is Rs {floor}. You chose "
                             "Rs {price}. Shall I use Rs {price}?"),
    "price_above_mrp": "Rs {price} is more than the MRP on your label, Rs {mrp}. You cannot sell above the MRP. "
                       "Please give a price of Rs {mrp} or less.",
    "price_below_floor": ("Careful: at Rs {price} you lose money on each pack. The lowest safe price is "
                          "Rs {floor}. Please choose a higher price."),
    "mrp_below_floor": ("The lowest safe price for one pack is Rs {floor}, but your MRP is Rs {mrp}, so you would lose "
                        "money on each pack. Please give a new MRP. I will then make a new label for you to approve."),
    # where she may sell, one message for each GST reason (registration.GstReason)
    "register_fssai_steps": ("To sell food you need an FSSAI registration. If your yearly sales are up to Rs 1.5 crore, "
                             "apply for the basic registration on FoSCoS (foscos.fssai.gov.in); above that you need "
                             "a licence. I do not apply for you. A helper at your nearby JanAI Café can help you "
                             "apply."),
    "gst_state_unknown": ("One more check: in some States the GST limit for selling food is lower than Rs 40 lakh a "
                          "year. In Manipur, Mizoram, Nagaland and Tripura it is Rs 10 lakh. In Arunachal Pradesh, "
                          "Meghalaya, Puducherry, Sikkim, Telangana and Uttarakhand it is Rs 20 lakh. If your shop is "
                          "in one of these, tell your café helper."),
    "radius_registered_state": ("You have GST registration, but you chose to sell only inside your own state, so "
                                "your listing stays in your state."),
    "radius_registered": "You have GST registration, so your listing can reach buyers in every state.",
    "radius_other_states": ("Selling to buyers in other states needs GST registration (CGST Act, section "
                            "24(i)). Until you register, your listing stays in your own state."),
    "radius_over_threshold": "Your yearly sales are above the GST limit, so you need GST registration.",
    "radius_pan_enrolment": ("You can sell online inside your own state once you enrol on the GST portal with "
                             "your PAN (Notification 34/2023-Central Tax). Your listing stays in your state."),
    "fssai_licence_needed": ("Your yearly sales are above Rs 1.5 crore, so you need an FSSAI licence, not a "
                             "registration. A café helper will check whether it is a state or a central licence."),
    # listing
    "checking_listing": "I am now checking your online listing against ONDC's rules.",
    "validator_down": "The ONDC checker is not answering. I will try again in a minute.",
    "listing_needs_fix": "The listing check found a problem with {problem}. Let us fix it.",
    # Until a real seller app takes Angatlo on, her listing is kept as a test listing: she is told so plainly.
    "listing_passes": ("Your listing passes ONDC's checks. Please read it once more: {name}, {quantity}. MRP Rs {mrp}, "
                       "your price Rs {price}. FSSAI number {fssai}. Batch number {batch}. It can reach buyers in "
                       "{where}. Shall I submit it as a test listing? It will not go live on ONDC yet."),
    "later_ok": "Okay. Press Submit when you are ready.",
    "submitting": "Submitting your test listing now.",
    "submitted": ("Done! Your test listing is saved (reference {reference}). It is not live on ONDC, so buyers "
                  "cannot see it yet."),
    # Until when her batch may be sold (channels.py): FSSAI's e-commerce rule, read as written ("30 percent or 45 days")
    "freshness": ("Batch {batch}: you can sell it yourself, in your shop or at fairs, until {use_by}, the use-by date "
                  "on your label. Online, on ONDC or any app, FSSAI's rule is that food must reach the buyer with 30% "
                  "of its shelf life or 45 days still left. So online orders of this batch must reach buyers by "
                  "{online_by}."),
    # data and closing
    "confirm_delete": "Do you want me to delete everything about your case? This cannot be undone.",
    "kept": "Okay, nothing was deleted.",
    "deleted": "Done. Everything about your case is deleted. Thank you for trying Angatlo.",
    # button titles (20 characters or fewer)
    "btn_yes": "Yes",
    "btn_no": "No",
    "btn_correct": "Correct",
    "btn_change": "Change",
    "btn_later": "Later",
    "btn_delete": "Yes, delete",
    "btn_keep": "No, keep",
    "btn_spice": "Masala / spice",
    "btn_pickle": "Pickle",
    "btn_snack": "Snack",
    "btn_veg": "Veg",
    "btn_nonveg": "Non-veg",
    "btn_none": "None",
    "btn_new_batch": "New batch",
    "btn_lab_report": "Lab report",
    "btn_own_trial": "My own test",
    "btn_not_tested": "Not tested",
    "btn_have_report": "I have one",
    "btn_not_yet": "Not yet",
    "btn_approve_label": "Approve label",
    "btn_use_price": "Use this price",
    "btn_submit": "Submit",
})

# The web chat's own wording for a message that names WhatsApp's commands (runtime/compose.py).
WEB_WORDING = MappingProxyType({GUIDE: GUIDE_WEB})

# Under the guide on WhatsApp while her language is not known yet (she has written only in Latin letters, or sent
# only a photo), one line in each script: "For replies in Kannada, type in Kannada." Typing in her script turns
# every reply into her language (languages.py). Sent as written, never translated; a Kannada speaker still has to
# check the Kannada line. The web chat needs none: its first screen lists every language (webchat_words.py).
LANGUAGE_HINTS = MappingProxyType({
    "kn-IN": "ಕನ್ನಡದಲ್ಲಿ ಉತ್ತರ ಬೇಕಾದರೆ, ಕನ್ನಡದಲ್ಲಿ ಟೈಪ್ ಮಾಡಿ.",
    "te-IN": "తెలుగులో జవాబులు కావాలంటే, తెలుగులో టైప్ చేయండి.",
    "hi-IN": "हिन्दी में जवाब चाहिए, तो हिन्दी में लिखें।",
})

# Her first message, one for each language the bot speaks, in its own script, by Sarvam's code (languages.py):
# WhatsApp suggests them (cli/whatsapp_profile.py) and the web chat's language buttons send them (webchat.py).
# Sent first, one starts her chat in its language. A speaker of each should check them.
FIRST_MESSAGES = MappingProxyType({
    "en-IN": "Check my food label",
    "kn-IN": "ನನ್ನ ಆಹಾರ ಲೇಬಲ್ ಪರಿಶೀಲಿಸಿ",
    "te-IN": "నా ఆహార లేబుల్ తనిఖీ చేయండి",
    "hi-IN": "मेरा फ़ूड लेबल जाँचें",
})

HANDOFF_TOPICS = MappingProxyType({
    "verify_fssai": "checking your FSSAI number",
    "register_fssai": "your FSSAI registration",
    "fssai_licence": "your FSSAI licence",
    "unreadable_label": "reading your label",
    "couldnt_understand": "your last answer",
    "label_change": "the change to your label",
    "nutrition_report": "the nutrition values from your lab report",
    "book_lab": "a lab test for nutrition values",
    "shelf_life_test": "a shelf-life test",
    "listing_error": "your online listing",
    "render_failed": "making your label",
    "label_delivery": "sending your label to you",
    "maker_asked": "your question",
    "message_lost": "your last message",
})


# What a helper settles when her answers could not settle one label item (a "resolve:<item>" task).
ITEM_TOPICS = MappingProxyType({
    "name_front": "the food's name", "ingredients": "the ingredients", "nutrition": "the nutrition information",
    "veg_mark": "the veg mark", "additives": "the additives", "address": "your name and address",
    "fssai": "your FSSAI number", "net_qty": "the net quantity", "mrp": "the MRP",
    "consumer_care": "the customer care number", "batch": "the batch number", "dates": "the dates",
    "storage": "the storage line", "allergens": "the allergen line", "language": "the label's language",
})


def topic(kind: str) -> str:
    base, _, item = kind.partition(":")
    if base == "resolve" and item in ITEM_TOPICS:
        return f"{ITEM_TOPICS[item]} on your label"
    return HANDOFF_TOPICS.get(base, "your case")
