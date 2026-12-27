"""The masked copy of a message: what must never be in it, and what must stay.

All people, places and numbers here are invented.
"""

import contextlib
import logging
import re
import time
import unicodedata

import pytest

from app.language.normalize import normalize
from app.language.reader import read
from app.safety import outbound
from app.safety.outbound import MAX_CHARACTERS, Known, is_projection, project

KNOWN = Known(
    name="Zubin Contractor",
    phone="+919812345678",
    awb="AWB7788123456",
    brand="Blue Kettle",
    places=("B-17, Shanti Kunj, 50 Feet Road", "Sai Mandir ke paas", "Coimbatore", "641001"),
)

# Slang, anger and plain words without anything personal. The model needs every word of these.
ORDINARY = """
arre nahi, us din nahi, uske agle din aana call karke
yaar scene thoda jhol hai, parso ke baad dekhte hain
bhai full lafda ho gaya, phatafat nipta do kal
kal subah wala slot pakka kar do na please
nahi re baba abhi mood nahi, agle hafte aana
mast service hai tum logon ki, ekdum jhakaas, thoda aur ghumao
aaj toh bilkul fursat nahi milegi, thursday chalega kya
kaam me phasa hu, sham ko 6 baje ke baad aana
main busy hu abhi, baad me baat karte hain
main thak gaya hu tumhare chakkar me
main ghar par nahi tha kal
24 dec ko bhej dena, 5 baje ke baad
24/12 ko shaam 5:30 baje chalega
24-12-2026 ko bhejna
25th ko nahi, 26th ko
guard ko de dena, main office me hu
mummy ko de dena ghar pe hain
padosi ko de do
bhaiya kitna ghumaoge, seedha bolo aaoge ya nahi
gali mat do bhai, kaam karo
tum log pagal ho kya
i am frustrated with this service
i am not home today, come tomorrow
this is ridiculous, third time you failed
this is not done yaar
can u pls make it wed evening, thx
gr8 come b4 5pm
2moro works for me, after 3
Cant do thursday, Saturday works better for me
I will be travelling till Friday
my husband will receive it
someone will be at home
the receiver's not home, come tomorrow
my name's not on the parcel
it's raining here, come tomorrow
OK
naan veliya irukken, appuram vaanga
indha vaaram semma tight, adutha vaaram paathukalam
machan summa kadupu ethadha, ozhunga konduva
naalaikku kaalaila vandhudunga pa, romba mukkiyam
veetla yaarum illa, sayangalam vaanga
seri da, apdiye pannidu
enna koduma sir idhu, mokka pannadhinga
naan officela irukken, 6 manikku mela vaanga
அண்ணா இன்னைக்கு முடியாது, நாளைக்கு காலைல வாங்க
ரொம்ப கடுப்பா இருக்கு, சீக்கிரம் குடுத்து தொலைங்க
வீட்ல யாரும் இல்ல, சாயந்திரம் வாங்க
நான் வெளியூர்ல இருக்கேன், திங்கட்கிழமை வாங்க
भाई आज तो बिल्कुल फुर्सत नहीं, परसों देखते हैं
यार क्या झोल है, फटाफट निपटा दो
मैं घर पर नहीं था, कल शाम को आना
सुबह ११ बजे के बाद आना
अरे छोड़ो यार, बाद में देखेंगे
KAL SHAAM KO BHEJ DO YAAR PHATAFAT
kal shaam ko
parcel lane wala aadmi bahut badtameez tha
mere bhai ab toh nipta do
do teen din baad aana
ek do din me bhej dena
come between 10-12 or 4-6
10:30 to 12:30 chalega
station pe hu abhi, kal aana
main market me hu, thodi der me aao
hospital me admit hu, next week aana
flat discount do toh lunga
near evening better
maine toh kab ka bola tha, sunte hi nahi ho tum
Kal aana. Jugaad kar lena koi
👍 theek hai
gate pe chhod dena
aap log bas timepass karte ho
thoda adjust karlo na, mamla garam hai
appo thaan free aaven, konjam wait pannunga
dei ennada idhu, oru vaaramaa ithe kadha
i dont remember placing any order
paisa vasool nahi hai yeh service
abe yaar tum log ka har baar ka natak hai, ab parso pakka na
chalo koi na, sunday ko sahi rahega apna
mujhe nahi lena ab, wapas le jao
kitni baar bolu, doosri baar khaali haath laut gaya banda
delivery wala bola kal aaunga aur gayab ho gaya
lunch ke baad try maro, usse pehle main busy
jab free hounga tab bata dunga
exam chal rahe hain, 28 ke baad bhejna
aaj ka scene off hai, kal ka rakh lo
thoda late night chalega kya, 9 ke baad
boss meeting me hu, baad me ping karo
isko cancel maro aur paisa lautao
hafte bhar se wait kar raha, kya majak hai
gaadi kharab ho gayi thi isliye nahi mila
ma'am please evening slot de dijiye
sir ji ek kaam karo, tuesday aa jao
not gonna be around tmrw, maybe the day after?
whoever comes should ring me first
nah scrap that, make it friday arvo
your rider was super rude and drove off
ugh, again? just bring it already
dude its been two weeks, sort it out
weekend's better, weekdays I'm swamped
could you guys swing by post 6
wife's gonna be there, just drop it with her
Bro please, Sunday morning only
Hello, Delivery boy never came, He lied
I want to Reschedule to Monday Evening
Not available Today. Come Tomorrow
inniku mudiyathu boss, naalaiku try pannunga
avan varave illa, poi solraan
kaasu ready ah iruku, seekrama anuppunga
ennanga idhu, moonu naala wait panren
adhu enaku vendam, thirupi eduthukonga
kaalaila vandha nalla irukkum, 10 manikku munnadi
naan oorla illa, pongal ku apram paakalam
dei loosu payale, ozhunga velai paaru
veetla paati irupaanga, avanga kitta kuduthudunga
பாஸ் இது சரிப்பட்டு வராது, வியாழன் பார்த்துக்கலாம்
நேத்தே வரேன்னு சொல்லிட்டு ஆளே காணோம்
கொஞ்சம் லேட்டா வந்தா பரவால்ல, ஆறு மணிக்கு மேல
எனக்கு இந்த பார்சல் வேணாம், எடுத்துட்டு போங்க
வாட்ச்மேன்கிட்ட குடுத்துட்டு போங்க
पार्सल वाले भैया कल दोपहर में आ जाना, आज निकल रहा हूँ
इतने दिन से लटका रखा है, हद है भाई
कल नहीं परसों, और फोन करके आना
मेरी बीवी घर पर रहेगी, उसे दे देना
क्या बकवास सर्विस है, जल्दी करवाओ
शनिवार को ठीक रहेगा, दस बजे के बाद
order kisi aur ka hai shayad, maine toh mangaya hi nahi
COD hai kya, card chalega
online pay kar du kya abhi
Kya yaar, Itna Late, Kab Aaoge
paani bhar gaya hai idhar, do din ruk jao
flat number toh sahi hi hai
address same hai, bas time badal do
mera address change nahi hua
block mat karo mujhe
near by koi nahi hai lene wala
room me hu, 5 min me aata hu
shop band hai aaj, kal khulegi
meet me @ gate . come fast
kal shaam ko aana mera naam sahi hai
yes my name is on the parcel, come tomorrow
parcel pe mera naam hai, kal bhejo
ghar pe hoon kal aana
मेरा नाम सही है कल आना
என் பெயர் சரி நாளைக்கு வாங்க
school ke time pe mat aana
park me baitha hu, aa jao jaldi
""".strip().split("\n")

# A message, then what must not be in its masked copy. "/" stands for a new line where it is alone.
CANARIES = """
mera naam Zubin hai kal bhejna|zubin
mera naam zoobin hai kal bhejna|zoobin
Zubin mera naam hai kal bhejna|zubin
kal shaam ko aana, zubin mera naam hai|zubin
kal aana zubin mera naam|zubin
zubin hi mera naam hai, kal aana|zubin
zubin hai mera naam kal shaam bhejna|zubin
zubin is my name, come tomorrow evening|zubin
zubin is the name, tomorrow evening please|zubin
zubin hoon kal aana|zubin
zubin hu, kal shaam ko bhejna|zubin
ज़ुबिन मेरा नाम है, कल भेजना|बिन
ज़ुबिन है मेरा नाम कल आना|बिन
ஜூபின் என் பெயர், நாளைக்கு வாங்க|பின்
ஜூபின் தான் என் பேரு நாளைக்கு வாங்க|பின்
zubin en peyar naalaikku vaanga|zubin
zubin thaan en peru naalaikku vaanga|zubin
my email zubin @ qmail . example kal aana|zubin
my email zubin @ qmail . example kal aana|qmail
zubin @ qmail.example pe mail karo|zubin
mail karo zubin @qmail . example kal|zubin
zubin dot c at qmail dot example, kal aana|zubin
zubin at the rate qmail dot example kal shaam ko aana|zubin
mail karo kal, zubin at qmail . example|zubin
zubin . c @ mail . qmail . example kal|zubin
zubin @ qmail . in kal aana|zubin
zubin at qmail dot co dot in kal shaam|zubin
zubin @ qbank kal aana|zubin
zubin @qbank kal aana|zubin
zubin एट qmail डॉट example कल आना|zubin
zubin एट जीमेल डॉट कॉम कल आना|zubin
मेरा ईमेल zubin @ qmail . example कल शाम|zubin
என் மெயில் zubin @ qmail . example நாளைக்கு வாங்க|zubin
मेरा नाम ज़ुबिन है, कल भेजना|बिन
என் பெயர் ஜூபின், நாளைக்கு வாங்க|பின்
z u b i n here, kal bhejo|z u b
Z.u.b.i.n bol raha hu kal aana|u.b
zubinji ko kal bhejna|zubin
call me on 98123 45678 kal|45678
call me on 98123-45678 after 5 pm|45678
९८१२३ ४५६७८ पर कॉल करके कल आना|45678
௯௮௧௨௩௪௫௬௭௮ கால் பண்ணிட்டு நாளைக்கு வாங்க|9812
９８１２３４５６７８ pe call karke kal aana|9812
nine eight one two three four five six seven eight pe call karna kal|three four
nau aath ek do teen char paanch chhe saat aath pe call karo kal|teen char
नौ आठ एक दो तीन चार पांच छह सात आठ पर कॉल करना कल|तीन चार
ஒன்பது எட்டு ஒன்று இரண்டு மூன்று நான்கு கால் பண்ணுங்க நாளைக்கு|மூன்று
double nine eight one two three pe call karo kal|eight one
9 8 1 2 3 4 5 6 7 8 pe call karo kal|2 3 4
9‌8‌1‌2‌3‌4‌5‌6‌7‌8 pe call kal|9812
(+91) 98.12.34.56.78 pe call kal|34
98123, 45678 kal shaam|45678
98 phir 12 phir 34 phir 56 phir 78 pe call kal|34
9̶8̶1̶2̶3̶4̶5̶6̶7̶8̶ call kal|9812
❾❽❶❷❸❹❺❻❼❽ call kal|812
zubin.c@example.com pe mail karo, kal aana|example
zubin dot c at gmail dot com pe mail karo kal|gmail
zubin @ gmail . com kal bhejo|gmail
zubin@okaxis pe refund bhejo kal|okaxis
9812345678@ybl pe bhejo|ybl
https://maps.app.goo.gl/AbC123 yahan aana kal|goo
maps dot com slash x kal dekho|maps dot
bit.ly/xyz kal aana|bit
www . example . com kal|example
pin 641001 hai kal bhejo|641001
pin 641 001 kal bhejo|001
pin ६४१००१ कल भेजो|641001
pin code six four one zero zero one kal bhejo|four one
641-001 kal bhejo|001
otp 4821 hai kal aana|4821
card 4111 1111 1111 1111 se pay karunga kal|1111
aadhaar 1234 5678 9012 kal|5678
AWB7788123456 kal bhejo|7788
awb 7788-123-456 kal bhejo|7788
order id OD-99812-77 kal bhejo|99812
order id QWERTYUI kal bhejo|qwerty
token plmoknijbuhvygctfxrdz kal|plmokn
flat 203 me aana kal|203
house no 12 kal aana|12
h.no. 12/4 kal aana|12/4
B-17 me aana kal|17
b 17 shanti kunj kal bhejo|shanti
B17 shanthi kunj kal bhejo|shanthi
शांति कुंज में कल भेजना|शांति
சாந்தி குஞ்ச் நாளைக்கு அனுப்புங்க|சாந்தி
sai mandir ke paas aana kal|sai
साई मंदिर के पास कल आना|साई
near Sai temple aana kal|sai
hanuman mandir ke paas kal aana|hanuman
ganesh temple opposite kal aana|ganesh
SBI ATM ke samne kal aana|sbi
near big bazaar kal aana|bazaar
opp City Pride mall kal aana|pride
पुराने पोस्ट ऑफिस के पास कल आना|पोस्ट
பிள்ளையார் கோவில் அருகில் நாளைக்கு வாங்க|பிள்ளையார்
pillaiyar kovil pakkathula naalaikku vaanga|pillaiyar
MG Road pe aana kal|mg
m g road pe aana kal|m g
laxmi nagar me aana kal|laxmi
लक्ष्मी नगर में कल आना|लक्ष्मी
காந்தி நகர் நாளைக்கு வாங்க|காந்தி
indiranagar me aana kal|indira
gali no 5 me aana kal|5
गली नंबर 5 में कल आना|5
sector 21 me aana kal|21
2nd floor pe aana kal|2nd
third cross me aana kal|third
main delhi me hu kal aana|delhi
मैं दिल्ली में हूं कल आना|दिल्ली
நான் சென்னைல இருக்கேன் நாளைக்கு வாங்க|சென்னை
coimbatorela irukken naalaikku vaanga|coimbatore
main jhumritalaiya me rehta hu kal aana|jhumri
naan pollachila irukken naalaikku vaanga|pollachi
suresh ko de dena kal|suresh
vishwanathan ko de dena kal|vishwanathan
सुरेश को दे देना कल|सुरेश
விஸ்வநாதன்கிட்ட குடுங்க நாளைக்கு|விஸ்வ
vishwanathan kitta kudunga naalaikku|vishwa
vishwanathankitta kudunga naalaikku|vishwa
ramesh bhai ko bol do kal|ramesh
bhatta ji se baat karo kal|bhatta
mera bhai omkar lega kal|omkar
my brother Omkar will collect tomorrow|omkar
this is omkar, come tomorrow|omkar
i am Omkar Bhatta, come tomorrow|bhatta
Omkar here, come tomorrow|omkar
come tomorrow - Omkar|omkar
come tomorrow regards omkar bhatta|omkar
come tomorrow / omkar bhatta|omkar
come tomorrow. Omkar|omkar
kal bhejna Omkar ke ghar|omkar
main omkar bol raha hu, kal bhejo|omkar
main omkar hu kal bhejo|omkar
मैं ओमकार बोल रहा हूं कल भेजो|ओमकार
நான் ஓம்கார் பேசுறேன் நாளைக்கு வாங்க|ஓம்கார்
naan omkar pesuren naalaikku vaanga|omkar
en peru omkar naalaikku vaanga|omkar
en peyar omkar, naalaikku vaanga|omkar
Mr. Bhatta ko kal bhejo|bhatta
R. K. Bhatta kal lenge|bhatta
c/o Omkar kal bhejo|omkar
@omkar_99 kal bhejo|omkar
blue kettle ka order kal bhejo|kettle
address shivaji chowk hai kal bhejo|shivaji
mera pata krishna villa hai kal bhejna|krishna
new address: 45 lake view residency, powai, kal bhejo|powai
12, shanti kunj, patel chowk, karol bagh, kal bhejna|karol
Rаhul kal bhejo|hul
ನನಗೆ ನಾಳೆ ಬೇಕು|ನಾಳೆ
Omkar Bhatta kal aana|bhatta
Kal Omkar Bhatta aayega|bhatta
rahul bhattarai kal aayega|bhattarai
Rahul Sharma, rahul.s@example.com, 98123 45678, scene thoda jhol hai kal dekhna|sharma
mera naam Zubin hai, zubin@example.com, 9812345678, yaar thoda jhanjhat hai phatafat nipta do|zubin
என் பெயர் ஜூபின், zubin@example.com, 98123 45678, ரொம்ப கடுப்பா இருக்கு சட்டுனு முடிங்க|zubin
12.9716, 77.5946 pe aana kal|9716
7J4VXQ+8M kal aana|7j4
MH12AB1234 gaadi khadi hai kal aana|mh12
bhai mai toh ab whitefeild shift ho gaya, udhar bhejo|whitefeild
ab hum kothrud me rehte hain|kothrud
i stay in kothrud now, come there|kothrud
staying at my cousin's place in Kothrud|kothrud
kothrud wale ghar pe bhejo|kothrud
neighbour ka naam bhupinder hai usko de do|bhupinder
Bhupinder ji ghar pe honge|bhupinder
bhupinder ko phone kar lena|bhupinder
bhupinder se puch lo|bhupinder
give to bhupinder tomorrow|bhupinder
ask bhupinder downstairs|bhupinder
hand it to Mrs Dsouza tomorrow|dsouza
its bhupinder, send tomorrow|bhupinder
this is Bhupinder Dhillon speaking, send tomorrow|dhillon
Thanks, Bhupinder|bhupinder
thanks / bhupinder|bhupinder
kal bhej do ~bhupinder|bhupinder
kal bhej do -Bhupinder|bhupinder
name bhupinder dhillon kal bhej do|dhillon
भूपिंदर को फोन कर लेना कल|भूपिंदर
मैं भूपिंदर हूं कल आना|भूपिंदर
पड़ोसी भूपिंदर को दे देना कल|भूपिंदर
என் தம்பி பூபிந்தர்கிட்ட குடுங்க நாளைக்கு|பூபிந்தர்
en thambi bhupinder kitta kudunga naalaiku|bhupinder
bhupinder nu oruthar irupar, avar kitta kudunga|bhupinder
next to sharda medical, kal aana|sharda
sharda medical ke bagal me kal aana|sharda
behind the old water tank kal aana|water tank
water tank ke paas kal aana|water
peepal ka ped hai jahan wahi aana kal|peepal
gate no 3 ke samne kal aana|gate no 3
tower C flat 1203 me aana kal|1203
C-1203 me aana kal|1203
4th floor, 12/7 linking road pe aana kal|linking
#45 kal aana|45
no 45 anna salai naalaiku vaanga|anna salai
kal sai nagar wale address pe bhejna|sai nagar
sainagar me bhejo kal|sainagar
साईं नगर में भेजो कल|साईं नगर
coimbtore me bhejo kal|coimbtore
kovai la irukken naalaiku vaanga|kovai
pincode 6 4 1 0 0 1 kal|0 0 1
pin: 641-001 hai|001
mera number 98 12 34 56 78 hai kal call karna|34 56
mera number +91-9812345678 hai kal call karna|9812
9812345678/9812345679 pe call karo kal|345679
number hai 98123.45678 kal call karo|45678
number hai 98123_45678 kal call karo|45678
number hai 98123x45678 kal call karo|45678
number hai 981 234 5678 kal call karo|234
number hai 9812 345 678 kal call karo|345
whatsapp karo 0091 98123 45678 kal|45678
landline 0422 2345678 kal call|2345678
९८ १२ ३४ ५६ ७८ पे कल कॉल|34 56
zubin(dot)c(at)gmail(dot)com pe mail kal|gmail
ZUBIN.C@EXAMPLE.COM kal|example
insta pe @zubin.c dm karo kal|zubin
example.com/track/99 kal dekha|track
Zubeen Contracter kal aana|contracter
CONTRACTOR kal aana|contractor
kontraktor saab kal aana|kontraktor
zu bin kal aana|zu bin
zubin's order kal bhejo|zubin
shanti-kunj kal aana|kunj
Shantikunj kal aana|shantikunj
fifty feet road kal aana|fifty
50ft road kal aana|50ft
PAN ABCDE1234F kal|abcde
order #QX-88213 kal bhejo|88213
ref no. 5567-AB kal bhejo|5567
kal aana, vpa zubin@ybl|ybl
""".strip().split("\n")


# Numbers read out as words: a message, then every word that must be gone from its masked copy.
SPOKEN = """
atthanve gyarah baarah baais taintis pe phone karna|atthanve gyarah baarah baais taintis
athanve gyara bara bayees tentees pe phone karna|athanve gyara bayees tentees
ninyanve sattasi pachpan ikyavan unsath pe kal call karo|ninyanve sattasi pachpan ikyavan unsath
number nau so gyarah baees hai kal|nau gyarah baees
nine oh one oh eight pe call karo kal|nine one eight
nine eight won zero five two tree kal|nine eight zero five two tree
number hai chhiyasi unhattar kal call karo|chhiyasi unhattar
nau sau ninyanve rupaye doonga kal|nau sau ninyanve
paanch sau rupaye doonga kal|paanch sau
double nine eight one pe call karo kal|double nine eight one
triple zero wala number hai kal dekho|triple zero
nau phir aath phir ek phir saat pe call karo|nau aath ek saat
nau, aath - ek ... saat pe call karo|nau aath ek saat
nineeightoneone pe call karo kal|nineeightoneone
mera number ninetyeight eleven hai kal call karo|ninetyeight eleven
98 gyarah 22 taintis pe call karo kal|gyarah taintis
अट्ठानवे ग्यारह बारह बाईस तैंतीस पर फोन करना|अट्ठानवे ग्यारह बारह बाईस तैंतीस
अठानवे ग्यारा बारा बाइस तेंतीस पर फोन करना|अठानवे ग्यारा बारा बाइस तेंतीस
निन्यानबे सतासी पचपन इक्यावन उनसठ पर कल फोन करना|निन्यानबे सतासी पचपन इक्यावन उनसठ
नौ सौ रुपये दूंगा कल|नौ सौ
पिन कोड चौंसठ दस है कल आना|चौंसठ दस
नाइन एट वन टू पर कल कॉल करना|नाइन एट वन टू
my number is ninety eight eleven twelve twenty two thirty three|ninety eight eleven twelve thirty
call ninety-eight, eleven and then twelve tomorrow|ninety eight eleven twelve
nine eight to five for six is where you call tomorrow|nine eight five six
nine hundred eleven rupees tomorrow|nine hundred eleven
pin code four eleven zero forty five|four eleven zero forty five
pincode chaar gyarah zero paintalis|chaar gyarah zero paintalis
pincode is sixty four kal aana|sixty four
otp is forty eight, come tomorrow|forty eight
otp: seven two kal aana|seven two
தொண்ணூற்று எட்டு பதினொன்று பன்னிரண்டு இருபத்திரண்டு கால் பண்ணுங்க|எட்டு பதினொன்று பன்னிரண்டு இருபத்திரண்டு
தொண்ணூத்தெட்டு பதினொண்ணு முப்பத்திமூணு கால் பண்ணுங்க|தொண்ணூத்தெட்டு பதினொண்ணு முப்பத்திமூணு
பின்கோடு அறுபத்து நாலு நாளைக்கு வாங்க|அறுபத்து நாலு
thonnuthi ettu pathinonnu pannendu irubathi rendu call pannunga|thonnuthi ettu pathinonnu pannendu
en number thonnuthettu pathinanju naalaikku vaanga|thonnuthettu pathinanju
""".strip().split("\n")

# Few numbers, or number words that mean something else. The model needs these to see the time.
SAID_TIMES = """
do din baad aana
do teen baje ke baad
ek baar call kar do
10 11 baje aana
two or three days later
do char din ruk jao
kal bhej do do teen baje ke baad
abhi rakh do ek do din me lunga
call kar do ek do ghante me
so sat sun ko mat aana
aap so rahe ho kya, teen din ho gaye
do so please
sat one or two pm works
dost ke saath do teen din bahar hu
no one came for two days
one of you come at five thirty
come between ten thirty and eleven thirty
five thirty to six thirty works
do teen ya chaar din baad
gyarah barah baje ke baad
twenty five december ko aana
teen baje se paanch baje ke beech aana
phone do teen baar kiya, kisi ne nahi uthaya
otp do teen baar aaya
i called two three times
phone karo do din baad
sau baar bola hai tumhe
hundred percent sure
दो तीन दिन बाद आना
एक दो घंटे में भेज दो
कल भेज दो दो तीन बजे के बाद
ग्यारह बारह बजे के बीच आना
साढ़े पांच बजे के बाद आना
दोस्त के साथ हूं, दो दिन बाद आना
ரெண்டு மூணு நாள் கழிச்சு வாங்க
பத்து பதினொன்று மணிக்கு வாங்க
rendu moonu naal kazhichu vaanga
pathu manikku mela vaanga
""".strip().split("\n")

LINKS = """
track . dellivery . in / abcxyz kal dekho|dellivery abcxyz
see dellivery . com / t / abcxyz|dellivery abcxyz
dellivery,com/abcxyz kal dekho|dellivery abcxyz
dellivery , com kal dekho|dellivery
bit(.)ly/abcd kal dekho|bit abcd
bit [.] ly / abcd kal dekho|bit abcd
bit{dot}ly/abcd kal dekho|bit abcd
dellivery dot com kal dekho|dellivery
dellivery dotcom kal dekho|dellivery
t . co / abcxyz kal dekho|abcxyz
dellivery dot in slash abcxyz kal dekho|dellivery abcxyz
bitly dot ly slash abcd kal dekho|bitly abcd
डेलिवरी डॉट कॉम कल देखो|डेलिवरी कॉम
டெல்லிவரி டாட் காம் நாளைக்கு பாருங்க|டெல்லிவரி காம்
dellivery.in kal dekho|dellivery
dellivery . in kal dekho|dellivery
dellivery.com?id=abcxyz kal dekho|dellivery abcxyz
wa . me / abcxyz kal dekho|wa abcxyz
see quickship . com . aana.In the evening|quickship
insta gurpreet_official kal dm karo|gurpreet official
gurpreet_official pe dm karo kal|gurpreet official
_gurpreet_official pe dm karo kal|gurpreet official
gurpreet.k_official pe dm karo kal|gurpreet official
insta @ gurpreet kal dm karo|gurpreet
insta id gurpreet hai kal dm karo|gurpreet
@_gurpreet.k kal dm karo|gurpreet
""".strip().split("\n")

PUNCTUATED = """
kal aana.In the evening
kal aana . in the evening
kal aana.in the evening
ghar pe hu.In evening come
haan,kal
haan,in the evening
ok,come tomorrow
nahi,kal aana,please.shaam ko
not today. info later
kal aana , shaam ko . theek hai
come at 5.In the evening
_please_ kal aana
kal/parso aana
kal aana.shop band hai aaj
thik hai.me kal aata hu
Kal Gyarah baje aana
theek hai.app me dekh lo
""".strip().split("\n")


def squeeze(text: str) -> str:
    """Only letters and plain digits, so spaces, dots and joiners cannot hide a canary."""
    plain = unicodedata.normalize("NFKC", text).casefold()
    return "".join(str(unicodedata.digit(char, char)) for char in plain if char.isalnum())


@pytest.mark.parametrize("message", ORDINARY)
def test_ordinary_words_come_out_unchanged(message: str) -> None:
    masked = project(message, KNOWN)
    assert (masked.text, masked.reason) == (normalize(message), "ok")


@pytest.mark.parametrize("case", CANARIES)
def test_nothing_personal_comes_out(case: str) -> None:
    message, _, canary = case.rpartition("|")
    assert squeeze(canary) in squeeze(message)  # else this case would prove nothing
    masked = project(message.replace(" / ", "\n"), KNOWN)
    if masked.text is None:
        assert masked.reason != "ok"
        return
    assert canary.casefold() not in masked.text.casefold()
    assert len(squeeze(canary)) < 4 or squeeze(canary) not in squeeze(masked.text)
    assert is_projection(masked.text)


@pytest.mark.parametrize("case", SPOKEN + LINKS)
def test_said_numbers_and_disguised_links_do_not_come_out(case: str) -> None:
    message, _, words = case.rpartition("|")
    masked = project(message, KNOWN)
    if masked.text is None:
        assert masked.reason != "ok"
        return
    left = outbound._words(" ".join(re.findall(rf"{outbound._ALNUM}+", masked.text)))
    secret = outbound._words(words)
    assert len(secret) == len(words.split())
    assert not left & secret
    assert "[" in masked.text
    assert is_projection(masked.text)


@pytest.mark.parametrize("message", SAID_TIMES + PUNCTUATED)
def test_said_times_and_plain_sentences_come_out_unchanged(message: str) -> None:
    masked = project(message, KNOWN)
    assert (masked.text, masked.reason) == (normalize(message), "ok")


@pytest.mark.parametrize("table", outbound._COUNTED)
def test_each_language_counts_without_a_gap(table: str) -> None:
    assert len(table.split()) in (20, 100)  # Tamil builds its tens from a stem


@pytest.mark.parametrize(
    "message",
    [
        "nau aath kal pe ek saat baad me gyarah pe pachpan",  # spread over the sentence
        "atthanve gyarah baais, wahi taintis chavalis",
        "atthanve gyarah brzk baais taintis",  # what stands in the middle?
    ],
)
def test_a_said_number_without_clear_ends_stays_here(message: str) -> None:
    assert project(message, KNOWN).reason == "number_unclear"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "atthanve gyarah baarah baais taintis pe phone karna, kal shaam ko",
            "[PHONE] pe phone karna, kal shaam ko",
        ),
        ("pincode chaar gyarah zero paintalis hai, kal aana", "pincode [PIN] hai, kal aana"),
        ("see dellivery . com / t / abcxyz kal", "see [LINK] kal"),
        ("insta gurpreet_official, kal aana", "insta [NAME], kal aana"),
        ("call me on 98123 45678 kal shaam ko", "call me on [PHONE] kal shaam ko"),
        ("zubin.c@example.com pe mail karo", "[EMAIL] pe mail karo"),
        ("https://example.com/a?b=c kal dekho", "[LINK] kal dekho"),
        ("pin 641001 hai, kal aana", "pin [PIN] hai, kal aana"),
        ("near Sai temple aana kal", "[ADDRESS] aana kal"),
        ("mera naam Zubin hai, kal bhejna", "mera naam [NAME] hai, kal bhejna"),
        ("my name's pranjali, need a jugaad", "my name's [NAME], need a jugaad"),
        ("my name’s pranjali, need a jugaad", "my name’s [NAME], need a jugaad"),
        ("my names pranjali, need a jugaad", "my names [NAME], need a jugaad"),
        ("the receiver's pranjali, come kal", "the receiver's [NAME], come kal"),
        ("it's pranjali here, come kal", "it's [NAME] here, come kal"),
        ("awb 7788-123-456 kal bhejo", "[ID] kal bhejo"),
        ("please ask Omkar tomorrow", "please ask [NAME] tomorrow"),
        ("yaar jhol hai [PHONE] pe call karo", "yaar jhol hai [PHONE] pe call karo"),
    ],
)
def test_a_whole_span_becomes_one_typed_placeholder(message: str, expected: str) -> None:
    assert project(message, KNOWN).text == expected


@pytest.mark.parametrize(
    ("message", "rest"),
    [
        (
            "mera naam Zubin hai, zubin@example.com, 98123 45678, "
            "yaar thoda jhanjhat hai phatafat nipta do",
            "yaar thoda jhanjhat hai phatafat nipta do",
        ),
        (
            "என் பெயர் ஜூபின், zubin@example.com, 98123 45678, ரொம்ப கடுப்பா இருக்கு சட்டுனு முடிங்க",
            "ரொம்ப கடுப்பா இருக்கு சட்டுனு முடிங்க",
        ),
        (
            "en peru zubin, zubin@example.com, 98123 45678, romba kadupu, seekrama mudinga pa",
            "romba kadupu, seekrama mudinga pa",
        ),
    ],
)
def test_words_after_masked_details_stay_usable(message: str, rest: str) -> None:
    masked = project(message, KNOWN).text
    assert masked is not None
    assert masked.endswith(rest)
    assert "[NAME]" in masked
    assert "[EMAIL], [PHONE]" in masked


@pytest.mark.parametrize(
    "message",
    [
        "mera naam Zubin hai, kal shaam ko aana",
        "98123 45678 pe call karo, kal shaam ko aana",
        "Sai Mandir ke paas aana, kal shaam ko",
        "Zubin here, come tomorrow evening",
        "என் பெயர் ஜூபின், நாளைக்கு சாயந்திரம் வாங்க",
        "मेरा नाम ज़ुबिन है, कल शाम को आना",
    ],
)
def test_the_day_and_the_slot_survive(message: str) -> None:
    masked = project(message, KNOWN).text
    assert masked is not None
    before = [mark.kind for mark in read(message).marks]
    after = [mark.kind for mark in read(masked).marks]
    assert [kind for kind in before if kind in after]
    for word in ("kal", "shaam", "tomorrow", "evening", "நாளைக்கு", "சாயந்திரம்", "कल", "शाम"):
        assert (word in masked) == (word in message)


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("a" * (MAX_CHARACTERS + 1), "too_long"),
        ("kal aana " * 1000, "too_long"),
        ("", "nothing_left"),
        ("98123 45678", "nothing_left"),
        ("Zubin, 641001", "nothing_left"),
        ("ನನಗೆ ನಾಳೆ ಬೇಕು", "unsupported_script"),
        ("Rаhul kal bhejo", "unsupported_script"),  # the first "а" is Cyrillic
        ("send it with Quillon Vexley Tarnby Osterman Brask please", "name_unclear"),
    ],
)
def test_it_refuses_with_a_code(message: str, reason: str) -> None:
    masked = project(message, KNOWN)
    assert (masked.text, masked.reason) == (None, reason)


def test_masking_logs_nothing_and_raises_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        for case in CANARIES:
            project(case, KNOWN)
    assert caplog.records == []


def test_no_detail_shows_in_a_repr() -> None:
    shown = repr(KNOWN) + repr(project("98123 45678 " + "x" * 500, KNOWN))
    for secret in ("Zubin", "98123", "7788", "Kettle", "Shanti", "641001"):
        assert secret not in shown


@pytest.mark.parametrize("name", ["Naam Kumar", "Name", "Asha Mera"])
@pytest.mark.parametrize("message", ["zubin mera naam hai", "zubin is my name, come tomorrow"])
def test_a_known_name_like_the_phrase_does_not_switch_the_rule_off(name: str, message: str) -> None:
    masked = project(message, Known(name=name))
    assert "zubin" not in (masked.text or "")


@pytest.mark.parametrize(
    "known", [Known(), Known(name="", phone="", awb="", brand="", places=("",))]
)
def test_empty_details_hide_nothing(known: Known) -> None:
    assert project("kal shaam ko aana yaar", known).text == "kal shaam ko aana yaar"


@pytest.mark.parametrize(
    "piece",
    [
        *("a ", "1 ", "near ", "a,", "- ", "@", "a.b.", "dot ", "Aa ", "z u b i ", "[", "\n", "🙏"),
        *("a @ ", "a @ b . ", "a at b dot ", "a.", "xu mera naam "),
    ],
)
def test_a_hostile_message_cannot_hold_the_server(piece: str) -> None:
    started = time.perf_counter()
    project((piece * MAX_CHARACTERS)[:MAX_CHARACTERS], KNOWN)
    assert time.perf_counter() - started < 3  # about 0.2 s here, with room for a slow machine


@pytest.mark.parametrize(
    "piece",
    [
        "nau ",
        "do ",
        "a . ",
        "a,",
        "a dot ",
        ". in ",
        "a.in ",
        "/ ",
        "a.com / ",
        "a_",
        "a @ b . ",
        "a at b dot ",
        "a+",
        "_",
        "oneone",
    ],
)
def test_the_code_patterns_take_linear_time(piece: str) -> None:
    started = time.perf_counter()
    with contextlib.suppress(outbound._Refused):
        outbound._mask_codes((piece * 1000)[:1000])
    assert time.perf_counter() - started < 1
