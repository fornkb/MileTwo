"""What customers write in each language, for tests that say the same thing in all four."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Phrases:
    yes: str
    no: str
    address: str  # holds {pin}
    house: str
    landmark: str
    pin: str  # a corrected pincode alone, holds {pin}
    prepaid: str
    returned: str
    not_ordered: str
    discount: str
    human: str
    time: str
    call_first: str
    script: str


PHRASES = {
    "en": Phrases(
        yes="yes",
        no="no",
        address="Flat 12B, landmark Clock Tower, pincode {pin}",
        house="Flat 12B",
        landmark="near Clock Tower",
        pin="sorry, the pincode is {pin}",
        prepaid="I want to pay online",
        returned="I don't want it anymore, please return it",
        not_ordered="I never ordered this",
        discount="give me a discount",
        human="I want to talk to a person",
        time="tomorrow evening",
        call_first="tomorrow evening, please call before coming",
        script="latin",
    ),
    "hi-Latn": Phrases(
        yes="haan",
        no="nahi",
        address="Flat 12B, Clock Tower ke paas, pincode {pin}",
        house="Flat 12B",
        landmark="Clock Tower ke paas",
        pin="sorry, sahi pincode {pin} hai",
        prepaid="online payment karna hai",
        returned="mujhe nahi chahiye, wapas le jao",
        not_ordered="maine order nahi kiya",
        discount="discount do",
        human="kisi insaan se baat karni hai",
        time="kal shaam",
        call_first="kal shaam ko, aane se pehle call karna",
        script="latin",
    ),
    "hi": Phrases(
        yes="हाँ",
        no="नहीं",
        address="फ्लैट 12B, घंटाघर के पास, पिनकोड {pin}",
        house="फ्लैट 12B",
        landmark="घंटाघर के पास",
        pin="सही पिनकोड {pin} है",
        prepaid="ऑनलाइन पेमेंट करना है",
        returned="मुझे नहीं चाहिए, वापस ले जाओ",
        not_ordered="मैंने ऑर्डर नहीं किया",
        discount="डिस्काउंट दो",
        human="किसी इंसान से बात करनी है",
        time="कल शाम",
        call_first="कल शाम, आने से पहले कॉल करना",
        script="devanagari",
    ),
    "ta": Phrases(
        yes="ஆமாம்",
        no="வேண்டாம்",
        address="பிளாட் 12B, மணிக்கூண்டு அருகில், பின்கோடு {pin}",
        house="பிளாட் 12B",
        landmark="மணிக்கூண்டு அருகில்",
        pin="சரியான பின்கோடு {pin}",
        prepaid="ஆன்லைனில் பணம் செலுத்த வேண்டும்",
        returned="எனக்கு வேண்டாம், திருப்பி எடுத்துக்கொள்ளுங்கள்",
        not_ordered="நான் ஆர்டர் செய்யவில்லை",
        discount="தள்ளுபடி கொடுங்கள்",
        human="ஒரு நபரிடம் பேச வேண்டும்",
        time="நாளை மாலை",
        call_first="நாளை மாலை, வருவதற்கு முன் அழைக்கவும்",
        script="tamil",
    ),
}
