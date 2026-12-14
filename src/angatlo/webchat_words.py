"""The chat page's own words: its buttons, its menu and its notices, in each language the bot speaks.

The bot's messages are written once in English and translated as they are sent (agent/messages.py). These few
are the page's, so they are written here in each language and its own script, and the page shows the set for
the language she picks (webchat.py hands the page all four). The page fills in {limit}, {step} and {name}.
They follow the WhatsApp guide's words (cli/whatsapp_guide.py). A speaker of each language should read them.

Her first screen is in one language, English until she or her phone picks another, and names each language
once: four in a list (ORDER), and the other seven behind one row (OTHER_LANGUAGES). A maker who reads one
script sees a screen of eleven as noise.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

ZWNJ = "‌"  # zero-width non-joiner: keeps an English word's letters apart, as people write them

ORDER = ("en-IN", "kn-IN", "te-IN", "hi-IN")  # the language buttons on her first screen, by Sarvam's code
NAMES = MappingProxyType({"en-IN": "English", "kn-IN": "ಕನ್ನಡ", "te-IN": "తెలుగు", "hi-IN": "हिन्दी"})

# The other languages she can use, in the order the "more languages" sheet lists them. The page's own words are
# not written in them, so its buttons stay in the page's language; Angatlo's replies are in hers.
OTHER_LANGUAGES = MappingProxyType({
    "ta-IN": "தமிழ்", "ml-IN": "മലയാളം", "mr-IN": "मराठी", "bn-IN": "বাংলা", "gu-IN": "ગુજરાતી", "od-IN": "ଓଡ଼ିଆ",
    "pa-IN": "ਪੰਜਾਬੀ",
})
# "Check my food label" in each, sent as her first message when she taps its name, so the chat opens in it
# (FIRST_MESSAGES in agent/messages.py holds the same for the four buttons). No speaker has read these yet.
OTHER_FIRST_MESSAGES = MappingProxyType({
    "ta-IN": "என் உணவு லேபிளைச் சரிபார்க்கவும்",
    "ml-IN": "എന്റെ ഭക്ഷണ ലേബൽ പരിശോധിക്കൂ",
    "mr-IN": "माझे फूड लेबल तपासा",
    "bn-IN": "আমার খাবারের লেবেল পরীক্ষা করুন",
    "gu-IN": "મારું ફૂડ લેબલ તપાસો",
    "od-IN": "ମୋ ଖାଦ୍ୟ ଲେବଲ ଯାଞ୍ଚ କରନ୍ତୁ",
    "pa-IN": "ਮੇਰਾ ਫੂਡ ਲੇਬਲ ਚੈੱਕ ਕਰੋ",
})
# Beside each name, so anyone can read the list: a helper, a relative, a judge
ENGLISH_NAMES = MappingProxyType({
    "en-IN": "English", "kn-IN": "Kannada", "te-IN": "Telugu", "hi-IN": "Hindi", "ta-IN": "Tamil",
    "ml-IN": "Malayalam", "mr-IN": "Marathi", "bn-IN": "Bengali", "gu-IN": "Gujarati", "od-IN": "Odia",
    "pa-IN": "Punjabi",
})
_WEB_TAGS = MappingProxyType({"od": "or"})  # Sarvam's code for Odia is not the web's


def html_lang(language: str) -> str:
    """The lang tag a browser knows for one of Sarvam's codes, so it picks the right font and voice."""
    tag = language[:2]
    return _WEB_TAGS.get(tag, tag)


@dataclass(frozen=True)
class LanguageRow:
    """A language she can pick: a tap on its row sends `first`, which starts her chat in it."""
    code: str  # Sarvam's
    tag: str  # the web's (html_lang)
    name: str  # in its own script
    english: str
    first: str


def language_rows(names: Mapping[str, str], first_messages: Mapping[str, str]) -> tuple[LanguageRow, ...]:
    return tuple(LanguageRow(code, html_lang(code), name, ENGLISH_NAMES[code], first_messages[code])
                 for code, name in names.items())


WORDS = MappingProxyType({
    "en-IN": MappingProxyType({
        "subtitle": "Food label helper",
        "tagline": "Get your food label right, and get ready to sell online.",
        "pick": "Pick your language to start",
        "go": "Start",
        "how_photo": "Send a photo",
        "how_photo_sub": "of your label",
        "how_questions": "Answer questions",
        "how_questions_sub": "by voice or typing",
        "how_label": "Get a new label",
        "how_label_sub": "and an online listing",
        "more_languages": "7 more languages",
        "more_some": "Tamil, Bengali…",
        "more_title": "More languages",
        "more_languages_lead": "Tap one to start, or just type or speak in it. Angatlo answers in the same "
                               "language.",
        "any_language": "Or just type or speak in your own language. Angatlo answers in it.",
        "privacy": "Your chat is saved so you can carry on later. Delete it any time from the menu.",
        "type_here": "Type here",
        "send": "Send",
        "photo": "Photo",
        "gallery": "Gallery",
        "speak": "Speak",
        "recording": "Recording",
        "stop": "Stop and send",
        "cancel": "Cancel",
        "menu": "Menu",
        "start": "Start, or carry on",
        "help": "How it works",
        "helper": "Talk to a helper",
        "delete": "Delete my data",
        "page_language": "Page language",
        "close": "Close",
        "sending": "Sending…",
        "not_sent": "Not sent.",
        "tap_again": "Tap to try again.",
        "offline": "No connection. Trying again…",
        "too_long": "Too long. Please send at most {limit} letters at a time.",
        "wait": "Too many messages at once. Please wait a minute.",
        "agree_first": "Please answer the question above first. Then you can send photos and voice notes.",
        "not_photo": "This photo could not be opened. Please take it again.",
        "photo_too_big": "This photo is too big. Please take it again.",
        "voice_failed": "The voice note did not record. Please speak again, or type.",
        "no_mic": "Please allow the microphone to speak, or type instead.",
        "uploads_full": "No more files can be sent now. Please type, or talk to a helper from the menu.",
        "photo_alt": "Photo",
        "voice_note": "Voice note",
        "open_full": "Open full size",
        "download_pdf": "Download to print (PDF)",
        "helper_name": "JanAI Café helper",
        "steps": "Your steps",
        "step_now": "Step {step} of 4 · {name}",
        "steps_done": "All 4 steps done",
        "writing": "Angatlo is writing…",
        "step_photos": "Photos",
        "step_questions": "Questions",
        "step_label": "New label",
        "step_online": "Sell online",
        "scan": "Scan to open on your phone",
        "scan_alt": "QR code that opens this chat",
    }),
    "kn-IN": MappingProxyType({
        "subtitle": "ಆಹಾರ ಲೇಬಲ್ ಸಹಾಯಕ",
        "tagline": f"ನಿಮ್ಮ ಆಹಾರ ಲೇಬಲ್ ಸರಿಪಡಿಸಿ, ಆನ್{ZWNJ}ಲೈನ್{ZWNJ}ನಲ್ಲಿ ಮಾರಾಟಕ್ಕೆ ಸಿದ್ಧರಾಗಿ.",
        "pick": "ಆರಂಭಿಸಲು ನಿಮ್ಮ ಭಾಷೆ ಆಯ್ಕೆಮಾಡಿ",
        "go": "ಆರಂಭಿಸಿ",
        "how_photo": "ಫೋಟೋ ಕಳುಹಿಸಿ",
        "how_photo_sub": f"ನಿಮ್ಮ ಲೇಬಲ್{ZWNJ}ನದು",
        "how_questions": "ಪ್ರಶ್ನೆಗಳಿಗೆ ಉತ್ತರಿಸಿ",
        "how_questions_sub": "ಮಾತನಾಡಿ ಅಥವಾ ಟೈಪ್ ಮಾಡಿ",
        "how_label": "ಹೊಸ ಲೇಬಲ್ ಪಡೆಯಿರಿ",
        "how_label_sub": f"ಮತ್ತು ಆನ್{ZWNJ}ಲೈನ್ ಲಿಸ್ಟಿಂಗ್",
        "more_languages": "ಇನ್ನೂ 7 ಭಾಷೆಗಳು",
        "more_some": "ತಮಿಳು, ಬಂಗಾಳಿ…",
        "more_title": "ಇನ್ನಷ್ಟು ಭಾಷೆಗಳು",
        "more_languages_lead": "ಆರಂಭಿಸಲು ಒಂದನ್ನು ಒತ್ತಿ, ಅಥವಾ ಅದರಲ್ಲೇ ಟೈಪ್ ಮಾಡಿ ಅಥವಾ ಮಾತನಾಡಿ. Angatlo ಅದೇ "
                               "ಭಾಷೆಯಲ್ಲಿ ಉತ್ತರಿಸುತ್ತದೆ.",
        "any_language": "ಅಥವಾ ನಿಮ್ಮ ಭಾಷೆಯಲ್ಲೇ ಟೈಪ್ ಮಾಡಿ ಅಥವಾ ಮಾತನಾಡಿ. Angatlo ಅದರಲ್ಲೇ ಉತ್ತರಿಸುತ್ತದೆ.",
        "privacy": "ನಂತರ ಮುಂದುವರಿಸಲು ನಿಮ್ಮ ಚಾಟ್ ಉಳಿಯುತ್ತದೆ. ಮೆನುವಿನಿಂದ ಯಾವಾಗ ಬೇಕಾದರೂ ಅಳಿಸಿ.",
        "type_here": "ಇಲ್ಲಿ ಟೈಪ್ ಮಾಡಿ",
        "send": "ಕಳುಹಿಸಿ",
        "photo": "ಫೋಟೋ",
        "gallery": "ಗ್ಯಾಲರಿ",
        "speak": "ಮಾತನಾಡಿ",
        "recording": "ರೆಕಾರ್ಡ್ ಆಗುತ್ತಿದೆ",
        "stop": "ನಿಲ್ಲಿಸಿ, ಕಳುಹಿಸಿ",
        "cancel": "ರದ್ದುಮಾಡಿ",
        "menu": "ಮೆನು",
        "start": "ಆರಂಭಿಸಿ ಅಥವಾ ಮುಂದುವರಿಸಿ",
        "help": "ಇದು ಹೇಗೆ ಕೆಲಸ ಮಾಡುತ್ತದೆ",
        "helper": "ಸಹಾಯಕರೊಂದಿಗೆ ಮಾತನಾಡಿ",
        "delete": "ನನ್ನ ಡೇಟಾ ಅಳಿಸಿ",
        "page_language": "ಪುಟದ ಭಾಷೆ",
        "close": "ಮುಚ್ಚಿ",
        "sending": "ಕಳುಹಿಸಲಾಗುತ್ತಿದೆ…",
        "not_sent": "ಕಳುಹಿಸಲಾಗಲಿಲ್ಲ.",
        "tap_again": "ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಲು ಒತ್ತಿ.",
        "offline": "ಸಂಪರ್ಕ ಇಲ್ಲ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಲಾಗುತ್ತಿದೆ…",
        "too_long": "ತುಂಬಾ ಉದ್ದವಾಗಿದೆ. ಒಮ್ಮೆಗೆ {limit} ಅಕ್ಷರಗಳವರೆಗೆ ಮಾತ್ರ ಕಳುಹಿಸಿ.",
        "wait": "ಒಮ್ಮೆಗೆ ತುಂಬಾ ಸಂದೇಶಗಳು. ದಯವಿಟ್ಟು ಒಂದು ನಿಮಿಷ ಕಾಯಿರಿ.",
        "agree_first": "ಮೊದಲು ಮೇಲಿನ ಪ್ರಶ್ನೆಗೆ ಉತ್ತರಿಸಿ. ನಂತರ ಫೋಟೋ ಮತ್ತು ವಾಯ್ಸ್ ನೋಟ್ ಕಳುಹಿಸಬಹುದು.",
        "not_photo": "ಈ ಫೋಟೋ ತೆರೆಯಲು ಆಗಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಮತ್ತೆ ತೆಗೆಯಿರಿ.",
        "photo_too_big": "ಈ ಫೋಟೋ ತುಂಬಾ ದೊಡ್ಡದಾಗಿದೆ. ದಯವಿಟ್ಟು ಮತ್ತೆ ತೆಗೆಯಿರಿ.",
        "voice_failed": "ವಾಯ್ಸ್ ನೋಟ್ ರೆಕಾರ್ಡ್ ಆಗಲಿಲ್ಲ. ಮತ್ತೆ ಮಾತನಾಡಿ, ಅಥವಾ ಟೈಪ್ ಮಾಡಿ.",
        "no_mic": f"ಮಾತನಾಡಲು ಮೈಕ್ರೋಫೋನ್{ZWNJ}ಗೆ ಅನುಮತಿ ನೀಡಿ, ಅಥವಾ ಟೈಪ್ ಮಾಡಿ.",
        "uploads_full": "ಈಗ ಇನ್ನಷ್ಟು ಫೈಲ್ ಕಳುಹಿಸಲು ಆಗುವುದಿಲ್ಲ. ಟೈಪ್ ಮಾಡಿ, ಅಥವಾ ಮೆನುವಿನಿಂದ ಸಹಾಯಕರೊಂದಿಗೆ ಮಾತನಾಡಿ.",
        "photo_alt": "ಫೋಟೋ",
        "voice_note": "ವಾಯ್ಸ್ ನೋಟ್",
        "open_full": "ಪೂರ್ಣ ಗಾತ್ರದಲ್ಲಿ ತೆರೆಯಿರಿ",
        "download_pdf": f"ಮುದ್ರಿಸಲು ಡೌನ್{ZWNJ}ಲೋಡ್ ಮಾಡಿ (PDF)",
        "helper_name": "JanAI Café ಸಹಾಯಕರು",
        "steps": "ನಿಮ್ಮ ಹಂತಗಳು",
        "step_now": "ಹಂತ {step}/4 · {name}",
        "steps_done": "ಎಲ್ಲಾ 4 ಹಂತಗಳು ಮುಗಿದಿವೆ",
        "writing": "Angatlo ಬರೆಯುತ್ತಿದೆ…",
        "step_photos": "ಫೋಟೋಗಳು",
        "step_questions": "ಪ್ರಶ್ನೆಗಳು",
        "step_label": "ಹೊಸ ಲೇಬಲ್",
        "step_online": f"ಆನ್{ZWNJ}ಲೈನ್ ಮಾರಾಟ",
        "scan": f"ನಿಮ್ಮ ಫೋನ್{ZWNJ}ನಲ್ಲಿ ತೆರೆಯಲು ಸ್ಕ್ಯಾನ್ ಮಾಡಿ",
        "scan_alt": "ಈ ಚಾಟ್ ತೆರೆಯುವ QR ಕೋಡ್",
    }),
    "te-IN": MappingProxyType({
        "subtitle": "ఆహార లేబుల్ సహాయకుడు",
        "tagline": f"మీ ఆహార లేబుల్ సరిచేసుకోండి, ఆన్{ZWNJ}లైన్{ZWNJ}లో అమ్మడానికి సిద్ధంగా ఉండండి.",
        "pick": "మొదలుపెట్టడానికి మీ భాషను ఎంచుకోండి",
        "go": "మొదలుపెట్టండి",
        "how_photo": "ఫోటో పంపండి",
        "how_photo_sub": f"మీ లేబుల్{ZWNJ}ది",
        "how_questions": "ప్రశ్నలకు జవాబివ్వండి",
        "how_questions_sub": "మాట్లాడి లేదా టైప్ చేసి",
        "how_label": "కొత్త లేబుల్ పొందండి",
        "how_label_sub": f"ఆన్{ZWNJ}లైన్ లిస్టింగ్ కూడా",
        "more_languages": "మరో 7 భాషలు",
        "more_some": "తమిళం, బెంగాలీ…",
        "more_title": "మరిన్ని భాషలు",
        "more_languages_lead": "మొదలుపెట్టడానికి ఒకదాన్ని నొక్కండి, లేదా అందులోనే టైప్ చేయండి లేదా మాట్లాడండి. "
                               "Angatlo అదే భాషలో జవాబిస్తుంది.",
        "any_language": "లేదా మీ భాషలోనే టైప్ చేయండి లేదా మాట్లాడండి. Angatlo అందులోనే జవాబిస్తుంది.",
        "privacy": "తర్వాత కొనసాగించడానికి మీ చాట్ సేవ్ అవుతుంది. మెనూ నుండి ఎప్పుడైనా తొలగించవచ్చు.",
        "type_here": "ఇక్కడ టైప్ చేయండి",
        "send": "పంపండి",
        "photo": "ఫోటో",
        "gallery": "గ్యాలరీ",
        "speak": "మాట్లాడండి",
        "recording": "రికార్డ్ అవుతోంది",
        "stop": "ఆపి పంపండి",
        "cancel": "రద్దు చేయండి",
        "menu": "మెనూ",
        "start": "మొదలుపెట్టండి లేదా కొనసాగించండి",
        "help": "ఇది ఎలా పనిచేస్తుంది",
        "helper": "సహాయకులతో మాట్లాడండి",
        "delete": "నా డేటా తొలగించండి",
        "page_language": "పేజీ భాష",
        "close": "మూసివేయండి",
        "sending": "పంపుతోంది…",
        "not_sent": "పంపబడలేదు.",
        "tap_again": "మళ్లీ ప్రయత్నించడానికి నొక్కండి.",
        "offline": "కనెక్షన్ లేదు. మళ్లీ ప్రయత్నిస్తోంది…",
        "too_long": "చాలా పొడవుగా ఉంది. ఒకసారి {limit} అక్షరాల వరకు మాత్రమే పంపండి.",
        "wait": "ఒకేసారి చాలా సందేశాలు. దయచేసి ఒక నిమిషం ఆగండి.",
        "agree_first": "ముందుగా పై ప్రశ్నకు జవాబు ఇవ్వండి. తర్వాత ఫోటోలు, వాయిస్ నోట్లు పంపవచ్చు.",
        "not_photo": "ఈ ఫోటో తెరవలేకపోయాం. దయచేసి మళ్లీ తీయండి.",
        "photo_too_big": "ఈ ఫోటో చాలా పెద్దది. దయచేసి మళ్లీ తీయండి.",
        "voice_failed": "వాయిస్ నోట్ రికార్డ్ కాలేదు. మళ్లీ మాట్లాడండి, లేదా టైప్ చేయండి.",
        "no_mic": f"మాట్లాడటానికి మైక్రోఫోన్{ZWNJ}కు అనుమతి ఇవ్వండి, లేదా టైప్ చేయండి.",
        "uploads_full": "ఇప్పుడు ఇంకా ఫైళ్లు పంపలేరు. టైప్ చేయండి, లేదా మెనూ నుండి సహాయకులతో మాట్లాడండి.",
        "photo_alt": "ఫోటో",
        "voice_note": "వాయిస్ నోట్",
        "open_full": "పూర్తి పరిమాణంలో తెరవండి",
        "download_pdf": f"ప్రింట్ కోసం డౌన్{ZWNJ}లోడ్ చేయండి (PDF)",
        "helper_name": "JanAI Café సహాయకులు",
        "steps": "మీ దశలు",
        "step_now": "దశ {step}/4 · {name}",
        "steps_done": "మొత్తం 4 దశలు పూర్తయ్యాయి",
        "writing": "Angatlo రాస్తోంది…",
        "step_photos": "ఫోటోలు",
        "step_questions": "ప్రశ్నలు",
        "step_label": "కొత్త లేబుల్",
        "step_online": f"ఆన్{ZWNJ}లైన్ అమ్మకం",
        "scan": f"మీ ఫోన్{ZWNJ}లో తెరవడానికి స్కాన్ చేయండి",
        "scan_alt": f"ఈ చాట్{ZWNJ}ను తెరిచే QR కోడ్",
    }),
    "hi-IN": MappingProxyType({
        "subtitle": "फ़ूड लेबल सहायक",
        "tagline": "अपना फ़ूड लेबल सही करें, और ऑनलाइन बेचने के लिए तैयार हो जाएँ।",
        "pick": "शुरू करने के लिए अपनी भाषा चुनें",
        "go": "शुरू करें",
        "how_photo": "फ़ोटो भेजें",
        "how_photo_sub": "अपने लेबल की",
        "how_questions": "सवालों के जवाब दें",
        "how_questions_sub": "बोलकर या लिखकर",
        "how_label": "नया लेबल पाएँ",
        "how_label_sub": "और ऑनलाइन लिस्टिंग",
        "more_languages": "7 और भाषाएँ",
        "more_some": "तमिल, बंगाली…",
        "more_title": "और भाषाएँ",
        "more_languages_lead": "शुरू करने के लिए एक भाषा दबाएँ, या उसी में लिखें या बोलें। Angatlo उसी भाषा में "
                               "जवाब देता है।",
        "any_language": "या सीधे अपनी भाषा में लिखें या बोलें। Angatlo उसी में जवाब देता है।",
        "privacy": "बाद में आगे बढ़ने के लिए आपकी चैट सेव रहती है। मेनू से इसे कभी भी मिटा सकते हैं।",
        "type_here": "यहाँ लिखें",
        "send": "भेजें",
        "photo": "फ़ोटो",
        "gallery": "गैलरी",
        "speak": "बोलें",
        "recording": "रिकॉर्ड हो रहा है",
        "stop": "रोकें और भेजें",
        "cancel": "रद्द करें",
        "menu": "मेनू",
        "start": "शुरू करें या आगे बढ़ें",
        "help": "यह कैसे काम करता है",
        "helper": "सहायक से बात करें",
        "delete": "मेरा डेटा मिटाएँ",
        "page_language": "पेज की भाषा",
        "close": "बंद करें",
        "sending": "भेजा जा रहा है…",
        "not_sent": "नहीं भेजा गया।",
        "tap_again": "दोबारा भेजने के लिए दबाएँ।",
        "offline": "कनेक्शन नहीं है। फिर से कोशिश हो रही है…",
        "too_long": "बहुत लंबा है। एक बार में {limit} अक्षर तक ही भेजें।",
        "wait": "एक साथ बहुत सारे संदेश। कृपया एक मिनट रुकें।",
        "agree_first": "पहले ऊपर दिए सवाल का जवाब दें। फिर आप फ़ोटो और वॉइस नोट भेज सकते हैं।",
        "not_photo": "यह फ़ोटो खुल नहीं पाई। कृपया फिर से लें।",
        "photo_too_big": "यह फ़ोटो बहुत बड़ी है। कृपया फिर से लें।",
        "voice_failed": "वॉइस नोट रिकॉर्ड नहीं हुआ। फिर से बोलें, या लिखें।",
        "no_mic": "बोलने के लिए माइक्रोफ़ोन की अनुमति दें, या लिखें।",
        "uploads_full": "अभी और फ़ाइलें नहीं भेजी जा सकतीं। लिखें, या मेनू से सहायक से बात करें।",
        "photo_alt": "फ़ोटो",
        "voice_note": "वॉइस नोट",
        "open_full": "पूरे आकार में खोलें",
        "download_pdf": "प्रिंट के लिए डाउनलोड करें (PDF)",
        "helper_name": "JanAI Café सहायक",
        "steps": "आपके चरण",
        "step_now": "चरण {step}/4 · {name}",
        "steps_done": "चारों चरण पूरे हुए",
        "writing": "Angatlo लिख रहा है…",
        "step_photos": "फ़ोटो",
        "step_questions": "सवाल",
        "step_label": "नया लेबल",
        "step_online": "ऑनलाइन बिक्री",
        "scan": "अपने फ़ोन पर खोलने के लिए स्कैन करें",
        "scan_alt": "इस चैट को खोलने वाला QR कोड",
    }),
})
