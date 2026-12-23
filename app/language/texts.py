"""Every sentence we send, in four languages. No hours, prices or promises in here."""

import re
from collections.abc import Mapping
from datetime import date

from app.core.rules import Slot
from app.language.types import Language

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _in(english: str, hinglish: str, hindi: str, tamil: str) -> dict[Language, str]:
    return {
        Language.ENGLISH: english,
        Language.HINGLISH: hinglish,
        Language.HINDI: hindi,
        Language.TAMIL: tamil,
    }


def _same(text: str) -> dict[Language, str]:
    return dict.fromkeys(Language, text)


_TEXTS: Mapping[str, Mapping[Language, str]] = {
    "opener_not_reachable": _in(
        "Hi! We couldn't reach you to deliver your {brand} order. When should we come? "
        'For example, "tomorrow evening". Reply STOP to opt out.',
        "Hi! Aapka {brand} order deliver karne aaye the, par aapse baat nahi ho payi. "
        'Kab aayein? Jaise "kal shaam". Messages band karne ke liye STOP likhein.',
        "नमस्ते! आपका {brand} ऑर्डर देने के लिए आपसे संपर्क नहीं हो पाया। हम कब आएँ? "
        'जैसे "कल शाम"। संदेश बंद करने के लिए STOP लिखें।',
        "வணக்கம்! உங்கள் {brand} ஆர்டரை வழங்க உங்களைத் தொடர்புகொள்ள முடியவில்லை. "
        'எப்போது வரலாம்? உதாரணம்: "நாளை மாலை". செய்திகளை நிறுத்த STOP என அனுப்பவும்.',
    ),
    "opener_other": _in(
        "Hi! We couldn't complete the delivery of your {brand} order. When should we come? "
        'For example, "tomorrow evening". Reply STOP to opt out.',
        "Hi! Aapke {brand} order ki delivery poori nahi ho payi. Kab aayein? "
        'Jaise "kal shaam". Messages band karne ke liye STOP likhein.',
        "नमस्ते! आपके {brand} ऑर्डर की डिलीवरी पूरी नहीं हो पाई। हम कब आएँ? "
        'जैसे "कल शाम"। संदेश बंद करने के लिए STOP लिखें।',
        "வணக்கம்! உங்கள் {brand} ஆர்டரின் டெலிவரியை முடிக்க இயலவில்லை. எப்போது வரலாம்? "
        'உதாரணம்: "நாளை மாலை". செய்திகளை நிறுத்த STOP என அனுப்பவும்.',
    ),
    "english_line": _same("You can also reply in English."),
    "hinglish_line": _same("Hindi mein bhi reply kar sakte hain."),
    "propose_slot": _in(
        "Shall we come on {date}, {slot}? Or reply morning, afternoon or evening.",
        "Kya hum {date}, {slot} ko aayein? Ya subah, dopahar ya shaam likhein.",
        "क्या हम {date}, {slot} को आएँ? या सुबह, दोपहर या शाम लिखें।",
        "{date}, {slot} வரலாமா? அல்லது காலை, மதியம், மாலை என்று பதில் அனுப்பவும்.",
    ),
    "confirm_slot": _in(
        "We'll schedule it for {date}, {slot}. Is that correct?",
        "{date}, {slot} ko delivery rakh dein? Sahi hai?",
        "{date}, {slot} को डिलीवरी रखें? क्या यह सही है?",
        "{date}, {slot} டெலிவரி செய்யலாமா? இது சரியா?",
    ),
    "booked": _in(
        "Done. Your delivery is scheduled for {date}, {slot}.",
        "Ho gaya. Aapki delivery {date}, {slot} ke liye schedule hai.",
        "हो गया। आपकी डिलीवरी {date}, {slot} के लिए तय है।",
        "பதிவு செய்யப்பட்டது. உங்கள் டெலிவரி {date}, {slot}.",
    ),
    "sunday": _in(
        "We don't deliver on Sundays. Would {date}, {slot} work?",
        "Sunday ko delivery nahi hoti. Kya {date}, {slot} theek rahega?",
        "रविवार को डिलीवरी नहीं होती। क्या {date}, {slot} ठीक रहेगा?",
        "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. {date}, {slot} சரியாக இருக்குமா?",
    ),
    "too_far": _in(
        "The latest we can schedule is {date}. Would {slot} work?",
        "Hum zyada se zyada {date} tak schedule kar sakte hain. Kya {slot} theek rahega?",
        "हम अधिक से अधिक {date} तक डिलीवरी रख सकते हैं। क्या {slot} ठीक रहेगा?",
        "அதிகபட்சம் {date} வரை மட்டுமே திட்டமிட முடியும். {slot} சரியாக இருக்குமா?",
    ),
    "slot_over": _in(
        "That time has passed. Would {date}, {slot} work?",
        "Woh samay nikal chuka hai. Kya {date}, {slot} theek rahega?",
        "वह समय निकल चुका है। क्या {date}, {slot} ठीक रहेगा?",
        "அந்த நேரம் கடந்துவிட்டது. {date}, {slot} சரியாக இருக்குமா?",
    ),
    "ask_when": _in(
        "Which day and time suit you: morning, afternoon or evening?",
        "Kaunsa din aur samay theek rahega: subah, dopahar ya shaam?",
        "कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "எந்த நாள், எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    ),
    "ask_change": _in(
        "What should we change: the day or the time?",
        "Kya badalna hai: din ya samay?",
        "क्या बदलना है: दिन या समय?",
        "எதை மாற்ற வேண்டும்: நாளையா அல்லது நேரத்தையா?",
    ),
    "unclear": _in(
        "Sorry, I didn't understand. Which day should we deliver: today, tomorrow or later? "
        "Morning, afternoon or evening?",
        "Maaf kijiye, samajh nahi aaya. Delivery kis din karein? Subah, dopahar ya shaam?",
        "माफ़ कीजिए, समझ नहीं आया। डिलीवरी किस दिन करें? सुबह, दोपहर या शाम?",
        "மன்னிக்கவும், புரியவில்லை. எந்த நாளில் டெலிவரி செய்யலாம்? காலை, மதியம் அல்லது மாலை?",
    ),
    "unclear_offer": _in(
        "Sorry, I didn't understand. Shall we come on {date}, {slot}? "
        "Reply yes, or send another day or time.",
        "Maaf kijiye, samajh nahi aaya. Kya hum {date}, {slot} ko aayein? "
        "Haan likhein, ya doosra din ya samay bhejein.",
        "माफ़ कीजिए, समझ नहीं आया। क्या हम {date}, {slot} को आएँ? हाँ लिखें, या दूसरा दिन या समय भेजें।",
        "மன்னிக்கவும், புரியவில்லை. {date}, {slot} வரலாமா? "
        "ஆம் என்று பதில் அனுப்பவும், அல்லது வேறு நாள் அல்லது நேரத்தை அனுப்பவும்.",
    ),
    "note_call": _in(
        "The courier will be asked to call before coming.",
        "Courier se kahenge ki aane se pehle call karein.",
        "कूरियर से कहेंगे कि आने से पहले कॉल करें।",
        "வருவதற்கு முன் அழைக்கும்படி கூரியரிடம் சொல்வோம்.",
    ),
    "note_family": _in(
        "The courier will be asked to hand it to your family.",
        "Courier se kahenge ki parcel aapke parivaar ko de dein.",
        "कूरियर से कहेंगे कि पार्सल आपके परिवार को दे दें।",
        "உங்கள் குடும்பத்தினரிடம் கொடுக்கும்படி கூரியரிடம் சொல்வோம்.",
    ),
    "choose_again": _in(
        "The courier could not accept that time. Which other day or time suits you?",
        "Courier us samay ke liye haan nahi kar paya. Aur kaunsa din ya samay theek rahega?",
        "कूरियर वह समय स्वीकार नहीं कर पाया। और कौन सा दिन या समय ठीक रहेगा?",
        "அந்த நேரத்தைக் கூரியர் ஏற்க முடியவில்லை. வேறு எந்த நாள் அல்லது நேரம் வசதி?",
    ),
    "not_booked_yet": _in(
        "Nothing is booked yet. Which day or time suits you?",
        "Abhi kuch book nahi hua hai. Kaunsa din ya samay theek rahega?",
        "अभी कुछ बुक नहीं हुआ है। कौन सा दिन या समय ठीक रहेगा?",
        "இன்னும் எதுவும் பதிவாகவில்லை. எந்த நாள் அல்லது நேரம் வசதி?",
    ),
    "needs_human": _in(
        "We could not confirm this yet. Our team is checking it.",
        "Abhi hum ise confirm nahi kar paye. Hamari team dekh rahi hai.",
        "अभी हम इसकी पुष्टि नहीं कर पाए। हमारी टीम देख रही है।",
        "இதை இன்னும் உறுதி செய்ய முடியவில்லை. எங்கள் குழு சரிபார்க்கிறது.",
    ),
    "handover": _in(
        "I'm passing this to our team. They'll reply here.",
        "Yeh baat hamari team tak pahuncha rahe hain. Woh yahin jawab denge.",
        "यह बात हमारी टीम तक पहुँचा रहे हैं। वे यहीं जवाब देंगे।",
        "இதை எங்கள் குழுவிடம் தெரிவிக்கிறோம். அவர்கள் இங்கேயே பதிலளிப்பார்கள்.",
    ),
    "change_to_desk": _in(
        "Your delivery is already scheduled for {date}, {slot}. "
        "I'm passing your change to our team.",
        "Aapki delivery pehle se {date}, {slot} ke liye schedule hai. "
        "Aapka badlav hamari team tak pahuncha rahe hain.",
        "आपकी डिलीवरी पहले से {date}, {slot} के लिए तय है। आपका बदलाव हमारी टीम तक पहुँचा रहे हैं।",
        "உங்கள் டெலிவரி ஏற்கனவே {date}, {slot} என முடிவாகியுள்ளது. "
        "உங்கள் மாற்றத்தை எங்கள் குழுவிடம் தெரிவிக்கிறோம்.",
    ),
    "already_handled": _in(
        "This order has already been handled, so I can't change it here. Our team can help.",
        "Is order par kaam ho chuka hai, isliye yahan badlav nahi ho sakta. "
        "Hamari team madad kar sakti hai.",
        "इस ऑर्डर पर काम हो चुका है, इसलिए यहाँ बदलाव नहीं हो सकता। हमारी टीम मदद कर सकती है।",
        "இந்த ஆர்டர் ஏற்கனவே கையாளப்பட்டது, எனவே இங்கே மாற்ற முடியாது. எங்கள் குழு உதவ முடியும்.",
    ),
    "no_promise": _in(
        "I can't offer a discount or refund. Which day and time suit you for the delivery?",
        "Yahan discount ya refund nahi diya ja sakta. Delivery ke liye kaunsa din aur samay "
        "theek rahega?",
        "यहाँ छूट या रिफंड नहीं दिया जा सकता। डिलीवरी के लिए कौन सा दिन और समय ठीक रहेगा?",
        "இங்கே தள்ளுபடி அல்லது பணத்தைத் திரும்ப வழங்க முடியாது. டெலிவரிக்கு எந்த நாள், எந்த நேரம் வசதி?",
    ),
    "no_promise_offer": _in(
        "I can't offer a discount or refund. Shall we still come on {date}, {slot}?",
        "Yahan discount ya refund nahi diya ja sakta. Kya hum {date}, {slot} ko aayein?",
        "यहाँ छूट या रिफंड नहीं दिया जा सकता। क्या हम {date}, {slot} को आएँ?",
        "இங்கே தள்ளுபடி அல்லது பணத்தைத் திரும்ப வழங்க முடியாது. {date}, {slot} வரலாமா?",
    ),
    "opted_out": _in(
        "Understood. We won't message you again.",
        "Theek hai. Ab hum aapko message nahi karenge.",
        "ठीक है। अब हम आपको संदेश नहीं भेजेंगे।",
        "சரி. இனி உங்களுக்குச் செய்தி அனுப்ப மாட்டோம்.",
    ),
    "close_politely": _in(
        "Sorry for the trouble. If you need help, contact {ops_contact}.",
        "Pareshani ke liye maafi. Madad chahiye ho to {ops_contact} par sampark karein.",
        "परेशानी के लिए क्षमा करें। मदद के लिए {ops_contact} पर संपर्क करें।",
        "சிரமத்திற்கு மன்னிக்கவும். உதவிக்கு {ops_contact} தொடர்புகொள்ளவும்.",
    ),
    "close_politely_no_contact": _in(
        "Sorry for the trouble. If you need help, reply here.",
        "Pareshani ke liye maafi. Madad chahiye ho to yahin reply karein.",
        "परेशानी के लिए क्षमा करें। मदद चाहिए हो तो यहीं जवाब दें।",
        "சிரமத்திற்கு மன்னிக்கவும். உதவி தேவைப்பட்டால் இங்கேயே பதில் அனுப்பவும்.",
    ),
    "thanks": _in(
        "You're welcome.",
        "Aapka swagat hai.",
        "आपका स्वागत है।",
        "மகிழ்ச்சி.",
    ),
    "reminder": _in(
        "A quick reminder about your order. When should we deliver it?",
        "Aapke order ke baare mein yaad dila rahe hain. Delivery kab karein?",
        "आपके ऑर्डर के बारे में याद दिला रहे हैं। डिलीवरी कब करें?",
        "உங்கள் ஆர்டர் பற்றிய நினைவூட்டல். எப்போது டெலிவரி செய்யலாம்?",
    ),
    "return_confirmed": _in(
        "Done. We've cancelled the delivery and the order will be returned.",
        "Ho gaya. Delivery cancel kar di gayi hai aur order wapas bhej diya jayega.",
        "हो गया। डिलीवरी रद्द कर दी गई है और ऑर्डर वापस भेज दिया जाएगा।",
        "டெலிவரி ரத்து செய்யப்பட்டது. ஆர்டர் திருப்பி அனுப்பப்படும்.",
    ),
    "address_updated": _in(
        "Thanks. Your address is updated.",
        "Dhanyavaad. Aapka address update ho gaya hai.",
        "धन्यवाद। आपका पता अपडेट हो गया है।",
        "நன்றி. உங்கள் முகவரி புதுப்பிக்கப்பட்டது.",
    ),
    "prepaid_requested": _in(
        "Done. You will get a payment link from the courier.",
        "Ho gaya. Aapko courier se payment link milega.",
        "हो गया। आपको कूरियर से पेमेंट लिंक मिलेगा।",
        "பதிவு செய்யப்பட்டது. கூரியரிடமிருந்து கட்டண இணைப்பு வரும்.",
    ),
}

KEYS = frozenset(_TEXTS)


def _words(text: str) -> tuple[str, ...]:
    return tuple(text.split())


_ENGLISH_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_HINDI_DAYS = ("सोम", "मंगल", "बुध", "गुरु", "शुक्र", "शनि", "रवि")
_TAMIL_DAYS = ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு")
_DAYS = {
    Language.ENGLISH: _ENGLISH_DAYS,
    Language.HINGLISH: _ENGLISH_DAYS,
    Language.HINDI: _HINDI_DAYS,
    Language.TAMIL: _TAMIL_DAYS,
}
_ENGLISH_MONTHS = _words("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec")
_MONTHS = {
    Language.ENGLISH: _ENGLISH_MONTHS,
    Language.HINGLISH: _ENGLISH_MONTHS,
    Language.HINDI: _words("जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर"),
    Language.TAMIL: _words("ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்"),
}
_SLOTS = {
    Slot.MORNING: _in("morning", "subah", "सुबह", "காலை"),
    Slot.AFTERNOON: _in("afternoon", "dopahar", "दोपहर", "மதியம்"),
    Slot.EVENING: _in("evening", "shaam", "शाम", "மாலை"),
}


def say(key: str, language: Language, **values: str) -> str:
    """One text with its values. A wrong key or value is a bug, so it raises at once."""
    template = _TEXTS[key][language]
    if set(_PLACEHOLDER.findall(template)) != set(values):
        raise ValueError(f"wrong placeholders for text {key!r}")
    # One pass that never looks at the inserted values, so a brand may contain braces.
    return _PLACEHOLDER.sub(lambda found: values[found[1]], template)


def say_date(day: date, language: Language) -> str:
    return f"{_DAYS[language][day.weekday()]} {day.day} {_MONTHS[language][day.month - 1]}"


def say_slot(slot: Slot, language: Language) -> str:
    return _SLOTS[slot][language]
