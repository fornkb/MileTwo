"""Ordinary words that the desk may read. They have no meaning for our rules.

An operator sees only words that we know, so that no name and no address can slip out. The words
of the rules alone would hide too much: "The box was [hidden]" helps nobody. This list is only for
the desk. It changes no answer, and nothing here is sent to an AI.

What must not be added: anything that is also a name, a place, a shop or a part of an address in
India. That is why common words such as "mani", "puri", "mili", "green" and "park" are missing.
"""

from app.language.reader import read

_ENGLISH = """
a able about accepted accepts account across again against ago all almost alone along already also
although always am amount an angry another answer answered any anybody anymore anyone anything app
are area around arrive arrived as ask asked asking automatic automatically available away bad
balance battery be became because become been being bell better between big bigger bill birthday
book booked both bought box bring broke broken brought but button buy buying by came can cannot
card careful careless cash chance change changed changes changing charge charged charges cheap
cheaper cheat cheated check checked checking clean clear close closed clothes cod collect
collected color colour come coming company complain complained complaint complete completely
condition confirm confirmed confirms connection consignee contact contacted copy correct correctly
cost could couldn't coupon courier's couriers credit customer cut damage damaged date days dead
debit decide decided delay delayed deliver delivered delivery details did didn't died difference
different difficult digit digits dirty do does doesn't doing don't done door double doubt down
dress due during each earlier early easy either else email emergency empty enough entry error even
ever every everyone everything exact exactly exam except exchange expected expensive experience
explain explained extra fair fake family fast fault few final finally find fine finish finished
first fix for forget forgot found friend from full function gave get getting gift give given go
goes going gone good got great guest guy had half hand handle happen happened hard has hasn't have
haven't having he health hear heard heavy help helped her here him his hold holiday horrible hour
hours how however hurry i idea if ill immediately important impossible in incomplete incorrect
inform information informed inside instead into invoice is isn't issue it item items its job just
keep kept kids kind knew knock knocked know known lady large last late later lazy least leave
leaving left less let letter lie lied like link list listen little lock locked long look looked
looking loose lose loss lost lot low lying made make making man many matter maybe me mean meant
meeting mention mentioned message messages might mind mine minute minutes miss missed missing
mistake mobile moment money month more most much must my myself name names need needed neither
network never next nice no nobody none normal not note nothing now number object of off offer
offered often ok okay old on once one ones online only open opened opening or order ordered
ordering orders other others our out outside over own pack package packaging packed packet paid
pair paper parcel part passed pathetic paused pay paying payment people per perhaps person phone
photo pick picked picture piece pieces plan please point policy poor possible premises price print
probably problem problems product promise promised proof proper properly provide purchase
purchased put quality quantity question quick quickly quite rang rather reach reachable reached
read ready real really reason receipt receive received recent recently recipient record records
refund refuse refused refusing reject rejected remember remove repeat replace replaced replacement
replied reply request requested reschedule rescheduled rest restricted result return returned
right ring ringing rude said same save saw say saying says scam second see seem seems seen send
sending sent serious server service serviceable set several shall share shared she shirt shoes
short should shouldn't show showed showing sick sign signal signed simple since single sir size
sleeping slow small so some somebody someone something sometimes soon sorry speak spoke spoken
staff start started status stay stayed still stole stolen stop stopped strange such suits support
sure switch switched switching system take taken taking talk talked tell telling terrible than
thank thanks that the their them then there these they thief thing things think this those though
thought through ticket tight till time times tired to together told too torn track tracking
transaction travel travelling tried trip trouble true trust try trying twice type unable
unavailable under understand understood unhappy unhelpful unknown unless unreachable until up
update updated upset urgent urgently us use used useless using very wait waited waiting waits
wallet want wanted wants was wasn't waste wasted watch way we wear wedding week weekend weeks well
went were weren't wet what whatever when where whether which while who whole whom whose why will
with within without won't word words work worked working worse worst would wouldn't write writing
written wrong wrote year years yes yet you your yours yourself
"""

_HINGLISH = """
aakar aake aaye aayega aayegi aayi aisa aise aisi ajeeb akela alag andar apka apke apko apna apne
apni areh arey arre asli baar baat bahar bahut baki band banda batana batao bataya bekar bheja
bhejna bhool bilkul bohot bola bole boli bolna bolo bura chala cheez chhota chhoti chori chota
choti dala dekha dekhna dekho dhoka dikha dikhao dikkat dobara dono dusra dusre dusri ekdum faltu
farak galat galti ghanta ghante ghatiya gussa hafta hafte hamara hamare hamari hamesha hazaar
intejaar intezaam intezaar intezar iska iske iski isko isliye itna itne itni jab jabki jaisa jaise
jawab jhoota jhooth jhuth jo jyada kaam kabhi kaha kahan kahin kaisa kaise kaisi kam karke karna
karne karta karte karti kaun kaunsa keemat khali kharab kharida khud kidhar kisi kisne kitna kitne
kitni kiya kiye kiyu koi koshish kripya kuch kyu kyun kyunki lagega lagta lekar likha log maaf
maal madad mahina mahine maine maloom manga mangwaya matlab mehenga mehnga mera mere meri mila
milega milna milta mujhe mujhko mujhse naam nakli naraz paisa paise pareshan pareshani pasand pata
phat phata phate poora purana purani raha rahe rahi rakha rehna rehta rehte rozana saaf saal sab
sabhi samaan samajh samajhna saman samay sirf soch socha tabhi tabiyat tha the thi thoda thodi
toota tooti tum tumhara turant tuta tuti unhone unka unke unko uska uske usko usne vaapas vapas
wahi waisa wajah waqt warna wo woh yaar yahi zaroorat zaroori zarurat zyada
"""

_HINDI = """
अगर अच्छा अच्छी अपना अपनी अपने अभी अरे अलग आई आऊंगा आए आना आप आपका आपकी आपके आपको आपने आया आयी
इंतज़ार इतना इतनी इतने इसका इसकी इसके इसको इसलिए उनका उनकी उनके उन्होंने उसका उसकी उसके उसको उसने
ऑर्डर और कब कभी कम करता करती करते करना करने कहा कहाँ का काम कितना कितनी कितने किया किसने किसी की
कुछ के कैंसिल कैसा कैसी कैसे को कोई कोशिश कौन क्या क्यों क्योंकि खराब खरीदा खाली गई गए गया गलत
गलती घंटा घंटे घटिया चाहिए चोरी छुट्टी छोटा छोटी जब जरूरत जरूरी जल्दी जवाब जाना जी जो ज्यादा झूठ
टूटा टूटी टूटे ठीक तक तब तुरंत तो था थी थे थोड़ा थोड़ी दिक्कत दिन दिया दूसरा दूसरी देखा देखो देना
देर दो दोनों दोबारा धोखा नंबर नकद नकली नहीं नाम ने पता पर परेशान परेशानी पसंद पहले पार्सल पुराना
पूरा पैकेट पैसा पैसे फटा फटी फिर फोन बंद बड़ा बड़ी बताइए बताओ बताया बहुत बात बाद बार बाहर बिल
बिल्कुल बीमार बॉक्स बोल बोला बोले भी भेजा भेजो मदद महंगा महीना महीने माफ मिनट मिला मिली मिले
मिलेगा मुझसे मुझे में मेरा मेरी मेरे मैं मैंने यह यहाँ ये रद्द रसीद रहा रही रहे रिफंड लगता लिखा
लिया लेकिन लेना लोग वजह वह वापस वो शिकायत सब समझ समय समस्या सवाल सही साइज साफ सामान साल सिर्फ से
हफ्ता हफ्ते हम हमने हमारा हमारी हमारे हमें हमेशा हर ही हुआ हुई हुए है हैं हो होगा होना
"""

_TAMIL = """
அதிகம் அது அதை அந்த அப்போது அளவு அழைக்கவில்லை அழைத்தேன் அவசரம் அவன் அவர் அவர்கள் ஆனால் ஆர்டர் இது
இதை இந்த இன்னும் இப்போது இருக்கிறது இருக்கிறேன் இருந்தது இருந்தேன் இல்லை உங்களுக்கு உங்கள் உடனே
உடைந்த உடைந்தது உடைந்து உதவி எங்கே எண் எதுவும் எந்த எனக்கு எனக்குத் என் என்ன என்னிடம் என்னுடைய
எப்படி எப்போது எல்லாம் எவ்வளவு ஏனெனில் ஏன் ஒரு கட்டணம் காத்திருக்கிறேன் காத்திருந்தேன்
கிடைக்கவில்லை கிடைத்தது கேட்டேன் கேள்வி கொஞ்சம் கொடுத்தேன் சரி சரியான சிறிய சில செய்தேன் சொன்னார்
சொன்னேன் தயவுசெய்து தருகிறேன் தவறான தவறு திரும்ப தெரியவில்லை நான் நிமிடம் நிறம் நீங்கள் நேரம் பணம்
பதில் பழைய பார்சல் பிரச்சனை பிறகு புகார் பெட்டி பெயர் பெரிய பொய் பொருள் மட்டும் மாதம் மிகவும்
மீண்டும் முடியாது முடியுமா முடியும் முன்பு யாராவது யாரும் யார் ரத்து ரொக்கம் ரொம்ப வந்தார்
வரவில்லை வருடம் வாங்கினேன் வாரம் விடுமுறை விலை வீட்டு வேண்டாம் வேண்டும் வேறு வேலை
"""

# Read like a message, so spelling is folded in the same way.
ORDINARY = frozenset(
    token.word for words in (_ENGLISH, _HINGLISH, _HINDI, _TAMIL) for token in read(words).tokens
)
