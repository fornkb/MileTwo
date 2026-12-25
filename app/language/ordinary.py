"""Ordinary words that the desk may read. They have no meaning for our rules.

An operator sees only words that we know, so that no name and no address can slip out. The words
of the rules alone would hide too much: "The box was [hidden]" helps nobody. This list is only for
the desk. It changes no answer, and nothing here is sent to an AI.

What must not be added: anything that is also a name, a place, a shop or a part of an address in
India. That is why common words such as "mani", "puri", "mili", "green" and "park" are missing.
"""

from app.language.reader import read

_ENGLISH = """
a able about account across again against ago all almost alone along already also although
always am amount an angry another answer answered any anybody anymore anyone anything app are
around arrive arrived as ask asked asking available away bad balance be became because become
been being bell better between big bigger bill birthday book booked both bought box bring broke
broken brought but button buy buying by came can cannot card careful careless cash chance charge
charged charges cheap cheaper cheat cheated check checked checking clean clear clothes collect
collected color colour come coming company complain complained complaint complete completely
condition confirm confirmed contact contacted copy correct correctly cost could couldn't coupon
credit customer cut damage damaged date days debit decide decided delay delayed deliver
delivered delivery details did didn't difference different difficult dirty do does doesn't doing
don't done door double doubt down dress due during each earlier early easy either else email
emergency empty enough error even ever every everyone everything exact exactly exam except
exchange expected expensive experience explain explained extra fair fake family fast fault few
final finally find fine finish finished first fix for forget forgot found friend from full
function gave get getting gift give given go goes going gone good got great guest guy had half
hand handle happen happened hard has hasn't have haven't having he health hear heard heavy help
helped her here him his hold holiday horrible hour hours how however hurry i idea if ill
immediately important impossible in incomplete incorrect inform information informed inside
instead into invoice is isn't issue it item items its job just keep kept kids kind knew knock
knocked know known lady large last late later lazy least leave leaving left less let letter lie
lied like link list listen little long look looked looking loose lose loss lost lot low lying
made make making man many matter maybe me mean meant meeting mention mentioned message messages
might mind mine minute minutes miss missed missing mistake mobile moment money month more most
much must my myself name need needed neither network never next nice no nobody none normal not
note nothing now number object of off offer offered often ok okay old on once one ones online
only open opened opening or order ordered ordering orders other others our out outside over own
pack package packaging packed packet paid pair paper parcel part pathetic pay paying payment
people per perhaps person phone photo pick picked picture piece pieces plan please point policy
poor possible price print probably problem problems product promise promised proof proper
properly provide purchase purchased put quality quantity question quick quickly quite rang
rather reach reached read ready real really reason receipt receive received recent recently
refund refuse refused refusing reject rejected remember remove repeat replace replaced
replacement replied reply request requested rest result return returned right ring ringing rude
said same save saw say saying says scam second see seem seems seen send sending sent serious
service set several shall she shirt shoes short should shouldn't show showed showing sick sign
signal signed simple since single sir size sleeping slow small so some somebody someone
something sometimes soon sorry speak spoke spoken staff start started status stay stayed still
stole stolen stop stopped strange such suits support sure system take taken taking talk talked
tell telling terrible than thank thanks that the their them then there these they thief thing
things think this those though thought through ticket tight till time times tired to together
told too torn track tracking transaction travel travelling tried trip trouble true trust try
trying twice type unable unavailable under understand understood unhappy unhelpful unknown
unless until up update updated upset urgent urgently us use used useless using very wait waited
waiting wallet want wanted wants was wasn't waste wasted watch way we wear wedding week weekend
weeks well went were weren't wet what whatever when where whether which while who whole whom
whose why will with within without won't word words work worked working worse worst would
wouldn't write writing written wrong wrote year years yes yet you your yours yourself
"""

_HINGLISH = """
aaye aayega aayegi aayi aake aakar aise aisa aisi ajeeb akela alag andar apka apke apko apna
apne apni asli baar baat bahar bahut bohot baki band banda bataya batao batana bekar bheja
bhejna bhool bilkul bola bolo bole boli bolna bura chala cheez chhota chhoti chori choti
chota dala dekha dekhna dekho dhoka dikha dikhao dikkat dobara dono dusra dusre dusri ekdum
faltu farak galat galti ghatiya ghanta ghante gussa hafta hafte hamara hamare hamari hamesha
hazaar intezaam intezar intezaar intejaar itna itne itni iska iske iski isko isliye jab jabki
jaisa jaise jawab jhooth jhoota jhuth jo jyada zyada kaam kabhi kaha kahan kahin kaisa kaise
kaisi kam karke karna karne karta karte karti kaun kaunsa keemat khali kharab kharida khud
kidhar kisi kisne kitna kitne kitni kiya kiye kiyu koi koshish kripya kuch kyu kyun kyunki lagta
lagega lekar likha log maaf maal madad mahina mahine maine maloom manga mangwaya matlab mehenga
mehnga mera mere meri mila milega milta milna mujhe mujhko mujhse naam nakli naraz pareshan
pareshani pasand pata paisa paise phata phate phat poora purana purani raha rahe rahi rakha
rehna rehta rehte rozana saaf saal sab sabhi samaan saman samajh samajhna samay sirf soch socha
tabhi tabiyat thoda thodi toota tuta tooti tuti tum tumhara turant tha thi the unka unke unko
unhone uska uske usko usne vapas vaapas wahi waisa wajah waqt warna wo woh yaar yahi zaroorat
zaroori zarurat
"""

_HINDI = """
अगर अच्छा अच्छी अपना अपनी अपने अभी अलग आई आए आऊंगा आना आप आपका आपकी आपके आपको आपने आया आयी
इंतज़ार इतना इतनी इतने इसलिए इसका इसकी इसके इसको उनका उनकी उनके उन्होंने उसका उसकी उसके उसको उसने
ऑर्डर और कब कभी कम करना करने करता करते करती कहाँ कहा का काम कितना कितनी कितने किया किसी किसने की
कुछ के कैंसिल कैसा कैसे कैसी को कोई कोशिश कौन क्या क्यों क्योंकि खराब खरीदा खाली गई गए गया गलत गलती
घंटा घंटे घटिया चाहिए चोरी छुट्टी छोटा छोटी जब जवाब जरूरत जरूरी जल्दी जाना जी जो ज्यादा झूठ टूटा टूटी
टूटे ठीक तक तब तुरंत तो था थी थे थोड़ा थोड़ी दिक्कत दिन दिया दूसरा दूसरी देखा देखो देना देर दो दोनों
दोबारा धोखा नंबर नकद नकली नहीं नाम ने पता पर परेशान परेशानी पसंद पहले पार्सल पुराना पूरा पैकेट पैसा
पैसे फटा फटी फिर फोन बंद बड़ा बड़ी बताइए बताओ बताया बहुत बात बाद बार बाहर बिल बिल्कुल बीमार बोल बोला
बोले बॉक्स भी भेजा भेजो मदद महंगा महीना महीने माफ मिनट मिला मिली मिले मिलेगा मुझसे मुझे में मेरा मेरी
मेरे मैं मैंने यह यहाँ ये रद्द रसीद रहा रही रहे रिफंड लगता लिखा लिया लेकिन लेना लोग वजह वापस वो वह शिकायत
सब सवाल समय समस्या समझ सही साइज साफ सामान साल सिर्फ से हफ्ता हफ्ते हम हमने हमारा हमारी हमारे हमें हमेशा
हर ही हुआ हुई हुए है हैं हो होगा होना
"""

_TAMIL = """
அதிகம் அது அதை அந்த அப்போது அழைத்தேன் அழைக்கவில்லை அளவு அவசரம் அவர் அவர்கள் அவன் ஆர்டர் ஆனால் இது இதை
இந்த இப்போது இருக்கிறது இருக்கிறேன் இருந்தது இருந்தேன் இல்லை இன்னும் உங்கள் உங்களுக்கு உடனே உடைந்தது உடைந்த
உடைந்து உதவி எங்கே எண் எதுவும் எந்த எப்படி எப்போது எல்லாம் எவ்வளவு என் என்ன என்னுடைய எனக்கு ஏன் ஏனெனில்
ஒரு கட்டணம் காத்திருக்கிறேன் காத்திருந்தேன் கிடைக்கவில்லை கிடைத்தது கேட்டேன் கேள்வி கொஞ்சம் கொடுத்தேன்
சரி சரியான சில சிறிய செய்தேன் சொன்னார் சொன்னேன் தயவுசெய்து தவறான தவறு திரும்ப நான் நிமிடம் நிறம் நீங்கள்
நேரம் பணம் பதில் பழைய பார்சல் பிரச்சனை பிறகு புகார் பெட்டி பெயர் பெரிய பொய் பொருள் மட்டும் மாதம் மிகவும் மீண்டும்
முடியாது முடியும் முன்பு யார் யாரும் ரத்து ரொக்கம் ரொம்ப வந்தார் வரவில்லை வருடம் வாங்கினேன் வாரம் விடுமுறை
விலை வேண்டாம் வேண்டும் வேலை வேறு
"""

# Read like a message, so spelling is folded in the same way.
ORDINARY = frozenset(
    token.word for words in (_ENGLISH, _HINGLISH, _HINDI, _TAMIL) for token in read(words).tokens
)
