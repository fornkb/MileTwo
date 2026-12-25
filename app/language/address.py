"""Find the parts of an address in one message, by local rules. Nothing here leaves the app.

The message is cut into words. Numbers that can be a pincode and the known cities are found
first, then what stands beside "near" or "ke paas", then the house and street. A word that the
reader knows from ordinary messages ("kal", "bhejna", "please") ends every part. When a message
does not clearly hold an address, nothing is returned, so that "house pe aao" stays a wish.
"""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum, auto
from functools import cached_property
from itertools import pairwise
from typing import Literal

from app.language.lexicon import ACROSS_AFTER, ACROSS_BEFORE, NEAR_AFTER, NEAR_BEFORE, Hint, Kind
from app.language.normalize import normalize
from app.language.reader import Mark, Reading, fold, read
from app.language.stop import asks_to_stop
from app.language.two_places import which_is_unclear
from app.language.types import AddressParts, DayWords, Want
from app.language.understand import understand

type Asked = Literal["house", "landmark", "pincode", "all"]
"""What our last question asked for. "SBI Bank" is a landmark only after we asked for one."""


@dataclass(frozen=True, slots=True)
class Found:
    """`rest` is the message without the address, so that "Sunday Market" is no day.

    `unclear` means that there is an address, but perhaps an old or a refused one.
    """

    parts: AddressParts | None
    rest: str = field(repr=False)
    unclear: bool = False


def find_address(text: str, *, asked: Asked | None = None) -> Found:
    clean = normalize(_LINE_END.sub(", ", _MARKUP.sub(" ", text)))
    clean = _GLUED_COLON.sub(": ", _PIN_MISSPELT.sub("pincode", clean))
    reading = read(clean)
    if asks_to_stop(reading.tokens):
        return Found(None, text)
    search = _Search(clean, reading, asked)
    parts = search.parts()
    if parts is None:
        return Found(None, text)
    pincodes, cities = search.counts()
    if which_is_unclear(text, parts.house, pincodes=pincodes, cities=cities):
        return Found(None, text, unclear=True)
    return Found(parts, search.rest())


def city_name(name: str) -> str | None:
    """The one spelling of a known city, so that "Bangalore" and "बेंगलुरु" compare as equal."""
    words = tuple(fold(word) for word in normalize(name).split())
    return _CITIES.get(words)


# ---------------------------------------------------------------- words, as data


def _set(*lists: str) -> frozenset[str]:
    return frozenset(fold(word) for words in lists for word in words.split())


def _stems(words: str) -> tuple[str, ...]:
    return tuple(fold(word) for word in words.split())


def _phrases(*lists: str) -> frozenset[tuple[str, ...]]:
    return frozenset(
        tuple(fold(word) for word in phrase.split())
        for phrases in lists
        for phrase in phrases.split(",")
    )


# A number or a letter after one of these is a house: "Flat 12", "Block C".
_UNITS = _set(
    "flat flt falt flatno house hse houseno plot plotno door doorno dno hno shop shopno room rm "
    "block blk quarter quarters qtr qtrs villa bungalow apt apartment unit tower wing building "
    "bldg kathavu kadhavu veettu veetu makan makaan ghar kothi dukan dukaan gali galli survey "
    "khasra ward",
    "फ्लैट फ्लेट मकान घर प्लॉट प्लाट दुकान कमरा ब्लॉक गली क्वार्टर टावर बिल्डिंग वार्ड",
    "கதவு வீட்டு வீடு பிளாட் ஃபிளாட் ஃப்ளாட் பிளாக் அறை கடை மனை",
)
_NUMBER_WORDS = _set("no number num nos nr nbr en enn", "नंबर नं नम्बर संख्या न", "எண் நம்பர் நெ")
_UNIT_WITH_NUMBER = re.compile(
    r"#\d|(?:flat|flt|house|plot|door|shop|room|block|villa|hno|dno|plotno|flatno)[#:/-]*\w?\d"
)
# Names of streets and buildings. They need a name before them: "MG Road".
_STREETS = _set(
    "road rd street str gali galli lane nagar nagr layout colony clny marg vihar enclave "
    "residency residence apartment apartments apts society soc soceity heights complex towers "
    "chawl mohalla moholla mohala puram extension extn estate villas avenue ave township gardens "
    "bhavan bhawan niwas nivas sadan kunj sector salai theru veedhi veethi residences homes "
    "villa building bldg tower mansion hostel plaza chambers cottage village gaon taluk "
    "taluka tehsil district dist palya",
    "रोड सड़क गली नगर कॉलोनी मार्ग अपार्टमेंट सोसाइटी सोसायटी विहार मोहल्ला सेक्टर लेआउट निवास भवन गांव "
    "एन्क्लेव",
    "தெரு தெருவில் சாலை சாலையில் நகர் நகரில் காலனி அபார்ட்மெண்ட் அபார்ட்மெண்ட்ஸ் ரோடு வீதி லேஅவுட் கிராமம்",
)
_BEFORE_NAMES = _set("village vill gaon gram post dist district taluk tehsil thana", "गांव ग्राम")
_FLOORS = _set("floor flr", "मंजिल माला फ्लोर", "மாடி தளம்")
# These need a number: "2nd floor", "4th cross", "Phase 2".
_NUMBERED = _set(
    "floor flr cross main phase stage block sector street gate lane ward line",
    "मंजिल माला फ्लोर ब्लॉक सेक्टर",
    "மாடி தளம் குறுக்கு பிளாக்",
)
# Things that people name as a landmark.
_PLACES = _set(
    "bank atm temple mandir masjid mosque church gurudwara gurdwara dargah school college "
    "university hospital clinic pharmacy medical medicals chemist store stores shop mall market "
    "bazaar bazar mandi park garden ground grounds stadium station metro railway bus stand stop "
    "depot airport pump hotel restaurant dhaba cafe bakery sweets sweet theatre theater cinema "
    "talkies hall office police post circle chowk signal junction bridge flyover gate tower tank "
    "lake river beach factory godown garage gym library club statue tree chauraha naka crossing "
    "showroom supermarket dairy salon parlour parlor kovil koil koyil palli maidan kirana dukaan "
    "dukan pul talab playground center centre plaza showrooms kendra ashram academy institute "
    "embassy court museum workshop nursery kiosk mess canteen quarters unavagam",
    "बैंक एटीएम मंदिर मस्जिद चर्च गुरुद्वारा दरगाह स्कूल कॉलेज अस्पताल हॉस्पिटल क्लिनिक मेडिकल दुकान मॉल "
    "मार्केट बाजार मंडी पार्क मैदान स्टेशन मेट्रो बस स्टैंड स्टॉप पंप होटल ढाबा बेकरी सिनेमा ऑफिस थाना चौक "
    "चौराहा पुल गेट टंकी तालाब पेड़ डाकघर",
)
_PLACES_AND_STREETS = _PLACES | _STREETS
_TAMIL_PLACES = _stems(  # because Tamil adds endings
    "கோவில கோயில பள்ளி பள்ளிவாசல் வங்கி கல்லூரி மருத்துவமனை ஆஸ்பத்திரி ஹாஸ்பிடல் மருந்த மெடிக்கல் கடை "
    "மார்க்கெட் சந்தை பூங்கா பார்க் மைதான ஸ்டேஷன் நிலைய பேருந்து பஸ் ஹோட்டல் உணவக பேக்கரி தியேட்டர் "
    "ஆபீஸ் அலுவலக பாலம் சிக்னல் சர்ச் மசூதி தேவாலய மால் ஏடிஎம் பேங்க் ஸ்கூல் குளம் ஏரி"
)

_RELATIONS_BEFORE = _phrases(NEAR_BEFORE, ACROSS_BEFORE)
_RELATIONS_AFTER = _phrases(NEAR_AFTER, ACROSS_AFTER)
_KEPT_RELATIONS = _phrases(ACROSS_BEFORE, ACROSS_AFTER)  # "opposite" is another place than "near"
_LANDMARK_WORDS = _phrases(
    "landmark, land mark, landmarks, nearest landmark, lankmark, landmrk, लैंडमार्क, लैंड मार्क, "
    "லேண்ட்மார்க், லேண்ட் மார்க், அடையாளம்"
)
_PIN_WORDS = _set(
    "pincode pin pincod picode zip zipcode postal", "पिनकोड पिन", "பின்கோடு பின் பின்கோட்"
)
_ADDRESS_WORDS = _set(
    "address adress addres adres addr pata patta", "पता एड्रेस", "முகவரி அட்ரஸ் விலாசம்"
)

# Grammar words that never stand inside the name of a place.
_GRAMMAR = _set(
    "is are was am im i my me mein mai mera meri mere mujhe mujhko hum hamara hamare we our "
    "you your aap aapka he she it its they hai h hain hoon hun hu tha thi pe par pr ko se tak to "
    "for from with this that there here please pls plz kindly kripya plss "
    "note liye likho likh lijiye following details updated bas sirf yahan wahan yaha ye yeh "
    "wo woh jo jahan where will would can could",
    "है हैं हूं था थी पर पे में को से तक मैं मुझे मेरा मेरी मेरे हम हमारा आप कृपया यहां वहां ये यह वो वह",
    "naan nan en enakku enaku ennoda iruku irukku nga unga neenga inga anga",
    "நான் என் எனக்கு என்னோட என்னுடைய எங்கள் இருக்கு இருக்கிறது உள்ளது தயவு தயவுசெய்து இங்கே அங்கே",
)
_LINKS = _set(
    "a an the of in on at and n aur ka ke ki la dhan hi bhi wala wali wale vali waali",
    "का के की और ही भी",
    "மற்றும்",
)
_POLITE = _set(
    "yes ok okay haan ha han haa ji hi hello hey sir madam bhai bhaiya thanks thik theek"
)
_FOR_NOW = _set(
    "im am m are be hoon hun hu", "हूं", "irukken iruken irukkom", "இருக்கேன் இருக்கிறேன் இருக்கோம்"
)
_WE = _set("i im we ill main mai hum", "मैं हम", "naan nan", "நான் நாங்கள்")
_LIVES = _set("live stay rehta rehti rehte rahta rahti staying living residing", "रहता रहती रहते")
_STAY_PUT = _set("me mein in se from out", "में से", "la", "ல")  # "I am in Pune" is no address
_HOME = _set(
    "ghar home area location place jagah side sides myself yourself", "घर जगह", "veedu வீடு வீட்டு"
)
_NOT_NAMES = _set(
    "know knew tell told telling none nothing idk dunno nil na nope sure understand think remember "
    "say hmm hm lol oh ohh ah umm um well samajh malum maloom yaad pata theriyathu theriyadhu "
    "theriyala theriyalai mean meaning available waiting coming future time delay schedule asap "
    "anything something everything nowhere anywhere same correct wrong already sent given earlier "
    "above below mentioned everyone everybody people someone whatever cash cod money rupees "
    "dunga dungi doonga dega karunga karungi band bandh roko rokna bataunga bataungi pass",
    "मालूम याद समझ",
    "தெரியாது தெரியல தெரியலை தெரியவில்லை கடைசி கடைசியாக",
)
_REFUSED_AFTER = _set(
    "nahi nahin nhi galat wrong incorrect", "नहीं नही गलत", "illa illai thappu", "இல்லை தவறு தப்பு"
)
_REFUSED_BEFORE = _set("not never dont didnt isnt")
_UP_TO_A_REFUSAL = _set("at in to the my our lived live stay stayed deliver send no number")
_RIGHT = _set(
    "sahi correct new naya naye right actual",
    "सही नया नए",
    "sariyana pudhu puthu sari seri",
    "சரியான புதிய புது சரி",
)
_OLD = _set("old purana purane previous", "पुराना पुराने", "pazhaya pazhaiya", "பழைய")
_NEW = _set(
    "new naya naye nayi correct sahi", "नया नए नई सही", "pudhu puthu pudhiya", "புதிய புது சரியான"
)
_TALK = _set(  # says only that an address follows
    "note full complete proper exact following details detail city state area code number no nos "
    "delivery ke liye likho likh lijiye update updated correction sahi correct right same only "
    "just bas sirf baki baaki rest wahi dist district state add as",
    "शहर पूरा सही बस सिर्फ",
    "sariyana ஊர் முழு சரியான",
)
_NEW_KINDS = _set("new naya nayi naye", "नया नई नए", "puthu pudhu pudhiya", "புதிய புது")

_STATES = _phrases(
    "india, bharat, maharashtra, karnataka, tamil nadu, tamilnadu, telangana, andhra pradesh, "
    "kerala, uttar pradesh, madhya pradesh, rajasthan, gujarat, punjab, haryana, bihar, "
    "jharkhand, west bengal, odisha, orissa, assam, uttarakhand, himachal pradesh, chhattisgarh, "
    "महाराष्ट्र, उत्तर प्रदेश, मध्य प्रदेश, राजस्थान, बिहार, हरियाणा, भारत, "
    "தமிழ்நாடு, கர்நாடகா, கேரளா, இந்தியா"
)
_CITY_NAMES = """
Mumbai: bombay, मुंबई, मुम्बई, மும்பை
Navi Mumbai: नवी मुंबई
Thane: thana, ठाणे
Delhi: dilli, दिल्ली, டெல்லி, தில்லி
New Delhi: नई दिल्ली, புது டெல்லி
Bengaluru: bangalore, banglore, bengalore, bangaluru, blr, बेंगलुरु, बैंगलोर, बंगलौर, பெங்களூர், பெங்களூரு
Chennai: madras, chenai, चेन्नई, சென்னை
Kolkata: calcutta, kolkatta, कोलकाता, கொல்கத்தா
Hyderabad: hydrabad, hyderbad, हैदराबाद, ஹைதராபாத்
Secunderabad: सिकंदराबाद
Pune: poona, पुणे, புனே
Pimpri Chinchwad: pimpri-chinchwad
Ahmedabad: ahemdabad, ahmadabad, अहमदाबाद, அகமதாபாத்
Surat: सूरत
Jaipur: जयपुर, ஜெய்ப்பூர்
Lucknow: lakhnau, लखनऊ, லக்னோ
Kanpur: कानपुर
Nagpur: नागपुर
Indore: इंदौर
Bhopal: भोपाल
Patna: पटना
Vadodara: baroda, वडोदरा
Ghaziabad: गाजियाबाद
Noida: नोएडा
Greater Noida: ग्रेटर नोएडा
Gurugram: gurgaon, gudgaon, गुरुग्राम, गुड़गांव
Faridabad: फरीदाबाद
Ludhiana: लुधियाना
Agra: आगरा
Nashik: nasik, नासिक
Meerut: मेरठ
Rajkot: राजकोट
Varanasi: banaras, benares, वाराणसी, बनारस
Srinagar: श्रीनगर
Aurangabad: औरंगाबाद
Dhanbad: धनबाद
Amritsar: अमृतसर
Prayagraj: allahabad, प्रयागराज, इलाहाबाद
Ranchi: रांची
Jabalpur: जबलपुर
Gwalior: ग्वालियर
Jodhpur: जोधपुर
Udaipur: उदयपुर
Kota: कोटा
Ajmer: अजमेर
Bikaner: बीकानेर
Raipur: रायपुर
Bhilai: भिलाई
Bilaspur: बिलासपुर
Ujjain: उज्जैन
Chandigarh: चंडीगढ़
Mohali: मोहाली
Panchkula: पंचकूला
Jalandhar: जालंधर
Patiala: पटियाला
Bathinda: bhatinda
Ambala: अंबाला
Panipat: पानीपत
Karnal: करनाल
Rohtak: रोहतक
Sonipat: सोनीपत
Hisar: हिसार
Dehradun: dehradoon, देहरादून
Haridwar: हरिद्वार
Rishikesh: ऋषिकेश
Roorkee: रुड़की
Haldwani: हल्द्वानी
Shimla: simla, शिमला
Jammu: जम्मू
Aligarh: अलीगढ़
Bareilly: बरेली
Moradabad: मुरादाबाद
Saharanpur: सहारनपुर
Gorakhpur: गोरखपुर
Jhansi: झांसी
Mathura: मथुरा
Ayodhya: अयोध्या
Muzaffarpur: मुजफ्फरपुर
Bhagalpur: भागलपुर
Darbhanga: दरभंगा
Jamshedpur: tatanagar, जमशेदपुर
Bokaro: बोकारो
Howrah: हावड़ा
Siliguri: सिलीगुड़ी
Durgapur:
Asansol:
Guwahati: गुवाहाटी
Shillong:
Agartala:
Imphal:
Bhubaneswar: bhubaneshwar, भुवनेश्वर
Cuttack: कटक
Rourkela:
Solapur: सोलापुर
Kolhapur: कोल्हापुर
Amravati: अमरावती
Akola: अकोला
Nanded: नांदेड़
Jalgaon: जलगांव
Panvel:
Dombivli: dombivali
Kalyan: कल्याण
Bhavnagar: भावनगर
Jamnagar: जामनगर
Gandhinagar: गांधीनगर
Vapi: वापी
Goa: गोवा
Warangal:
Nizamabad:
Karimnagar:
Vijayawada: விஜயவாடா
Visakhapatnam: vizag, vishakhapatnam, விசாகப்பட்டினம்
Guntur:
Tirupati: tirupathi, திருப்பதி
Nellore:
Kurnool:
Rajahmundry:
Kakinada:
Mysuru: mysore, मैसूर, மைசூர்
Mangaluru: mangalore, மங்களூர்
Hubballi: hubli
Belagavi: belgaum
Davanagere: davangere
Udupi:
Kochi: cochin, कोच्चि, கொச்சி
Ernakulam: எர்ணாகுளம்
Thiruvananthapuram: trivandrum, திருவனந்தபுரம்
Kozhikode: calicut, கோழிக்கோடு
Thrissur: trichur
Kollam:
Kannur:
Kottayam:
Palakkad: பாலக்காடு
Alappuzha: alleppey
Coimbatore: covai, kovai, कोयंबटूर, கோயம்புத்தூர், கோவை
Madurai: मदुरै, மதுரை
Tiruchirappalli: trichy, tiruchi, திருச்சி, திருச்சிராப்பள்ளி
Salem: சேலம்
Tirunelveli: nellai, திருநெல்வேலி, நெல்லை
Tiruppur: tirupur, திருப்பூர்
Erode: ஈரோடு
Vellore: வேலூர்
Thoothukudi: tuticorin, தூத்துக்குடி
Thanjavur: tanjore, தஞ்சாவூர்
Dindigul: திண்டுக்கல்
Nagercoil: நாகர்கோவில்
Kanchipuram: காஞ்சிபுரம்
Hosur: ஓசூர்
Karur: கரூர்
Cuddalore: கடலூர்
Kumbakonam: கும்பகோணம்
Karaikudi: காரைக்குடி
Namakkal: நாமக்கல்
Puducherry: pondicherry, pondy, புதுச்சேரி, பாண்டிச்சேரி
"""


def _read_cities() -> dict[tuple[str, ...], str]:
    cities = {}
    for line in _CITY_NAMES.strip().splitlines():
        name, _, others = line.partition(":")
        for spelling in (name, *others.split(",")):
            if spelling.strip():
                cities[tuple(fold(word) for word in spelling.split())] = name
    return cities


_CITIES = _read_cities()
_TAMIL_CITY = {words[0]: name for words, name in _CITIES.items() if words[0][0] >= "\u0b80"}
_LONGEST_ENDING = 5  # "சென்னையில்" is "in Chennai"

# ---------------------------------------------------------------- numbers

_MARKUP = re.compile(r"[<>{}\[\]\\`]")
_LINE_END = re.compile(r"\s*[\r\n]+\s*")
_GLUED_COLON = re.compile(r"(?<=[^\d\s]):(?=[^\s/])")  # "landmark:temple"
_PIN_MISSPELT = re.compile(
    r"\b(?:pin\s?cod|pinco?ad|pinode|pi[mn]\s?kode?|pinecode|picode|pnicode|pincdoe|pncode)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\s,;|()]+")
_EDGES = " .,;:!?।…'\"“”‘’*_~=+/&-–—"  # people do type all of these
_REAL_BREAK = re.compile(r"[,;|()!?।…]|\.(?=\s|$)")
_NUMBERS = re.compile(r"\d+(?:[ -]\d+)*")
_LINK = re.compile(r"@|://|^www")
_READABLE = re.compile("[a-z0-9\u00c0-\u024f\u0900-\u097f\u0b80-\u0bff]")
_MONTH_DAY = re.compile(r"\d{1,2}/\d{1,2}")
_HOUSE_NUMBER = re.compile(r"#?[a-z]{0,3}[-/]?\d{1,5}[a-z]?(?:[-/][a-z0-9]{1,5}){0,4}")
_ORDINAL = re.compile(r"\d{1,3}(?:st|nd|rd|th)")
_LABEL_BEFORE = re.compile(  # a number after one of these is no pincode
    r"(?:\b(?:otp|id|awb|order|ord|tracking|track|ref|reference|invoice|inv|txn|transaction|"
    r"account|acct|phone|mobile|mob|ph|contact|whatsapp|rs|inr|amount|pnr|ticket|complaint|"
    r"docket)|ओटीपी|ऑर्डर|आर्डर|फोन|मोबाइल|ஓடிபி|ஆர்டர்|போன்|மொபைல்|₹)"
    r"[\s:#.=-]*(?:(?:no|number|num|id|is|code|hai|नंबर|எண்)[\s:#.=-]*){0,3}$",
    re.IGNORECASE,
)
_LABEL_AFTER = re.compile(
    r"\s*(?:(?:is|hai|ye|mera|my|the|our)\s+){0,3}"
    r"(?:otp|order|awb|tracking|rs\b|rupees|rupaye|/-|ओटीपी|रुपये|ஓடிபி|ரூபாய்)",
    re.IGNORECASE,
)
_PIN_BEFORE = re.compile(
    r"(?:\b(?:pin|pincode|pincod|zip|zipcode|postal\s?code)|पिनकोड|पिन|பின்கோடு|பின்)[\s:#.=-]*"
    r"(?:(?:code|no|number|is|hai|h|mera|my|new|naya|sahi|correct|ye|कोड|है|नंबर|கோடு|எண்)"
    r"[\s:#.=-]*){0,4}$",
    re.IGNORECASE,
)
_PIN_AFTER = re.compile(
    r"\s*(?:(?:is|hai|ye|mera|my|the|our|new|sahi|correct|है|मेरा)\s+){0,4}"
    r"(?:pin\s?code|pin\b|पिन|பின்)",
    re.IGNORECASE,
)
_UNIT_BEFORE = re.compile(
    r"(?:\b(?:flat|flt|house|plot|door|shop|room|block|hno|dno|h\.?\s?no|d\.?\s?no|no|number|unit|"
    r"villa|tower)|मकान|फ्लैट|नंबर|எண்|#|[a-z]-)[\s:#.-]*(?:(?:no|number)[\s:#.-]*)?$",
    re.IGNORECASE,
)
_LOOK_BACK = 40
_MOBILE_DIGITS = 10
_REFERENCE_DIGITS = 9
_PIN_DIGITS = 6
_NEARLY_A_PIN = {5, 7}
_ASKED_FOR_PIN = {4, 5, 7, 8}
_MAX_LENGTH = 200
_MAX_BARE_WORDS = 8
_MAX_PLAIN_WORDS = 4
_MAX_NAME_WORDS = 12  # longer is no name of a place, and it keeps the search short


class _Number(Enum):
    PIN = auto()
    MAYBE_PIN = auto()  # five or seven digits
    OTHER = auto()  # a phone number or a reference: ends every part and is never shown


class _Owner(Enum):
    HOUSE = auto()
    LANDMARK = auto()
    CITY = auto()
    PIN = auto()
    DROPPED = auto()  # cue words, refused parts and grammar around a part


@dataclass
class _Word:
    text: str = field(repr=False)
    low: str = field(repr=False)
    start: int
    end: int
    breaks: str = ""  # the punctuation before it
    marks: list[Mark] = field(default_factory=list)
    number: _Number | None = None
    cued: bool = False  # a number that the customer calls a pincode
    owner: _Owner | None = None

    @cached_property
    def kinds(self) -> frozenset[Kind]:
        return frozenset(mark.kind for mark in self.marks)

    @property
    def free(self) -> bool:
        return self.owner is None and self.number is None

    @property
    def capital(self) -> bool:
        return self.text[:1].isupper()


@dataclass(frozen=True, slots=True)
class _Digits:
    kind: _Number
    start: int
    end: int
    value: str
    cued: bool


def _find_numbers(text: str, asked: Asked | None) -> Iterator[_Digits]:
    """Pincodes and what must not be cut into one. Other numbers are left to the words."""
    for run in _NUMBERS.finditer(text):
        groups = [(run.start() + m.start(), m[0]) for m in re.finditer(r"\d+", run[0])]
        whole = len(groups)
        while groups:
            asked_for = asked == "pincode" and len(groups) == whole
            size, found = _next_number(text, groups, asked_for)
            if found:
                yield found
            groups = groups[size:]


def _next_number(
    text: str, groups: list[tuple[int, str]], asked_for: bool
) -> tuple[int, _Digits | None]:
    """Reads the number at the first group. Returns how many groups it used up."""
    start, first = groups[0]
    before = text[max(start - _LOOK_BACK, 0) : start]
    of_house = bool(_UNIT_BEFORE.search(before))
    if len(first) >= _REFERENCE_DIGITS:
        return 1, _digits(_Number.OTHER, groups[:1])
    size = _mobile(groups)
    if first in ("91", "0") and (size := _mobile(groups[1:])):
        size += 1
    if size and not of_house:
        return size, _digits(_Number.OTHER, groups[:size])
    lengths = [len(digits) for _, digits in groups[:4]]
    size = 1
    if lengths[:2] == [3, 3] and lengths[2:3] != [3] and not of_house:
        size = 2
    elif len(groups) == _PIN_DIGITS and all(len(digits) == 1 for _, digits in groups):
        size = _PIN_DIGITS
    cued = bool(_PIN_BEFORE.search(before))
    whole = "".join(digits for _, digits in groups[: _PIN_DIGITS + 1])
    if cued and len(whole) == _PIN_DIGITS:
        size = len(groups)  # "pincode 56 00 01"
    end = groups[size - 1][0] + len(groups[size - 1][1])
    after = text[end : end + _LOOK_BACK]
    cued = cued or bool(_PIN_AFTER.match(after))
    value = "".join(digits for _, digits in groups[:size])
    glued = _is_glued(before, after, cued)
    following = groups[size:]
    beside = bool(following) and not _mobile(following) and 4 <= len(following[0][1]) < 9
    if glued or beside or _LABEL_BEFORE.search(before) or _LABEL_AFTER.match(after):
        return size, None
    if len(value) == _PIN_DIGITS and value[0] != "0":
        return size, _digits(_Number.PIN, groups[:size], cued)
    meant = cued or (asked_for and size == len(groups))
    wrong = _ASKED_FOR_PIN | {_PIN_DIGITS} if meant else _NEARLY_A_PIN
    if len(value) in wrong and not (of_house and not cued):
        return size, _digits(_Number.MAYBE_PIN, groups[:size], cued)
    return size, None


def _digits(kind: _Number, groups: list[tuple[int, str]], cued: bool = False) -> _Digits:
    start, (last, digits) = groups[0][0], groups[-1]
    return _Digits(kind, start, last + len(digits), "".join(d for _, d in groups), cued)


def _mobile(groups: list[tuple[int, str]]) -> int:
    """How many groups form a mobile number: "98765 43210" or "987 654 3210"."""
    total = 0
    for size, (_, digits) in enumerate(groups[:5], start=1):
        total += len(digits)
        if total >= _MOBILE_DIGITS:
            return size if total == _MOBILE_DIGITS and groups[0][1][0] in "6789" else 0
    return 0


def _is_glued(before: str, after: str, cued: bool) -> bool:
    """ "AWB560001" and "AB-560001" are references, "Pune-411001" is a pincode."""
    if after[:1].isalpha() or after[:1] in ("/", "@"):
        return True
    word = re.search(r"[^\s,;|()]*$", before)
    name = word[0].strip("-:.#=") if word else ""
    if not name or cued or fold(name) in _PIN_WORDS or city_name(name):
        return False
    return before[-1].isalnum() or (before[-1] in "-/" and len(name) < 4)


# ---------------------------------------------------------------- the search


class _Search:
    def __init__(self, text: str, reading: Reading, asked: Asked | None) -> None:
        self._text = text
        self._asked = asked
        self._words = _cut(text, reading, asked)
        self._units = [False] * len(self._words)  # "Flat" and "12" in "Flat 12"
        self._segment_of = _split(self._words)
        self._numbered: dict[range, bool] = {}  # asked for at every "ke paas"
        self._house_text: list[str] = []
        self._landmarks: list[str] = []
        self._all_cities: set[str] = set()

    def parts(self) -> AddressParts | None:
        """Finds everything once. `rest` is only right after this."""
        if not self._words:
            return None
        self._drop_old_address()
        self._mark_units()
        pincode = self._pincode()
        cities = self._cities()
        self._landmarks_by_cue()
        if self._asked == "landmark" and not self._landmarks:
            self._bare_landmark()
        nearly = [i for i, w in enumerate(self._words) if w.number is _Number.MAYBE_PIN]
        meant = [i for i in nearly if self._words[i].cued or self._asked in ("pincode", "all")]
        self._house(others=bool(pincode or meant) + bool(self._landmarks) + bool(cities))
        has_part = bool(self._house_text or self._landmarks)
        bad = pincode is None and bool(meant or (nearly and (has_part or cities)))
        if pincode:
            self._own(meant, _Owner.DROPPED)  # "pincode 56000 galat, 560001 sahi"
        if bad:
            self._own(nearly, _Owner.PIN)
        city = None
        if cities and (has_part or pincode or bad or self._asked or self._names_city()):
            city = cities[-1]  # the last one is the correction
        found = AddressParts(
            house=_tidy(self._house_text),
            landmark=_tidy(self._landmarks),
            city=city,
            pincode=pincode,
            bad_pincode=bad,
            pin_digits=_count_digits(self._words[nearly[-1]].text) if bad else None,
        )
        return found if found != AddressParts() else None

    def counts(self) -> tuple[int, int]:
        """How many different pincodes and cities the message holds, also refused ones."""
        pins = {word.text for word in self._words if word.number is _Number.PIN}
        return len(pins), len(self._all_cities)

    # Small questions about one word

    def _at(self, i: int) -> _Word | None:
        return self._words[i] if 0 <= i < len(self._words) else None

    def _joined(self, i: int) -> bool:
        """Whether no punctuation stands between this word and the one before it."""
        return 0 < i < len(self._words) and not self._words[i].breaks

    def _next(self, i: int) -> _Word | None:
        return self._words[i + 1] if self._joined(i + 1) else None

    def _own(self, span: Iterable[int], owner: _Owner) -> None:
        for i in span:
            self._words[i].owner = owner

    def _slice(self, first: int, last: int) -> str:
        return self._text[self._words[first].start : self._words[last].end]

    def _is_place(self, word: _Word) -> bool:
        return word.low in _PLACES_AND_STREETS or word.low.startswith(_TAMIL_PLACES)

    def _is_house_number(self, i: int) -> bool:
        word = self._words[i]
        if not word.free or not _HOUSE_NUMBER.fullmatch(word.low):
            return False
        if _MONTH_DAY.fullmatch(word.low):
            return self._is_house_with_slash(i)
        return not self._is_time(word)

    def _is_house_with_slash(self, i: int) -> bool:
        """ "12/4 MG Road" is a house, "12/4 ko aana" is the 12th of April."""
        before, after = self._at(i - 1), self._next(i)
        if before and self._joined(i) and before.low in _UNITS | _NUMBER_WORDS:
            return True
        if self._asked == "house":
            return after is None or after.low not in _OF_A_DATE
        if after is None:
            return False
        return after.free and not self._is_time(after) and self._is_name_like(after)

    def _is_letter(self, word: _Word) -> bool:
        """The "A" in "A Block", but not the word "I"."""
        return len(word.text) == 1 and word.text.isupper() and word.text != "I"

    def _is_time(self, word: _Word) -> bool:
        return bool(word.kinds & _TIME)

    def _is_name_like(self, word: _Word) -> bool:
        """A word that ordinary messages do not hold, or that names a place."""
        if word.low in _NOT_NAMES or not _READABLE.search(word.low):
            return False
        return self._is_place(word) or word.low in _NUMBERED or not word.kinds - _STRANGE

    def _is_part_of_name(self, i: int) -> bool:
        """ "Evening Bazaar" and "Sunday Market" are places, "Bank Sunday morning" is not."""
        word, after, before = self._words[i], self._next(i), self._at(i - 1)
        if after is None or not after.free or self._is_time(after):
            return False
        if (word.low, after.low) in _NAMES_WITH_DAYS:
            return True
        days = [mark.value for mark in word.marks if isinstance(mark.value, DayWords)]
        if any(day.weekday is None for day in days) or word.kinds & {Kind.OCLOCK, Kind.NUMBER}:
            return False
        if before and self._joined(i) and self._is_time(before):
            return False
        return self._is_place(after) or (
            word.capital and after.capital and self._is_name_like(after)
        )

    def _ends_part(self, i: int) -> bool:
        """Whether this word belongs to the message and no longer to the address."""
        word, after = self._words[i], self._next(i)
        if not word.free:
            return True
        if self._units[i] or self._is_house_number(i):
            return False
        if word.low in _NUMBER_WORDS and after and self._is_house_number(i + 1):
            return False  # "gate no 2"
        if word.low in _PIN_WORDS:
            return True
        if word.low in _GRAMMAR:
            return not self._is_letter(word)
        if self._is_time(word):
            return not self._is_part_of_name(i)
        if _ORDINAL.fullmatch(word.low):
            return False
        if _LINK.search(word.low) or any(self._is_known_phrase(mark) for mark in word.marks):
            return True
        if self._is_place(word) or word.low in _NUMBERED | _UNITS | _NEW_KINDS | _HOME:
            return False
        beside_place = after is not None and after.free and self._is_place(after)
        if word.kinds & _ENDING or any(mark.value in _WISHES for mark in word.marks):
            return not beside_place
        if word.kinds & {Kind.KIN, Kind.VOCATIVE}:
            return after is None or bool(after.kinds & {Kind.TO, Kind.GIVE, Kind.TAKE, Kind.CALL})
        if word.kinds & {Kind.AND, Kind.YES, Kind.AGREE, Kind.THANKS}:
            return after is None or not after.free or not self._is_name_like(after)
        return False

    def _is_known_phrase(self, mark: Mark) -> bool:
        """ "Stop delivery" is a wish, although a stop is a place as well."""
        known = _ENDING | {Kind.UNKNOWN}
        return mark.value is Hint.THING or (mark.end - mark.start > 1 and mark.kind in known)

    def _is_refused(self, first: int, last: int) -> bool:
        """ "560001 nahi, 560002" and "not 560001".

        "Galat" and "wrong" reject only what stands before them in the same clause. In "address
        galat hai. Flat 302" they speak of the old address, and Flat 302 is the new one.
        """
        k = last + 1
        while self._joined(k) and k < last + 3 and self._words[k].low in _GRAMMAR:
            k += 1  # "Flat 12 pe nahi"
        after = self._at(k)
        if self._joined(k) and after and after.low in _REFUSED_AFTER | _DO_NOT:
            complains = self._next(k)  # "Shanti Nagar wrong address diya tha"
            return complains is None or complains.low not in _ADDRESS_WORDS | _PIN_WORDS
        i = first - 1
        while self._joined(i + 1) and self._words[i].low in _UP_TO_A_REFUSAL:
            i -= 1
        return self._joined(i + 1) and self._words[i].low in _REFUSED_BEFORE

    def _refuse(self, first: int, last: int) -> None:
        self._own(range(first, last + 1), _Owner.DROPPED)
        k = last + 1
        while self._joined(k) and self._words[k].low in _GRAMMAR:
            k += 1
        if (after := self._at(k)) and after.low in _REFUSED_AFTER:
            self._own(range(last + 1, k + 1), _Owner.DROPPED)
        if (before := self._at(first - 1)) and before.low in _REFUSED_BEFORE:
            before.owner = _Owner.DROPPED

    # Pincode and city

    def _drop_old_address(self) -> None:
        """ "Old address ..., new address ...": only the new one counts."""
        for i, word in enumerate(self._words):
            if word.low in _OLD and self._introduces(i):
                self._own(range(i, self._end_of_old(i)), _Owner.DROPPED)

    def _introduces(self, i: int) -> bool:
        """Whether the old address follows. After "ye purana address hai." comes the new one."""
        noun = self._next(i)
        if noun is None or noun.low not in _ADDRESS_WORDS | _PIN_WORDS | _HOME:
            return False
        before = {self._words[k].low for k in self._segment(i) if k < i}
        k = i + 2
        while self._joined(k) and self._words[k].low in _GRAMMAR:
            k += 1
        content = self._at(k)
        if content is None or before & _THIS or content.low in _REFUSED_AFTER:
            return False
        # "Old address", a new line, the address, and later "new address"
        return self._joined(k) or (k == i + 2 and self._new_from(k) < len(self._words))

    def _new_from(self, i: int) -> int:
        """Where the new address starts, or the end of the message."""
        words = range(i, len(self._words))
        return next((k for k in words if self._words[k].low in _NEW), len(self._words))

    def _end_of_old(self, i: int) -> int:
        """The old address ends at the new one, or with its sentence."""
        end = self._new_from(i + 1)
        if end < len(self._words):
            return end
        rest = range(i + 3, end)
        return next((k for k in rest if set(self._words[k].breaks) & _SENTENCE_ENDS), end)

    def _pincode(self) -> str | None:
        chosen = None
        for i, word in enumerate(self._words):
            if word.number is not _Number.PIN or word.owner:
                continue
            if self._is_refused(i, i):
                self._refuse(i, i)
            else:
                word.owner = _Owner.PIN
                chosen = word.text  # the last one is the correction
        return chosen

    def _names_city(self) -> bool:
        return any(word.low in ("city", "शहर", "ஊர்") for word in self._words)

    def _cities(self) -> list[str]:
        found: list[str] = []
        i = 0
        while i < len(self._words):
            size, name = self._city_at(i)
            span = range(i, i + size)
            if name and self._stands_as_city(span):
                self._all_cities.add(name)
                if self._is_refused(span[0], span[-1]):
                    self._refuse(span[0], span[-1])
                else:
                    self._own(span, _Owner.CITY)
                    found.append(name)
            i += max(size, 1)
        return found

    def _city_at(self, i: int) -> tuple[int, str | None]:
        words = self._run(i, 2)
        for size in range(len(words), 0, -1):
            if name := _CITIES.get(tuple(words[:size])):
                return size, name
        low = self._words[i].low
        if self._words[i].free and "\u0b80" <= low[:1] <= "\u0bff":
            for city, name in _TAMIL_CITY.items():
                stem = city[:-1] if city.endswith("்") else city
                if low.startswith(stem) and len(low) - len(stem) <= _LONGEST_ENDING:
                    return 1, name
        return 1, None

    def _run(self, i: int, size: int) -> list[str]:
        """The next free words up to a comma, for looking up phrases."""
        words: list[str] = []
        for k in range(i, min(i + size, len(self._words))):
            if not self._words[k].free or (k > i and self._words[k].breaks):
                break
            words.append(self._words[k].low)
        return words

    def _stands_as_city(self, span: range) -> bool:
        """ "Delhi Gate" and "Pune Station" are places, "I am in Pune" is no address."""
        first, last = span[0], span[-1]
        segment = self._segment(first)
        here = {self._words[i].low for i in segment}
        if self._asked is None and here & _FOR_NOW and not here & _LIVES:
            return False
        after = self._next(last)
        if after is None or not after.free or after.low in _GRAMMAR:
            return not (
                after
                and after.low in _STAY_PUT
                and self._asked is None
                and first == segment[0]
                and not self._words[segment[0]].breaks
            )
        if self._phrase_at(last + 1, _RELATIONS_AFTER):
            return False
        if self._phrase_at(last + 1, _STATES) or self._phrase_at(last + 1, _RELATIONS_BEFORE):
            return True
        noun = self._next(last + 1)
        if after.low in _NEW_KINDS and noun and noun.low in _PIN_WORDS | _ADDRESS_WORDS:
            return True  # "Pune new pincode 411045"
        return self._units[last + 1] or (self._ends_part(last + 1) and not self._is_place(after))

    def _segment(self, i: int) -> range:
        """The words around this one up to the next punctuation."""
        return self._segment_of[i]

    # Landmarks

    def _phrase_at(self, i: int, phrases: frozenset[tuple[str, ...]]) -> int:
        """How many words of the longest such phrase stand here, or 0."""
        words = self._run(i, 4) if i < len(self._words) else []
        return next(
            (size for size in range(len(words), 0, -1) if tuple(words[:size]) in phrases), 0
        )

    def _landmarks_by_cue(self) -> None:
        i = 0
        while i < len(self._words):
            size = self._phrase_at(i, _RELATIONS_BEFORE) or self._phrase_at(i, _LANDMARK_WORDS)
            if size:
                i = max(self._landmark_after(i, i + size), i + size)
                continue
            size = self._phrase_at(i, _RELATIONS_AFTER)
            if size and not self._landmark_before(i, i + size):
                self._landmark_after(i, i + size, only_places=True)  # "ghar ke paas SBI Bank hai"
            i += size or 1

    def _landmark_after(self, cue: int, first: int, *, only_places: bool = False) -> int:
        """Takes the name that follows "near". Returns the word where the search goes on."""
        relation = cue if self._keeps(cue, first) else None
        size_of_cue = first - cue
        is_landmark_word = bool(self._phrase_at(cue, _LANDMARK_WORDS))
        mine = False
        while (word := self._at(first)) and word.free:
            if word.breaks and not (is_landmark_word and first == cue + 1):
                break
            size = self._phrase_at(first, _RELATIONS_BEFORE)
            if size:
                relation = first if self._keeps(first, first + size) else None
                first += size
            elif is_landmark_word and word.low in _SET_TO:
                first += 1  # "landmark add karo City Mall"
            elif word.low in _GRAMMAR | _LINKS and not self._is_letter(word):
                mine = mine or word.low in _MINE
                first += 1
            else:
                break
        last = first - 1
        while (
            (word := self._at(last + 1))
            and last - first < _MAX_NAME_WORDS
            and (not word.breaks or (is_landmark_word and last + 1 == cue + 1))
        ):
            if self._ends_part(last + 1) or self._starts_house(last + 1):
                break
            if self._phrase_at(last + 1, _RELATIONS_AFTER | _LANDMARK_WORDS):
                break
            if self._is_city_end(last + 1) or self._is_near_home(last + 1):
                break
            last += 1
        size = self._phrase_at(last + 1, _RELATIONS_AFTER)  # "near SBI Bank ke paas"
        kept = size if self._keeps(last + 1, last + 1 + size) else 0
        last = last if kept else self._trim_end(first, last)
        if last < first or not self._is_landmark(first, last, only_places or mine):
            ends = is_landmark_word or self._next(cue + size_of_cue - 1) is None
            if ends and not only_places:  # "SBI Bank is the landmark", "City Mall opposite"
                self._landmark_before(cue, cue + (1 if is_landmark_word else size_of_cue))
            return first
        if self._is_refused(first, last):
            self._refuse(first, last)
            return last + 1
        # Between the cue and the name only "the" or "is" can stand, and they do no harm.
        self._landmarks.append(self._slice(first if relation is None else relation, last + kept))
        self._own(range(cue, last + 1 + size), _Owner.LANDMARK)
        return last + 1 + size

    def _is_near_home(self, i: int) -> bool:
        """ "Temple opposite my house": only the temple helps the driver."""
        size = self._phrase_at(i, _RELATIONS_BEFORE)
        after = self._next(i + size - 1) if size else None
        return after is not None and after.low in _MINE | _HOME

    def _keeps(self, first: int, end: int) -> bool:
        return tuple(self._words[i].low for i in range(first, end)) in _KEPT_RELATIONS

    def _is_city_end(self, i: int) -> bool:
        size, name = self._city_at(i)
        return name is not None and self._stands_as_city(range(i, i + size))

    def _starts_house(self, i: int) -> bool:
        return self._units[i] and self._words[i].low in _UNITS

    def _landmark_before(self, cue: int, end: int) -> bool:
        """Takes the name that stands before "ke paas" or before "is the landmark"."""
        last = cue - 1
        is_landmark_word = bool(self._phrase_at(cue, _LANDMARK_WORDS))
        while is_landmark_word and last >= 0 and self._words[last].low in _GRAMMAR | _LINKS:
            last -= 1
        first = last + 1
        numbered = self._holds_a_number(self._segment(cue))
        while (
            first > 0
            and last - first < _MAX_NAME_WORDS
            and (first == last + 1 or not self._words[first].breaks)
        ):
            before = first - 1
            if before == cue - 1 and self._words[cue].breaks:
                break
            if self._ends_part(before) or self._units[before] or self._is_city_end(before):
                break
            if numbered and (
                self._is_house_number(before)
                or (first <= last and self._words[before].low in _STREETS | _NUMBERED)
            ):
                break  # "Flat 12 Rose Apartments SBI Bank ke paas"
            first = before
        while first <= last and self._words[first].low in _LINKS | _POLITE | _HOME:
            first += 1
        if first > last:
            return False
        after = self._next(end - 1)
        handed = after is not None and bool(after.kinds & {Kind.LEAVE, Kind.GIVE, Kind.AGREE})
        weak = handed or (self._asked is None and not self._keeps(cue, end) and not numbered)
        if not self._is_landmark(first, last, weak):
            return False
        if self._is_refused(first, end - 1):
            self._refuse(first, end - 1)
            return True
        self._landmarks.append(self._slice(first, end - 1 if self._keeps(cue, end) else last))
        self._own(range(first, end), _Owner.LANDMARK)
        return True

    def _holds_a_number(self, segment: range) -> bool:
        if segment not in self._numbered:
            self._numbered[segment] = any(
                self._units[i] or self._is_house_number(i) for i in segment
            )
        return self._numbered[segment]

    def _trim_end(self, first: int, last: int) -> int:
        while last >= first and self._words[last].low in _LINKS | _NEW_KINDS | _POLITE | _GRAMMAR:
            last -= 1
        return last

    def _is_landmark(self, first: int, last: int, only_places: bool) -> bool:
        words = self._words[first : last + 1]
        if any(word.low in _NOT_NAMES for word in words):
            return False
        here = {self._words[i].low for i in self._segment(first)}
        if self._asked is None and here & _FOR_NOW and not here & _LIVES:
            return any(self._units) or any(w.number is _Number.PIN for w in self._words)
        if self._asked is None and self._ends_with_question(self._segment(first)):
            return any(self._units) or any(w.number is _Number.PIN for w in self._words)
        if (self._asked != "landmark" or here & _PUTS) and all(w.kinds <= _GENERAL for w in words):
            return False  # "near the gate" is anywhere
        if only_places:
            return any(self._is_place(word) for word in words)
        return any(
            self._is_name_like(word) and word.low not in _HOME | _LINKS | _POLITE for word in words
        )

    # Answers without a cue

    def _bare(self, segment: range) -> range | None:
        """The name in an answer such as "ji, SBI Bank hai", if it is one at all."""
        first, last = segment[0], segment[-1]
        while first <= last and (
            self._words[first].low in _POLITE | _GRAMMAR | _LINKS
            and not self._is_house_number(first)
        ):
            first += 1
        end = first
        while end <= last and not self._ends_part(end):
            end += 1
        core = range(first, self._trim_end(first, end - 1) + 1)
        words = [self._words[i] for i in segment]
        lows = {word.low for word in words}
        if (
            not core
            or len(core) > _MAX_BARE_WORDS
            or words[0].low in _WE
            or lows & (_NOT_NAMES | _PUTS)
            or (lows & _FOR_NOW and not lows & _LIVES)
            or any(word.kinds & _NO_ANSWER for word in words)
            or any(mark.value is Hint.HAVE for word in words for mark in word.marks)
            or [self._words[i].low for i in core] == ["stop"]
            or self._ends_with_question(segment)
        ):
            return None
        places = any(self._is_place(self._words[i]) for i in core)
        if not places and self._off_topic:
            return None  # "suggest a good laptop", but "Raj Cinema" is a place
        return core

    @cached_property
    def _off_topic(self) -> bool:
        """Read once for the whole message, because every clause asks for it."""
        return understand(self._text).off_topic

    def _ends_with_question(self, segment: range) -> bool:
        after = self._at(segment[-1] + 1)
        return "?" in (after.breaks if after else self._text[self._words[-1].end :])

    def _segments(self) -> Iterator[range]:
        """Runs of words that nobody owns yet, without punctuation inside."""
        first = None
        for i, word in enumerate(self._words):
            if first is not None and (word.breaks or not word.free):
                yield range(first, i)
                first = None
            if first is None and word.free:
                first = i
        if first is not None:
            yield range(first, len(self._words))

    def _bare_landmark(self) -> None:
        for segment in list(self._segments()):
            if any(self._units[i] for i in segment):
                continue
            core = self._bare(segment)
            words = [self._words[i] for i in core or ()]
            if all(w.low in _FLOORS or re.search(r"\d", w.low) for w in words):
                continue  # "2nd floor" belongs to the house
            if core and self._is_landmark(core[0], core[-1], only_places=False):
                self._landmarks.append(self._slice(core[0], core[-1]))
                self._own(core, _Owner.LANDMARK)
                return

    # House and street

    def _mark_units(self) -> None:
        """Finds "Flat 12", "H.No. 12/4" and "Block C", which are a house without doubt."""
        for i, word in enumerate(self._words):
            if not word.free or self._is_time(word):
                continue
            if _UNIT_WITH_NUMBER.match(word.low):
                self._units[i] = True
                continue
            after = self._next(i)
            if self._is_letter(word) and after and after.free and after.low in _UNITS:
                self._units[i] = self._units[i + 1] = True  # "B wing"
                continue
            label = 2 if word.low in ("h", "d", "s") and self._run(i, 2)[1:] == ["no"] else 1
            if word.low not in _UNITS and label == 1:
                continue
            k = i + label
            while self._joined(k) and self._words[k].low in _NUMBER_WORDS:
                k += 1
            if word.low in _HOME and k == i + label:
                continue  # "ghar 5 log hain"
            if self._joined(k) and self._is_designator(k):
                for j in range(i, k + 1):
                    self._units[j] = True

    def _is_designator(self, i: int) -> bool:
        word, after = self._words[i], self._next(i)
        if not word.free:
            return False
        if len(word.text) == 1 and word.text.isalpha() and word.text.isascii():
            return word.text.isupper() or word.low not in ("a", "i", "u", "h", "k", "n", "y", "r")
        discount = self._text[word.end : word.end + 1] == "%" or (after and after.low == "off")
        return not discount and bool(re.search(r"\d", word.low)) and self._is_house_number(i)

    def _evidence(self, segment: range) -> tuple[int, int, int]:
        """Points for an address in this segment, and its first and last sure word."""
        points, sure = 0, []
        for i in segment:
            word = self._words[i]
            before = i - 1 if i > segment[0] else None
            after = i + 1 if i < segment[-1] else None
            if self._units[i]:
                points += 2 if not (before is not None and self._units[before]) else 0
                sure.append(i)
            elif (
                word.low in _NUMBERED and (number := self._number_beside(before, after)) is not None
            ):
                points += 1
                sure += [i, number]
            elif word.low in _BEFORE_NAMES and after is not None and self._is_named(after):
                points += 1
                sure += [i, after]
            elif word.low in _STREETS and before is not None and self._is_named(before):
                points += 1
                sure += [before, i]
            elif self._is_house_number(i) and not word.low.isdigit():
                points += 0 if _ORDINAL.fullmatch(word.low) else 1
                sure.append(i)
            elif word.low.isdigit() and self._is_house_number(i):
                if before is not None and self._is_letter(self._words[before]):
                    points += 1  # "A 404"
                    sure += [before, i]
                points += self._leads_to_street(i, segment)
        return points, min(sure, default=-1), max(sure, default=-1)

    def _number_beside(self, before: int | None, after: int | None) -> int | None:
        for i in (before, after):
            if i is not None and (
                self._is_house_number(i)
                or _ORDINAL.fullmatch(self._words[i].low)
                or self._words[i].low in _COUNTED
            ):
                return i
        return None

    def _is_named(self, i: int) -> bool:
        return not self._ends_part(i) and self._words[i].low not in _LINKS | _POLITE | _HOME

    def _leads_to_street(self, i: int, segment: range) -> int:
        """ "12 MG Road": the number belongs to the street that follows."""
        for k in range(i + 1, min(i + 5, segment[-1] + 1)):
            if self._ends_part(k):
                return 0
            if self._words[k].low in _STREETS:
                return 1
        return 0

    def _house(self, *, others: int) -> None:
        """`others` counts the parts that were found already. They make a street more likely."""
        segments = list(self._segments())
        spans: dict[int, range] = {}
        total = 0
        refused = False
        for index, segment in enumerate(segments):
            points, first, last = self._evidence(segment)
            if refused and not points and (number := self._number_instead(segment)) is not None:
                self._own((i for i in segment if i != number), _Owner.DROPPED)
                spans[index] = range(number, number + 1)
                total += 2  # the refused "Flat 302" says what the number is
            if not points:
                continue
            if self._is_of_someone_else(segment, first, last):
                continue
            while first > segment[0] and self._reaches_left(first - 1):
                first -= 1
            while self._words[first].low in _LINKS and not self._is_letter(self._words[first]):
                first += 1
            while last < segment[-1] and not self._ends_part(last + 1):
                last += 1
            last = self._trim_end(first, last)
            if self._is_refused(first, last):
                refused = refused or any(self._units[first : last + 1])
                self._refuse(first, last)
                continue
            spans[index] = range(first, last + 1)
            total += points
        says_address = any(word.low in _ADDRESS_WORDS for word in self._words)
        needed = 1 if self._asked in ("house", "landmark", "all") else 2
        if not spans and self._asked == "house":
            self._bare_house(segments)
        elif spans and total + others + says_address >= needed:
            self._add_plain_segments(segments, spans)
            for index in sorted(spans):
                span = spans[index]
                self._house_text.append(self._slice(span[0], span[-1]))
                self._own(span, _Owner.HOUSE)
        elif self._landmarks and others > 1:
            self._add_area(segments)

    def _number_instead(self, segment: range) -> int | None:
        """The 304 in "Flat 302 galat hai, 304 sahi hai", if the clause says nothing else."""
        numbers = [i for i in segment if self._is_house_number(i)]
        others = {self._words[i].low for i in segment if i not in numbers}
        said = others <= _RIGHT | _NUMBER_WORDS | _IS
        return numbers[0] if len(numbers) == 1 and said else None

    def _is_of_someone_else(self, segment: range, first: int, last: int) -> bool:
        """ "Give it to my neighbour in flat 14" and "flat 14 me padosi ko de do"."""
        near = [*range(segment[0], first)]
        if last < segment[-1] and self._words[last + 1].low in _STAY_PUT | _OWNED_BY:
            near += range(last + 1, min(last + 4, segment[-1] + 1))
        people = {Kind.OTHER_PERSON, Kind.GUARD}
        return any(self._words[i].kinds & people for i in near)

    def _reaches_left(self, i: int) -> bool:
        word = self._words[i]
        if self._is_new_in_name(i):
            return True
        if self._ends_part(i) or word.low in _RIGHT | _POLITE | _LINKS - _POSSESSIVE:
            return False
        return word.low not in _HOME and (word.low in _LINKS or not word.kinds & {Kind.AND})

    def _is_new_in_name(self, i: int) -> bool:
        """ "New Shanti Nagar" is a name. "My new Shanti Nagar flat" and "new Flat 12" are not."""
        name, before = self._next(i), self._at(i - 1)
        if self._words[i].low != "new" or name is None or name.low in _LINKS | _PIN_WORDS:
            return False
        if before is not None and self._joined(i) and before.low in _MY:
            return False
        return not (self._units[i + 1] or self._is_house_number(i + 1)) and self._is_named(i + 1)

    def _bare_house(self, segments: Sequence[range]) -> None:
        for segment in segments:
            core = self._bare(segment)
            if core and self._is_refused(core[0], core[-1]):
                self._refuse(core[0], core[-1])
            elif core and any(
                self._is_house_number(i) or self._is_name_like(self._words[i]) for i in core
            ):
                self._house_text.append(self._slice(core[0], core[-1]))
                self._own(core, _Owner.HOUSE)
                return

    def _add_plain_segments(self, segments: Sequence[range], spans: dict[int, range]) -> None:
        """ "Flat 12, Rose Apartments, Andheri East": the last piece holds no proof of its own."""
        for index in sorted(spans):
            before = index - 1
            if before < 0 or before in spans:
                continue
            if lead := self._leads_in(segments[before]):
                spans[before] = lead
        first = min(spans)
        for index in range(first + 1, len(segments)):
            if index not in spans and self._is_plain(segments[index]):
                spans[index] = segments[index]
            elif index not in spans:
                break

    def _leads_in(self, segment: range) -> range:
        """ "12, MG Road", "c/o Sharma, Flat 12" and "address galat hai 12, MG Road"."""
        first, last = segment[0], segment[-1]
        if self._words[first].low in _CARE_OF:
            return segment if len(segment) <= _MAX_PLAIN_WORDS else range(0)
        if not self._is_house_number(last):
            return range(0)
        number = last
        while number > first and self._words[number - 1].low in _NUMBER_WORDS:
            number -= 1
        starts = number == first or self._words[number - 1].low in (
            _IS | _REFUSED_AFTER | _RIGHT | _ADDRESS_WORDS
        )
        return range(number, last + 1) if starts else range(0)

    def _is_plain(self, segment: range) -> bool:
        return (
            len(segment) <= _MAX_PLAIN_WORDS
            and any(self._words[i].low not in _LINKS for i in segment)
            and all(
                self._is_house_number(i)
                or self._words[i].low in _LINKS | _NEW_KINDS
                or (not self._ends_part(i) and self._is_name_like(self._words[i]))
                for i in segment
            )
            and not self._phrase_at(segment[0], _STATES)
        )

    def _add_area(self, segments: Sequence[range]) -> None:
        """ "Near SBI Bank, Andheri East, Mumbai": the area helps to find the landmark."""
        for segment in segments:
            if self._is_plain(segment) and self._words[segment[0] - 1].owner is _Owner.LANDMARK:
                self._landmarks.append(self._slice(segment[0], segment[-1]))
                self._own(segment, _Owner.LANDMARK)

    # What is left

    def rest(self) -> str:
        kept: list[int] = []
        for i, word in enumerate(self._words):
            before = self._at(i - 1)
            follows_part = before is not None and before.owner is not None and not word.breaks
            if word.owner or (follows_part and word.low in _AFTER_A_PART | _TALK):
                word.owner = word.owner or _Owner.DROPPED
                continue
            if self._phrase_at(i, _STATES) and self._near_city(i):
                self._own(range(i, i + self._phrase_at(i, _STATES)), _Owner.DROPPED)
                continue
            kept.append(i)
        clauses: list[list[int]] = []
        for i in kept:
            if not clauses or any(self._words[k].breaks for k in range(clauses[-1][-1] + 1, i + 1)):
                clauses.append([])
            clauses[-1].append(i)
        pieces = [clause for clause in clauses if not self._is_only_talk(clause)]
        return " ".join(self._print(clause) for clause in pieces).strip(" ,;|()")

    def _near_city(self, i: int) -> bool:
        around = [self._at(k) for k in (i - 2, i - 1, i + 1, i + 2)]
        return any(word and word.owner in (_Owner.CITY, _Owner.PIN) for word in around)

    def _is_only_talk(self, clause: Sequence[int]) -> bool:
        """ "Pincode galat tha" and "mera address hai" say nothing beside the address itself."""
        lows = {self._words[i].low for i in clause}
        if lows == {"no"}:
            return False  # an answer here, not the short form of "number"
        house = _HOME | _LIVES | _MINE if lows & _HOME else _LIVES
        words = [word for i in clause if (word := self._words[i]).low not in house]
        about = any(word.kinds & {Kind.ADDRESS, Kind.WRONG} or word.low in _TALK for word in words)
        kinds = {kind for word in words for kind in word.kinds}
        if kinds & {Kind.NOT, Kind.NAHI} and Kind.NUMBER in kinds and self._house_text:
            return kinds <= {Kind.NUMBER, Kind.NOT, Kind.NAHI, Kind.FILLER}  # "not 12"
        quiet = {Kind.FILLER, Kind.THE, Kind.TO, Kind.PAR, Kind.NEAR, Kind.VOCATIVE}
        quiet |= {Kind.OR, Kind.AND, Kind.BUT}
        if about:
            quiet |= {Kind.ADDRESS, Kind.WRONG, Kind.CHANGE, Kind.PAST, Kind.AGREE}
            words = [word for word in words if word.low not in _OLD]
            if any(word.low in _RIGHT for word in words):
                quiet |= {Kind.NOT, Kind.NAHI}  # "my address is not correct"
        return all(
            word.low in _TALK | _NUMBER_WORDS | _PIN_WORDS | _RELATION_WORDS | _UNITS
            or (word.kinds <= quiet and not self._wants_it(word))
            or (word.marks and all(mark.value is Want.ADDRESS for mark in word.marks))
            or (about and Hint.PARCEL in {mark.value for mark in word.marks})
            for word in words
        )

    def _wants_it(self, word: _Word) -> bool:
        return any(mark.value is Hint.HAVE for mark in word.marks)

    def _print(self, clause: Sequence[int]) -> str:
        line = " ".join(self._words[i].text for i in clause)
        after = self._at(clause[-1] + 1)
        ending = after.breaks if after else self._text[self._words[-1].end :]
        return line + next((sign for sign in ending if sign in "?!.,;।"), "")


_MINE = _set("my our mera meri mere hamara hamare", "मेरा मेरी मेरे", "en enga", "என் எங்கள்")
_COUNTED = _set(
    "first second third fourth fifth ground top pehla pehli doosri dusri teesri",
    "पहली दूसरी तीसरी चौथी",
    "முதல் இரண்டாவது மூன்றாவது",
)
_RELATION_WORDS = {
    word for phrase in _RELATIONS_BEFORE | _RELATIONS_AFTER for word in phrase if len(word) > 2
}
_AFTER_A_PART = _LINKS | _set(  # "Flat 12, MG Road pe": they mean nothing without the address
    "hai h hain he is are was tha thi pe par pr ko ku kku se tak to me mein with irukku iruku",
    "है हैं था थी पर पे को से तक में",
    "க்கு இருக்கு உள்ளது",
)
_POSSESSIVE = _set("ka ki ke of", "का की के")  # "Rose Apartments ka 3rd floor"
_MY = _set(
    "my our the mera meri mere hamara hamari apna apni", "मेरा मेरी मेरे हमारा", "en enga", "என் எங்க"
)
_IS = _set("is hai h he", "है")
_THIS = _set("this that it these ye yeh yah wo woh", "ये यह वो वह", "idhu ithu adhu", "இது அது")
_SENTENCE_ENDS = set(".!?।")
_SHORT_FORMS = _set(
    "dr mr mrs ms st sh smt shri prof col gen capt rd ext extn soc sec dist nr bldg"
)
_DO_NOT = _set("mat", "मत")
_OWNED_BY = _set("wale wala wali ke ka ki", "वाले के का")
_SET_TO = _set("as add karo kar kr krdo kardo update change likho likh lo do put set rakho")
_NO_ANSWER = {  # beside one of these, a name is no answer to our question
    *(Kind.QUESTION, Kind.IF, Kind.NOT, Kind.NAHI, Kind.PAST, Kind.ABUSE, Kind.WANT, Kind.CALL),
    *(Kind.GIVE, Kind.LEAVE, Kind.TAKE, Kind.GUARD, Kind.OTHER_PERSON, Kind.ODD, Kind.PAY),
}
_PUTS = _set("rakh rkh keep leave chhod chod chhor chor put drop", "रख छोड़")
_OF_A_DATE = _set("ko tak se ke tarikh", "को तक से", "தேதி ம்")
_CARE_OF = _set("c/o co s/o d/o w/o")
_GENERAL = {Kind.SPOT, Kind.PLACE_PART, Kind.VAGUE, Kind.MOVE, Kind.FILLER}
_NAMES_WITH_DAYS = {("kal", "bhairav"), ("kaal", "bhairav")}
_TIME = {Kind.DAY, Kind.SLOT, Kind.OCLOCK, Kind.AM, Kind.PM}
_STRANGE = {Kind.UNKNOWN, Kind.NUMBER, Kind.PLACE_PART, Kind.SPOT, Kind.TOPIC, Kind.ORDINAL}
_WISHES = {Hint.SEND, Hint.HAVE, Hint.PARCEL, Hint.ARRIVES}
_ENDING = {
    *(Kind.CALL, Kind.BEFORE, Kind.WANT, Kind.ADDRESS, Kind.CHANGE, Kind.WRONG, Kind.PAST),
    *(Kind.QUESTION, Kind.ABUSE, Kind.NOT, Kind.NAHI, Kind.NO, Kind.IF, Kind.BUT, Kind.GIVE),
    *(Kind.TAKE, Kind.FIX, Kind.VAGUE, Kind.PAY, Kind.ONLINE, Kind.GUARD, Kind.OTHER_PERSON),
    *(Kind.LEAVE, Kind.ODD, Kind.TO, Kind.AGENT, Kind.SWAP_BEFORE, Kind.SWAP_AFTER, Kind.EMOJI),
    *(Kind.OR, Kind.KIN_TO),
}


def _cut(text: str, reading: Reading, asked: Asked | None) -> list[_Word]:
    words: list[_Word] = []
    done = 0
    for number in _find_numbers(text, asked):
        words += _plain_words(text, done, number.start)
        word = _Word(number.value, number.value, number.start, number.end, number=number.kind)
        word.cued = number.cued
        words.append(word)
        done = number.end
    words += _plain_words(text, done, len(text))
    for before, word in pairwise(words):
        word.breaks = "".join(_REAL_BREAK.findall(text[before.end : word.start]))
        if word.breaks == "." and _is_short_form(before, word):
            word.breaks = ""
    _add_marks(reading, words)
    return words


def _split(words: Sequence[_Word]) -> list[range]:
    """For each word the words around it up to the next punctuation."""
    if not words:
        return []
    starts = [i for i, word in enumerate(words) if i == 0 or word.breaks]
    ends = [*starts[1:], len(words)]
    return [range(a, b) for a, b in zip(starts, ends, strict=True) for _ in range(a, b)]


def _plain_words(text: str, start: int, end: int) -> Iterator[_Word]:
    for found in _WORD.finditer(text, start, end):
        word = found[0].strip(_EDGES)
        if word:
            at = found.start() + found[0].index(word)
            yield _Word(word, fold(word), at, at + len(word))


def _is_short_form(before: _Word, after: _Word) -> bool:
    """The full stop in "Opp. City Mall", "No. 12" and "Dr. Ambedkar Road" ends nothing."""
    if before.number is not None:
        return False
    if before.low in _UNITS | _NUMBER_WORDS:
        return len(after.low) == 1 or bool(re.search(r"\d", after.low))
    return (
        (len(before.low) == 1 and before.low.isalpha())
        or before.low in _SHORT_FORMS
        or (before.low,) in _RELATIONS_BEFORE
    )


def _add_marks(reading: Reading, words: Sequence[_Word]) -> None:
    of_token: list[list[Mark]] = [[] for _ in reading.tokens]
    for mark in reading.marks:
        for marks in of_token[mark.start : mark.end]:
            marks.append(mark)
    k = 0
    for index, token in enumerate(reading.tokens):
        while k < len(words) and words[k].end <= token.at:
            k += 1
        if k < len(words) and words[k].start <= token.at:
            words[k].marks += of_token[index]


def _count_digits(text: str) -> int:
    return sum(sign.isdigit() for sign in text)


def _tidy(pieces: Sequence[str]) -> str | None:
    value = ", ".join(" ".join(piece.split()).strip(_EDGES) for piece in pieces)
    return value if 0 < len(value) <= _MAX_LENGTH else None
