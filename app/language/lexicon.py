"""The words that we recognise, as data. A word that is not here counts as unknown.

Each list is comma separated and may hold phrases. The longest phrase wins, so "day after
tomorrow" is never read as "tomorrow". Spelling variants are listed; repeated letters
("haaaan"), case, nukta and chandrabindu are folded by the reader.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import Enum, auto

from app.core.rules import Slot
from app.language.types import DayWords, Language, Want


class Kind(Enum):
    DAY = auto()
    SLOT = auto()
    YES = auto()
    AGREE = auto()  # "ji", "kar do": agreement only when nothing else is said
    NO = auto()  # English "no": an answer, rarely a negation of its neighbour
    NOT = auto()  # negates what follows: "not tomorrow"
    NAHI = auto()  # negates what precedes: "kal nahi"
    NA = auto()  # "na bhejo" negates, "aa jao na" only asks nicely
    SWAP_BEFORE = auto()  # "kal ki jagah parso": the day before it is replaced
    SWAP_AFTER = auto()  # "instead of tomorrow"
    FIX = auto()  # "actually": what follows replaces what came before
    OR = auto()
    AND = auto()
    BUT = auto()
    PAR = auto()  # Hindi "but" and also "on"
    PAST = auto()
    THE = auto()  # the English article, or Hindi "were"
    QUESTION = auto()
    IF = auto()
    FILLER = auto()  # polite words, pronouns, particles: no meaning for us
    MOVE = auto()  # delivery verbs and nouns
    VAGUE = auto()  # known, but it changes the meaning of a yes
    CALL = auto()
    BEFORE = auto()
    KIN = auto()  # a family member
    KIN_TO = auto()  # "to mother" as one Tamil word
    VOCATIVE = auto()  # "bhai": family, or only a friendly address
    TO = auto()
    TAKE = auto()
    GIVE = auto()
    THANKS = auto()
    ABUSE = auto()
    WANT = auto()
    ADDRESS = auto()
    CHANGE = auto()
    WRONG = auto()
    PAY = auto()
    ONLINE = auto()
    AGENT = auto()
    OCLOCK = auto()
    AM = auto()
    PM = auto()
    MONTH = auto()
    ORDINAL = auto()
    DATE_WORD = auto()  # "tarikh": the number before it is a day of the month
    DAYS = auto()  # the unit in "3 days later"
    WEEKS = auto()
    LATER = auto()
    WITHIN = auto()  # "in", "after": before "3 days"
    TOM = auto()
    PLACE_PART = auto()  # "floor": the number before it is not a date
    NUMBER = auto()
    EMOJI = auto()
    BREAK = auto()
    UNKNOWN = auto()


type Value = DayWords | Slot | Want | int | None


@dataclass(frozen=True, slots=True)
class Entry:
    kind: Kind
    value: Value = None


type Meaning = tuple[Entry, ...]
type Phrases = Mapping[Meaning, str]


def _one(kind: Kind, value: Value = None) -> Meaning:
    return (Entry(kind, value),)


def _day(offset: int) -> Meaning:
    return _one(Kind.DAY, DayWords(offset=offset))


def _weekday(number: int) -> Meaning:
    return _one(Kind.DAY, DayWords(weekday=number))


def _month(number: int) -> Meaning:
    return _one(Kind.MONTH, number)


_MOVED = _one(Kind.WANT, Want.ADDRESS)
_BEYOND = _one(Kind.DAY, DayWords(beyond=True))
_MORNING = _one(Kind.SLOT, Slot.MORNING)
_AFTERNOON = _one(Kind.SLOT, Slot.AFTERNOON)
_EVENING = _one(Kind.SLOT, Slot.EVENING)
_YES = _one(Kind.YES)
_AGREE = _one(Kind.AGREE)
_NOT = _one(Kind.NOT)
_NAHI = _one(Kind.NAHI)
_PAST = _one(Kind.PAST)
_QUESTION = _one(Kind.QUESTION)
_IF = _one(Kind.IF)
_FILLER = _one(Kind.FILLER)
_MOVE = _one(Kind.MOVE)
_VAGUE = _one(Kind.VAGUE)
_CALL = _one(Kind.CALL)
_BEFORE = _one(Kind.BEFORE)
_KIN = _one(Kind.KIN)
_VOCATIVE = _one(Kind.VOCATIVE)
_TAKE = _one(Kind.TAKE)
# "le lega" can only be said about someone else, so a friendly "bhai" is then a real brother.
_WILL_TAKE = _one(Kind.TAKE, 3)
_GIVE = _one(Kind.GIVE)
_THANKS = _one(Kind.THANKS)
_ABUSE = _one(Kind.ABUSE)
_AND = _one(Kind.AND)
_BUT = _one(Kind.BUT)
_OR = _one(Kind.OR)
_ADDRESS = _one(Kind.ADDRESS)
_CHANGE = _one(Kind.CHANGE)
_WRONG = _one(Kind.WRONG)
_PAY = _one(Kind.PAY)
_ONLINE = _one(Kind.ONLINE)
_AGENT = _one(Kind.AGENT)
_OCLOCK = _one(Kind.OCLOCK)
_DATE_WORD = _one(Kind.DATE_WORD)
_DAYS = _one(Kind.DAYS)
_WEEKS = _one(Kind.WEEKS)
_LATER = _one(Kind.LATER)
_HUMAN = _one(Kind.WANT, Want.HUMAN)
_PAY_ONLINE = _one(Kind.WANT, Want.PAY_ONLINE)
_RETURN = _one(Kind.WANT, Want.RETURN)
_DISCOUNT = _one(Kind.WANT, Want.DISCOUNT)
_CALL_FIRST = (Entry(Kind.CALL), Entry(Kind.BEFORE), Entry(Kind.MOVE))

# Used alike in every language, so they say nothing about the language of the customer.
_NEUTRAL: Phrases = {
    _YES: "yes, y, yeah, yep, yup, ok, okay, okk, okey, okie, oky, kk, sure, confirm, confirmed, "
    "done, correct, right, fine, 👍, 👌, ✅, ✔, ☑, 💯, 🆗",
    _one(Kind.NO): "no, nope, 👎, ❌",
    _FILLER: "please, pls, plz, plss, plese, pleas, sir, madam, maam, hi, hello, hey, helo, 😊, "
    "🙂, 😀, 😃, 😄, 😁",
    _AGREE: "ji, k",
    _FILLER + _FILLER: "good morning, good evening, good afternoon, good night, gud morning, gm",
    _THANKS: "thanks, thank you, thank u, thankyou, thank, thanku, thx, ty, tysm, thanx, tnx, 🙏",
    _MORNING: "morning, mornin, mrng, mrg, morng, mng",
    _AFTERNOON: "afternoon, aftrnoon, afternon, aftenoon, noon",
    _EVENING: "evening, eve, evng, evg, evening time, evenin, evning, night, nite",
    _MOVE: "delivery, delivry, parcel, order, courier, package, product, item, deliver, "
    "reschedule, schedule, delivery boy, delivery man, delivery agent, delivery executive, "
    "delivery person, delivery guy, delivery partner, courier boy, courier agent",
    _ADDRESS: "address, adress, addres, adres, addr, location, pincode, pin code, landmark, pin",
    _one(Kind.UNKNOWN): "message, messages, msg, msgs, sms, whatsapp",
    _CALL: "call, phone, fone",
    _AGENT: "agent, executive, manager, supervisor",
    _HUMAN: "agent chahiye, agent se, representative, customer care, customer support, "
    "customer service, helpline, "
    "human, real person, support team, live agent, human agent",
    _PAY_ONLINE: "upi, gpay, google pay, googlepay, g pay, phonepe, phone pe se, phone pay, "
    "phone pe payment, paytm, prepaid, pre paid, payment link, online payment, pay online, "
    "online pay, netbanking, net banking, bhim, upi payment, upi se",
    _PAY: "pay, payment, paying",
    _ONLINE: "online",
    _RETURN: "cancel, cancelled, canceled, cancle, cancell, cancelation, cancellation, return, "
    "returned",
    _DISCOUNT: "discount, refund, cashback, cash back, free delivery, offer, offers, coupon, "
    "refunds, discounts, concession",
    _one(Kind.PLACE_PART): "stop",
    _one(Kind.AM): "am",
    _one(Kind.PM): "pm",
    _VOCATIVE: "bro, bhai, uncle, aunty, auntie, amma, anna, appa",
    _KIN: "mummy, papa, mom, dad, family, wife, husband, brother, sister, mother, father",
}

_ENGLISH: Phrases = {
    _day(0): "today, todays, tday, today itself",
    _day(1): "tomorrow, tmrw, tmr, tmw, tmrrw, tommorow, tomorow, tommorrow, tomorrw, tomorro, "
    "2morrow, 2moro, 2mrw, tomm, tommorw, tomorrows, tomoro, tmro",
    _day(2): "day after tomorrow, day after tommorow, day after tomorow, day after tommorrow, "
    "day after tmrw, day after tmr, day after, dayafter tomorrow, day aftr tomorrow, overmorrow",
    _one(Kind.TOM): "tom",
    (*_day(0), *_EVENING): "tonight, tonite, this evening, 2nite",
    (*_day(0), *_MORNING): "this morning",
    (*_day(0), *_AFTERNOON): "this afternoon",
    _BEYOND: "next week, next month, nxt week, coming week, following week, after next week, "
    "after a week, a week later, "
    "after one week, one week later, after few days, after a few days",
    _weekday(0): "monday, mon, mondays",
    _weekday(1): "tuesday, tue, tues, tuesdays",
    _weekday(2): "wednesday, wed, wednesdays, wensday, wednsday, wednessday",
    _weekday(3): "thursday, thu, thur, thurs, thursdays, thrusday, thursady",
    _weekday(4): "friday, fri, fridays",
    _weekday(5): "saturday, sat, saturdays, satuday, saterday",
    _weekday(6): "sunday, sun, sundays",
    _month(1): "january, jan",
    _month(2): "february, feb",
    _month(3): "march, mar",
    _month(4): "april, apr",
    _month(5): "may",
    _month(6): "june, jun",
    _month(7): "july, jul",
    _month(8): "august, aug",
    _month(9): "september, sep, sept",
    _month(10): "october, oct",
    _month(11): "november, nov",
    _month(12): "december, dec",
    _MORNING: "early morning",
    _EVENING: "late evening, evenings, nights",
    _YES: "yes yes, agreed, perfect, great, thats fine, thats right, thats correct, sounds good, "
    "works for me, that works, this works, it works, go ahead, please do, all good, yes it is, "
    "good, absolutely, definitely, okay fine",
    _NOT: "not, dont, do not, cant, can not, cannot, wont, will not, never, wouldnt, couldnt, "
    "shouldnt, isnt, arent, nobody, no one, noone, doesnt, does not, unable, neither, nor, aint",
    _one(Kind.SWAP_AFTER): "instead of, rather than",
    _one(Kind.FIX): "instead, actually, rather, make it, change it to, change to, sorry, i mean",
    _OR: "or, either",
    _AND: "and, n, so, because, since, coz, bcoz, cuz, as, then, therefore",
    _BUT: "but, however, except, though, although",
    _PAST: "came, was, were, didnt, did not, did, wasnt, werent, yesterday, had, went, called, "
    "waited, missed, ago, hasnt, havent, has not, have not, arrived, delivered, attempted, tried, "
    "last night, last week, had been, received, hadnt",
    _one(Kind.THE): "the",
    _QUESTION: "what, whats, why, when, how, who, where, which, whose, how much, how many",
    _IF: "if, unless, otherwise, else, whether, only if, provided, in case, maybe, "
    "perhaps, might, depends, suppose",
    _FILLER: "a, an, my, me, i, im, ill, we, us, our, you, u, ur, your, it, its, is, are, r, be, "
    "will, would, can, could, shall, should, to, at, in, on, for, of, by, this, that, thats, "
    "these, there, here, now, just, also, again, any, some, anytime, any time, dear, kindly, "
    "have, has, do, does, he, she, they, him, them, his, her, theyll, youll, hell, ive, "
    "time, day, slot, around, about, between, with, from, need, want, like, prefer, better, "
    "possible, convenient, suitable, suits, best, ideal, id, lets, let, get, getting, make, both, "
    "all, "
    "ma, dude, brother pls, team, itself, next, coming, good morning, good evening, "
    "good afternoon, good night, morning sir, no problem, no issue, no issues, no worries, "
    "not a problem, right now, told, said, say, saying, asked, am i, i am, okay so, well, "
    "yours, mine, everyone, someone, somebody, anyone, anybody, one, too, very, bit, "
    "guys, usually, earliest, sometime, preferably, half, second half, first half, up to",
    _MOVE: "come, comes, delivering, send, sent, bring, drop, visit, arrive, reach, parcels, "
    "orders, home, house, at home, available, availability, free, works, work, ok to come, "
    "come back, come again, return tomorrow, try, try again, reattempt, attempt, redeliver, "
    "collect it, delivery is, pick up, plan, arrange, book, keep, accept it, receive, shipment, "
    "work for me",
    _VAGUE: "sending, messaging, texting, texts, office, next time, same, "
    "early, earlier, late, later, soon, asap, fast, quickly, quick, urgent, urgently, "
    "immediately, out, out of town, out of station, until, till, wait, already, only, busy, "
    "before that, after, before, change time, "
    "change the time, change date, change the date, change day, change the day, other, another, "
    "another day, different day, some other day, other day, some other time, hold, still",
    _CALL_FIRST: "call and come, call then come, phone and come, call before, call first, "
    "call me first, call me before, ring before, ring me before, ring me first, ring first",
    _CALL: "ring, give me a call, give a call, phone call, call up",
    _BEFORE: "before coming, before arriving, before you come, before reaching, before delivery, "
    "before delivering, before arrival, before you reach, before u come, before you arrive, "
    "before you deliver, beforehand, prior to",
    _KIN: "son, daughter, parents, family member, family members, my family, kids, grandfather, "
    "grandmother, cousin, folks, my brother, my sister, my uncle, my aunty, my aunt, my mom, "
    "my dad, my bro, my mother in law, my father in law, mother in law, father in law, "
    "roommate at home",
    _TAKE: "take, collect, accept, receive it, take it, collect it, will receive, will collect, "
    "will take, pick it up, get it from you",
    _GIVE: "give, hand, handover, hand over, give it, hand it, leave it with, give the parcel",
    _ABUSE: "idiot, idiots, stupid, useless, nonsense, pathetic, rubbish, worst, shut up, moron, "
    "morons, dumb, fool, fools, bloody, bastard, bastards, shit, bullshit, fuck, fucking, "
    "fuck off, "
    "damn, ridiculous, disgusting, wasting my time, waste my time, stop wasting my time, "
    "waste of time, wasting time, stop wasting time, go to hell, cheaters, scammers, losers, "
    "irresponsible, spamming me, stop calling me, stop calling, stop phoning, stop bothering me",
    _WRONG: "wrong, incorrect",
    _CHANGE: "change, changed, new, update, updated, modify, different, moved, shifted, edit",
    _MOVED: "new house, new home, moved house, shifted house, shifted home, old address",
    _HUMAN: "talk to a person, talk to person, talk to someone, talk to somebody, talk to a human, "
    "talk to human, speak to a person, speak to someone, speak to somebody, speak to a human, "
    "speak with someone, speak to human, talk with someone, connect me to someone, "
    "talk to a real person, speak to a real person, talk to an agent, speak to an agent, "
    "talk to your team, speak to your team, talk to manager, speak to manager, "
    "talk to a manager, speak to a manager, human being, talk to some person, talk to support",
    _PAY_ONLINE: "pay by upi, pay with upi, pay by card, card payment, pay by phone pe, "
    "pay through upi, digital payment",
    _RETURN: "stop delivery, stop the delivery, stop my delivery, stop this delivery, "
    "never ordered, didnt order, did not order, not ordered, havent ordered, "
    "have not ordered, didnt place, did not place, never placed, dont need, do not need, "
    "no longer need, no longer want, not interested, send it back, send back, take it back, "
    "not my order, return it, dont want it anymore, not needed, not required, "
    "never ordered anything, refuse the order, call off",
    (*_NOT, *_RETURN): "dont want, do not want, not want, dont want it, do not want it, "
    "dont want this, do not want this, dont want the, didnt want",
    _DISCOUNT: "money back, reduce the price, less price, reduce price, lower price, "
    "free shipping, best price, price less, extra off",
    _one(Kind.ORDINAL): "st, nd, rd, th",
    _DATE_WORD: "date",
    _DAYS: "days, day",
    _WEEKS: "weeks, week",
    _LATER: "later, later on, time",
    _one(Kind.WITHIN): "after, in, within",
    _OCLOCK: "oclock, o clock, hrs, hours",
    _one(Kind.PLACE_PART): "floor, street, cross, main, block, phase, stage, sector, road, lane, "
    "avenue, flat, tower, wing, building, apartment, door, gate",
}

_HINGLISH: Phrases = {
    _day(0): "aaj, aj, aaj hi, aaj he, aajj, aj hi",
    _day(1): "kal, kl, kal hi, kall, kal ko",
    _day(2): "parso, parson, parsu, parsoon, parso hi, parsho, parsi ko, parso ko, parson ko",
    (*_day(0), *_EVENING): "aaj raat, aaj raat ko",
    _BEYOND: "agle hafte, agle hafta, agla hafta, agle haftey, agle week, agle mahine, "
    "agle maheene, next hafte, agle hafte mein, hafte baad, ek hafte baad, hafte bhar baad",
    _weekday(0): "somwar, somvar, somvaar, somwaar",
    _weekday(1): "mangal, mangalwar, mangalvar, mangalwaar, mangalvaar",
    _weekday(2): "budh, budhwar, budhvar, budhwaar, budhvaar",
    _weekday(3): "guruvar, guruwar, guruvaar, guruwaar, brihaspativar, brihaspatiwar, veervar, "
    "veerwar, jumerat, bruhaspativar",
    _weekday(4): "shukra, shukrawar, shukravar, shukrwar, shukrvar, shukravaar, shukrawaar, "
    "juma, jumma",
    _weekday(5): "shanivar, shaniwar, shanivaar, shaniwaar, shanichar",
    _weekday(6): "itwar, itvar, itwaar, itvaar, ravivar, raviwar, ravivaar, raviwaar",
    _MORNING: "subah, subha, suba, subeh, savere, sawere, sabere, subah subah, subah savere, "
    "sube, subah ko, subh",
    _AFTERNOON: "dopahar, dopeher, dopahr, dopehar, dophar, dupahar, dopahar ko, dupeher, "
    "dopher, dopaher",
    _EVENING: "shaam, sham, shyam ko, saam, shaam ko, sham ko, raat, rat ko, raat ko, shaamko",
    _YES: "haan, ha, haa, han, haanji, hanji, haan ji, han ji, ji haan, ji han, ji ha, ha ji, "
    "sahi rahega, theek rahega, thik rahega, theek rahegi, "
    "thik rhega, acha rahega, sahi, sahi hai, sahi h, theek, theek hai, thik, thik hai, theek h, "
    "thik h, tik hai, "
    "teek hai, thk hai, tk, bilkul, pakka, chalega, haan bilkul, zaroor, jarur, zarur, "
    "manzoor hai, badhiya, haan sahi, hn, hnji, hmm haan, mast, chalta hai",
    _AGREE: "kar do, kar dijiye, kr do, kar dena, kardo, krdo, kar dijiyega, kardijiye, kar dein, "
    "ho jayega, rakh do, rakh dijiye, rakh lo, kar lo, kr dijiye, book kar do, krdijiye",
    _NAHI: "nahi, nahin, nai, nahee, nhi, nei, mat, nahi nahi, mt, nehi, nahii, mat hi",
    _one(Kind.NA): "na, naa",
    _one(Kind.SWAP_BEFORE): "ki jagah, ke bajay, ke bajaye, ke badle, ki bajay, ke jagah",
    _one(Kind.FIX): "balki, asal mein",
    _OR: "ya, ya phir, ya fir, athva",
    _AND: "aur, or phir, phir, fir, kyunki, kyuki, kyonki, kyoki, isliye, islie, tab, tabhi",
    _BUT: "lekin, magar, lekin haan, kintu, par haan",
    _one(Kind.PAR): "par, pr",
    _PAST: "aaya, aaye, aayi, aya, aye, ayi, aai, tha, thi, thaa, gaya, gayi, gaye, gya, gyi, "
    "kiya, kia, kiye, mila, mili, mile, hua, hui, hue, diya, liya, beeta, nikla, pahuncha, "
    "pahunche, lautaya, chala gaya, beet gaya",
    _QUESTION: "kya, kyun, kyu, kyon, kiyu, kab, kaise, kaisa, kaun, kon, kahan, kaha par, "
    "kidhar, kitna, kitne, kitni, kaunsa, konsa, kaunse, kis, kisne",
    _IF: "agar, agr, yadi, warna, varna, nahi to, nahi toh, nahin to, shayad, jab tak, jab, agar",
    _FILLER: "maine, itne, bar bar, baar baar, payega, payegi, paega, payenge, paunga, paungi, "
    "karao, dete, deta, hai, h, hain, he, ho, hoon, hun, hu, ka, ki, ke, "
    "k, se, mein, me, main, mai, "
    "mujhe, mujhko, muje, mera, meri, mere, hum, hame, humein, hamein, hamara, hamare, hamari, "
    "aap, ap, aapka, aapke, aapki, aapko, tum, tumhara, ye, yeh, yah, is, us, wo, woh, voh, vo, "
    "to, toh, hi, bhi, bi, lo, le, lena, lijiye, lijiyega, karo, kar, karna, kr, kro, krna, "
    "karein, kare, karen, karke, kariye, kijiye, kijiyega, kare to, "
    "de, do, dena, dijiye, dijiyega, dein, den, jana, jaana, jao, jaye, jaaye, jaiye, jaiyega, "
    "sakte, sakta, sakti, skte, skta, rahe, raha, rahi, hoga, hogi, honge, hoge, chahta, chahti, "
    "chahte, wala, wale, wali, vala, vale, tak, din, samay, time pe, ek, baar, bar, sirf, bas, "
    "bus itna, abhi, ab, yaar, yar, saab, sahab, sahib, "
    "namaste, namaskar, namaskaar, pranam, achha, acha, accha, achcha, kripya, krupya, kripaya, "
    "meherbani, koi baat nahi, koi baat nhi, koi dikkat nahi, koi dikat nahi, "
    "koi problem nahi, koi, kisi, kuch, kabhi, kabhi bhi, kisi bhi, aas paas, karib, kareeb, "
    "lagbhag, pe, dono, sab, log, hota, hoti, hote, wahi, yahi, wahin, yahin, yahan, yaha, "
    "wahan, waha, agle, agla, is baar, khud, sun lo, suno, suniye, sun bhai, sun na, dekho, "
    "dekhiye, bolo, bola, boliye, bol, bataya, kaha, "
    "shubh prabhat, suprabhat, theek se, der, tarah, apna, apne, apni, ne, baje tak, zara, jara, "
    "chalo, matlab, itna, inko, isko, ise, use kar, unka, liye, taraf",
    _MOVE: "aana, ana, aao, aaiye, aaiyega, aiye, aiyega, aa, aa jao, aajao, ajao, aa jana, "
    "aajana, ajana, aa jaiye, aa jaiyega, aayega, aayenge, aaoge, aaogay, aaye to, aaein, aayein, "
    "ayega, ayenge, aaenge, aayega kya, aate, aa sakte, aa jaye, aa jayein, aa jaana, aajaye, "
    "bhej, bhejo, bhejna, bhejiye, bhejiyega, bhejein, bheje, bhej do, bhej dijiye, bhej dena, "
    "bhejwa, bhijwa, bhijwao, bhijwa do, bhejoge, lao, laao, laana, lana, laiye, laiyega, "
    "le aana, le aao, le aaiye, leke aana, lekar aana, "
    "pahuncha, pahuncha do, pahunchao, pahucha, pahucha do, pahunchana, pahucha dena, "
    "ghar, ghr, ghar pe, ghar par, ghar mein, chahiye, chaiye, chahie, chaahiye, "
    "saman, samaan, rahunga, rahungi, rahega, rahegi, rahenge, rhunga, rhungi, rahoonga, "
    "milunga, milungi, milega, milegi, milenge, wapas aana, wapas aao, "
    "wapas aa, wapas aa jao, dobara, dubara, phir se, fir se, hoon ghar, dilwa, dilwa do, "
    "deliver kar, deliver karo, deliver karna, deliver kar do, delivery kar do, "
    "delivery karo, delivery kar dena, delivery karna, delivery de do, dedo, dedena, de dena, "
    "de do, de dijiye, de jana, de jao, de jaiye",
    _VAGUE: "unko, unhe, usko, ek aur, batao, batana, bata do, "
    "chhutti, daftar, rehne do, jaldi, jldi, turant, foran, deri, der se, baad, baad mein, "
    "baad me, bad me, ruko, "
    "rukiye, ruk jao, thoda, thodi, thodi der, busy, vyast, bahar, gaon, badal do din, "
    "badalna hai, samay badal, time badal, time badal do, din badal do, badlo, doosra din, "
    "dusra din, dusre din, kisi aur din, koi aur din, aur kabhi, badme, jaldi se",
    _CALL_FIRST: "call karke aana, phone karke aana, call kar ke aana, phone kar ke aana, "
    "call karke aao, phone karke aao, call krke aana, phone krke aana, call karke aaiye, "
    "phone karke aaiye, call karke aaiyega, phone karke aaiyega, pehle call karo, "
    "pehle phone karo, pehle call karna, pehle phone karna, pehle call kar lena, "
    "pehle phone kar lena",
    _BEFORE: "aane se pehle, ane se pehle, aane se phle, aane se pahle, ane se pahle, "
    "aane ke pehle, aane k pehle, ane se phle, aane se pehele, delivery se pehle, "
    "delivery se pahle, pahunchne se pehle, pahuchne se pehle, nikalne se pehle",
    _VAGUE + _FILLER: "pehle, pahle, phle, pehele, se pehle, se pahle",
    _CALL: "call kar, call karna, call karo, phone kar, phone karna, phone karo, call kar lena, "
    "phone kar lena, call kar dena, phone kar dena, call kar do, phone kar do, call karein, "
    "phone karein, call kijiye, phone kijiye, call karke, phone karke, call krna, phone krna, "
    "call lagana, phone lagana, fon, call kariye, phone kariye, call kar dijiye, "
    "phone kar dijiye, call kijiyega, phone kijiyega",
    _KIN: "maa, biwi, patni, pati, beta ghar, beti, behen, behan, gharwale, ghar wale, "
    "ghar walo, gharwalo, ghar walon, parivar, parivaar, mata ji, mataji, pitaji, pita ji, "
    "dada, dadi, nana, nani, chacha, chachi, mausi, bhabhi, mera bhai, mere bhai, mera beta, "
    "mere bete, meri behen, saas, sasur, mummy ji, papa ji, dada ji, dadi ji",
    _VOCATIVE: "bhaiya, bhaiyya, bhaiyaa, bhayya, bhaisaab, bhai saab, bhai sahab, didi, beta, "
    "bhaijaan, bhai ji, mummi",
    _one(Kind.TO): "ko",
    _WILL_TAKE: "le lega, le legi, le lenge, le lengi, lelega, lelegi, lelenge, lelengi, lega, "
    "legi, "
    "lenge, lengi, receive kar lega, receive kar legi, receive kar lenge, "
    "receive karega, receive karegi, receive karenge, le lenge ji, rakh lega, rakh legi, "
    "rakh lenge, rakh lengi, collect kar lega, collect kar legi, collect kar lenge",
    _GIVE: "de dena, de do, dedo, dedena, de dijiye, de dein, de dijiyega, de sakte, pakda dena, "
    "thama dena, de jana, de jaiye, de jao",
    _THANKS: "shukriya, dhanyavaad, dhanyavad, dhanyawad, dhanyawaad, dhanywad, shukriyaa",
    _ABUSE: "bakwas, bakwaas, pagal, paagal, bewakoof, bevkoof, bewkoof, bewaqoof, gadha, gadhe, "
    "gadhon, ullu, nalayak, nikamma, nikamme, kamina, kamine, harami, saala, saale, chutiya, "
    "chutiye, murkh, pagal ho kya, pagal ho, pagal hai kya, dimag kharab, dimaag kharab, "
    "call karna band karo, phone karna band karo, call band karo, phone band karo, "
    "time waste, time barbad, baar baar message, bar bar message, baar baar msg, bar bar msg, "
    "baar baar messages, bar baar message, baar baar call, bar bar call, bakwas band karo, "
    "pareshan mat karo, tang mat karo, chup, chup raho, ghatiya, bekar, bekaar",
    _ADDRESS: "pata, patta",
    _FILLER + _VAGUE: "pata nahi, pata nahin, pata nhi",
    _WRONG: "galat, glt, sahi nahi, sahi nahi hai, theek nahi, theek nahi hai, thik nahi, "
    "thik nahi hai, sahi nhi, theek nhi, galat hai, sahi nhi hai, thik nhi",
    _CHANGE: "naya, nayi, naye, badal, badal do, badlo pata, badalna, badal gaya, badal gya, "
    "badla, badla hai, badal dijiye, shift ho gaya, shift ho gaye, shift, change karna, "
    "change karo, change kar do, change ho gaya, change karna hai, dusra, doosra, dusre, doosre, "
    "update kar do, update karo, update karna",
    _MOVED: "naya ghar, naye ghar, ghar badal, ghar shift, purana address, purane address",
    _HUMAN: "insaan se baat, insan se baat, kisi se baat, kisi se baat karao, baat karao, "
    "baat karwao, baat karwa do, baat kara do, baat karni hai, baat karna hai, "
    "baat karna chahta, baat karna chahti, agent se baat, manager se baat, baat karaiye, "
    "baat karwaiye, aadmi se baat, kisi insaan, baat krni hai, baat krna hai, kisi aadmi se baat, "
    "kisi insaan se baat, kisi se baat karni hai, customer care se baat",
    _RETURN: "delivery band karo, delivery band kar do, delivery rok do, delivery roko, "
    "wapas kar do, wapas karo, wapas karna, wapas karna hai, wapas le jao, wapas le lo, "
    "wapas bhej do, wapas bhejo, wapis kar do, wapis karo, wapis karna hai, wapis le jao, "
    "wapis bhej do, wapis bhejo, wapas kar dijiye, wapas kardo, wapas bhej dijiye, wapas krdo, "
    "vapas kar do, vapas karo, vapas le jao, vapas bhej do, wapas, wapis, vapas, lauta do, "
    "loutado, order nahi kiya, order nhi kiya, order nahin kiya, order kiya hi nahi, "
    "order hi nahi kiya, order nahi kiya tha, order nahi diya, mangwaya nahi, nahi mangwaya, "
    "nahi mangaya, mangaya nahi, order nahi, order nhi, zaroorat nahi, jarurat nahi, "
    "zarurat nahi, jarurat nhi, nahi lena, nahi lena hai, nhi lena",
    (*_NAHI, *_RETURN): "nahi chahiye, nahin chahiye, nhi chahiye, nai chahiye, nahi chaiye, "
    "nhi chaiye, nahi chahie, nahi chahye, nahi chahiye mujhe, nahi chahiye ab, nahi chaahiye",
    _PAY_ONLINE: "online pay kar, online paisa, online paise, online bhugtan, online kar dunga, "
    "online kar dungi, online de dunga, online payment karna, online payment kar",
    _PAY: "paise, paisa, bhugtan",
    _DISCOUNT: "paise kam, paisa kam, kam paise, kam karo, kam kar do, price kam, rate kam, "
    "daam kam, kuch kam, paise wapas, paisa wapas, paise wapis, paise vapas, chhoot, "
    "paise kam karo, sasta, sasta karo, thoda kam",
    _DATE_WORD: "tarikh, tareekh, tarik, tarekh, tareek, tarikh ko, tareekh ko",
    _DAYS: "din, dino, dinon",
    _WEEKS: "hafte, hafta, hafton",
    _LATER: "baad, bad, ke baad, k baad, mein, me, ke andar",
    _OCLOCK: "baje, bje, bajhe, bajey, baj, baje ke baad, bje ke bad, baje ke bad, baje se",
}

_HINDI: Phrases = {
    _day(0): "आज, आज ही",
    _day(1): "कल, कल ही",
    _day(2): "परसों, परसो, परसों ही",
    (*_day(0), *_EVENING): "आज रात, आज रात को",
    _BEYOND: "अगले हफ्ते, अगले सप्ताह, अगले महीने, अगला हफ्ता, अगले हफ्ते में, एक हफ्ते बाद, हफ्ते बाद",
    _weekday(0): "सोमवार, सोम",
    _weekday(1): "मंगलवार, मंगल",
    _weekday(2): "बुधवार, बुध",
    _weekday(3): "गुरुवार, गुरूवार, बृहस्पतिवार, वीरवार, बृहस्पति",
    _weekday(4): "शुक्रवार, शुक्र, जुमा",
    _weekday(5): "शनिवार, शनि, शनिचर",
    _weekday(6): "रविवार, इतवार, संडे",
    _month(1): "जनवरी",
    _month(2): "फरवरी",
    _month(3): "मार्च",
    _month(4): "अप्रैल",
    _month(5): "मई",
    _month(6): "जून",
    _month(7): "जुलाई",
    _month(8): "अगस्त",
    _month(9): "सितंबर, सितम्बर",
    _month(10): "अक्टूबर, अक्तूबर",
    _month(11): "नवंबर, नवम्बर",
    _month(12): "दिसंबर, दिसम्बर",
    _MORNING: "सुबह, सवेरे, सुबह सुबह, सुबह सवेरे, मॉर्निंग, प्रातः",
    _AFTERNOON: "दोपहर, दुपहर",
    _EVENING: "शाम, सायं, सायंकाल, रात, इवनिंग",
    _YES: "हाँ, हा, जी हाँ, हाँ जी, हांजी, सही, सही है, ठीक, ठीक है, ओके, बिल्कुल, बिलकुल, पक्का, "
    "ठीक रहेगा, सही रहेगा, ठीक रहेगी, चलेगा, मंजूर है, जरूर, यस, कन्फर्म, अवश्य",
    _AGREE: "जी, कर दो, कर दीजिए, कर दें, कर दीजिये, रख दो, रख दीजिए, कर देना, हो जाएगा",
    _NAHI: "नहीं, नही, मत, नहिं, नो, नहीं नहीं",
    _one(Kind.NA): "ना, न",
    _one(Kind.SWAP_BEFORE): "की जगह, के बजाय, के बदले",
    _one(Kind.FIX): "बल्कि, असल में",
    _OR: "या, या फिर, अथवा",
    _AND: "और, तथा, फिर, क्योंकि, इसलिए, तब",
    _BUT: "लेकिन, मगर, किंतु, परंतु",
    _one(Kind.PAR): "पर",
    _PAST: "आया, आयी, आई, आए, आये, था, थी, थे, गया, गई, गयी, गए, गये, किया, मिला, मिली, मिले, "
    "हुआ, हुई, हुए, दिया, लिया, पहुंचा",
    _QUESTION: "क्या, क्यों, क्यूं, कब, कैसे, कैसा, कौन, कहां, कितना, कितने, कितनी, कौनसा, किस, किसने, किधर",
    _IF: "अगर, यदि, वरना, नहीं तो, शायद, जब, जब तक",
    _FILLER: "मैंने, बार बार, पाएगा, पाएगी, पाऊंगा, पाऊंगी, पाएंगे, देने, कराइए, इतने, "
    "है, हैं, हो, हूं, का, की, के, से, में, मैं, मुझे, मुझको, मेरा, मेरी, मेरे, हम, "
    "हमें, हमारा, हमारे, हमारी, आप, आपका, आपके, आपको, आपकी, तुम, यह, ये, वह, वो, इस, उस, तो, ही, "
    "भी, लो, ले, लेना, लीजिए, करो, कर, करना, करें, करे, करके, कीजिए, कीजिये, कीजिएगा, दे, दो, "
    "देना, दें, दीजिए, दीजिएगा, दीजिये, जाना, जाओ, जाए, जाएं, जाइए, जाइएगा, जाइये, सकते, सकता, "
    "सकती, रहे, रहा, रही, होगा, होगी, होंगे, चाहता, चाहती, चाहते, वाला, वाले, वाली, तक, दिन, समय, "
    "टाइम, एक, बार, सिर्फ, बस, अभी, अब, यार, साहब, नमस्ते, नमस्कार, अच्छा, कृपया, "
    "प्लीज, कोई बात नहीं, कोई दिक्कत नहीं, कोई, किसी, कुछ, कभी, कभी भी, लगभग, करीब, आसपास, दोनों, "
    "सब, लोग, वही, यही, यहां, वहां, अगले, ने, सर, मैडम, हेलो, हैलो, शुभ प्रभात, सुप्रभात, जरा, "
    "बोला, बताया, कहा, अपना, अपने, अपनी, इसे, लिए, घर वाले सब",
    _MOVE: "आना, आओ, आइए, आइये, आइएगा, आ, आ जाओ, आ जाना, आ जाइए, आ जाइएगा, आजाओ, आएगा, आएंगे, "
    "आओगे, आएं, आयें, आते, आ सकते, आ जाएं, भेज, भेजो, भेजना, भेजिए, भेजिएगा, भेजें, भेज दो, "
    "भेज दीजिए, भेज दें, भेज देना, भिजवा, भिजवा दो, भिजवा दीजिए, लाओ, लाना, लाइए, ले आना, "
    "ले आओ, ले आइए, लेकर आना, लेकर आएं, पहुंचा दो, पहुंचा दीजिए, पहुंचाना, पहुंचाओ, घर, घर पर, "
    "ऑफिस, दफ्तर, चाहिए, चाहिये, सामान, रहूंगा, रहूंगी, रहेगा, रहेगी, रहेंगे, मिलूंगा, मिलूंगी, "
    "मिलेगा, दोबारा, दुबारा, फिर से, वापस आना, वापस आओ, वापस आ, डिलीवरी, डिलिवरी, डिलीवर, "
    "डिलेवरी, पार्सल, ऑर्डर, आर्डर, कूरियर, कुरियर, पैकेट, दे देना, दे दो, दे दीजिए, दे जाना, "
    "दे जाओ",
    _VAGUE: "उन्हें, उनको, उसे, एक और, बताओ, बताइए, "
    "जल्दी, तुरंत, देर, देर से, बाद, बाद में, रुको, रुकिए, थोड़ा, थोड़ी, थोड़ी देर, बाहर, "
    "व्यस्त, दूसरा दिन, दूसरे दिन, किसी और दिन, पहले, से पहले, समय बदल, समय बदलो, दिन बदलो, गांव",
    _CALL_FIRST: "कॉल करके आना, फोन करके आना, कॉल करके आइए, फोन करके आइए, कॉल करके आएं, "
    "फोन करके आएं, पहले कॉल करना, पहले फोन करना, पहले कॉल करें, पहले फोन करें, कॉल करके आइएगा, "
    "फोन करके आइएगा, पहले कॉल, पहले फोन",
    _BEFORE: "आने से पहले, आने के पहले, डिलीवरी से पहले, पहुंचने से पहले",
    _CALL: "कॉल, फोन, काल, कॉल कर, फोन कर, कॉल करना, फोन करना, कॉल करें, फोन करें, कॉल कर लेना, "
    "फोन कर लेना, कॉल कर देना, फोन कर देना, कॉल कीजिए, फोन कीजिए, कॉल करो, फोन करो",
    _KIN: "मम्मी, पापा, मां, माता, पिता, माताजी, पिताजी, पत्नी, पति, बेटी, बहन, परिवार, घरवाले, "
    "घर वाले, घरवालों, घर वालों, दादा, दादी, नाना, नानी, चाचा, चाची, भाभी, बीवी, मेरा भाई, "
    "मेरे भाई, मेरा बेटा, फैमिली, सास, ससुर",
    _VOCATIVE: "भैया, भाई, दीदी, बेटा, भाई साहब, अंकल, आंटी",
    _WILL_TAKE: "ले लेगा, ले लेगी, ले लेंगे, ले लेंगी, लेगा, लेगी, लेंगे, लेंगी, रख लेंगे, "
    "रख लेगा, "
    "रख लेगी, रिसीव कर लेंगे, रिसीव कर लेगा, रिसीव कर लेगी",
    _THANKS: "धन्यवाद, शुक्रिया, थैंक्स, थैंक यू, थैंक्यू, आभार",
    _ABUSE: "मूर्ख, बेवकूफ, बेवकूफों, बकवास, पागल, गधा, गधे, नालायक, निकम्मे, निकम्मा, कमीना, "
    "कमीने, हरामी, साला, साले, उल्लू, बार बार मैसेज, बार बार संदेश, समय बर्बाद, टाइम वेस्ट, "
    "परेशान मत करो, घटिया, बेकार, पागल हो क्या, दिमाग खराब, चुप, बार बार कॉल",
    _ADDRESS: "पता, एड्रेस, पते, अड्रेस, लोकेशन, पिनकोड, पिन कोड",
    _FILLER + _VAGUE: "पता नहीं, पता नही",
    _WRONG: "गलत, गलत है, सही नहीं, सही नहीं है, ठीक नहीं, ठीक नहीं है",
    _CHANGE: "नया, नई, नये, नए, बदल, बदलना, बदलो, बदल दो, बदल गया, बदला, बदल दीजिए, बदलें, "
    "बदलना है, चेंज, दूसरा, दूसरे, अपडेट",
    _AGENT: "एजेंट, मैनेजर",
    _HUMAN: "इंसान से बात, किसी से बात, बात कराओ, बात करवाओ, बात करनी है, बात करना है, "
    "कस्टमर केयर, एजेंट से बात, बात करवा दो, बात करा दो, बात कराइए, बात करवाइए, "
    "किसी इंसान से बात, आदमी से बात, बात करना चाहता, बात करना चाहती, किसी व्यक्ति से बात",
    _RETURN: "रद्द, कैंसिल, कैंसल, रद्द कर दो, रद्द कर दीजिए, कैंसिल कर दो, कैंसिल कर दीजिए, वापस, "
    "वापिस, रिटर्न, ऑर्डर नहीं किया, आर्डर नहीं किया, ऑर्डर ही नहीं किया, नहीं मंगाया, "
    "नहीं मंगवाया, जरूरत नहीं, नहीं लेना, वापस ले जाओ, वापस कर दो, वापस भेज दो, "
    "वापस ले जाइए, वापस कर दीजिए, वापस भेज दीजिए",
    (*_NAHI, *_RETURN): "नहीं चाहिए, नही चाहिए, नहीं चाहिये, नही चाहिये",
    _PAY_ONLINE: "यूपीआई, जीपे, गूगल पे, फोनपे, पेटीएम, प्रीपेड, ऑनलाइन पेमेंट, ऑनलाइन भुगतान, "
    "ऑनलाइन पे, पेमेंट लिंक, ऑनलाइन पैसे",
    _PAY: "पेमेंट, भुगतान, पैसे, पैसा",
    _ONLINE: "ऑनलाइन",
    _DISCOUNT: "छूट, डिस्काउंट, रिफंड, कैशबैक, ऑफर, पैसे कम, कम करो, पैसे वापस, दाम कम, "
    "कम कर दो, फ्री डिलीवरी, मुफ्त डिलीवरी, पैसे कम करो",
    _DATE_WORD: "तारीख, तारीख को",
    _DAYS: "दिन, दिनों",
    _WEEKS: "हफ्ते, हफ्ता, सप्ताह",
    _LATER: "बाद, के बाद, में",
    _one(Kind.TO): "को",
    _GIVE: "दे देना, दे दो, दे दीजिए, दे दें, दे दीजिएगा, दे सकते",
    _OCLOCK: "बजे, बजे के बाद, बजे तक, बजे से",
}

_ROMAN_TAMIL: Phrases = {
    _day(0): "inniku, innaiku, innikku, innaikku, inru, indru, inniki, innike, inaiku, "
    "innikke, inniku ye",
    _day(1): "naalai, nalai, naalaiku, nalaiku, naalaikku, nalaikku, naalaikki, nalaiki, naalaiki, "
    "naliku, naalaike, nalaikke, naalikku, nalikku, naalaiyum",
    _day(2): "naalai marunaal, nalai marunal, naalaiku marunaal, naalaikku marunaal, "
    "nalaiku marunal, nalaikku marunal, naalai maru naal, nalai maru nal, naalanaiku, "
    "nalanaiku, naalanaikku, nalla naiku, naalannaikku, naalanniku, marunaal, marunal",
    (*_day(0), *_EVENING): "inniku night, iniki night",
    _BEYOND: "adutha vaaram, adutha varam, aduthavaaram, aduththa vaaram, adutha week, "
    "adutha maasam, adutha matham",
    _weekday(0): "thingal, thingalkizhamai, thingal kizhamai, thingatkizhamai",
    _weekday(1): "sevvai, sevvaikizhamai, sevvai kizhamai, chevvai",
    _weekday(2): "budhan, pudhan, budhankizhamai, pudhankizhamai, pudhan kizhamai, budhan kizhamai",
    _weekday(3): "viyazhan, vyazhan, viyalan, viyazhakizhamai, viyazhan kizhamai",
    _weekday(4): "velli, vellikizhamai, velli kizhamai, vellikilamai, velli kilamai",
    _weekday(5): "sani, sanikizhamai, sani kizhamai, sanikilamai, sani kilamai",
    _weekday(6): "nyayiru, gnayiru, nayiru, nyayitrukizhamai, nyayitru kizhamai, njayiru",
    _MORNING: "kaalai, kalai, kaalaila, kalaila, kaalaiyil, kalaiyil, kaalayil, kaalaile, "
    "kaathala, kathala, kaalaiyila, kalaiyila",
    _AFTERNOON: "madhiyam, mathiyam, madiyam, mathiyanam, madhyanam, madhiyanam, mathyanam, "
    "madhiyamum, matiyam, maththiyanam, mathiyaanam",
    _EVENING: "maalai, malai, maalaila, malaila, maalaiyil, malaiyil, sayangalam, saayangalam, "
    "sayangaalam, saayangaalam, sayanthram, saayandhram, saayanthram, sayandhiram, "
    "saayangalathula, iravu, raathiri, rathiri, raatri, nightu, eveningla",
    _MORNING + _FILLER: "morningla",
    _YES: "seri, sari, serii, seringa, saringa, seri seri, aama, aamaa, aamam, aam, ama, amaam, "
    "aamanga, amanga, okva seri, ok seri, seri pa, seri da, sariyana, sariyaa irukku, "
    "seriya irukku, sari dhan, seri than, seri dhan",
    _AGREE: "pannunga, pannidunga, pannirunga, seiyunga, senjidunga",
    _NAHI: "illa, illai, ille, illainga, illanga, venda, vendam, vendaam, venam, venaam, "
    "vendanga, vendaanga, venanga, mudiyathu, mudiyadhu, mudiyaathu, mudiyadu, vara venda, "
    "vara vendam, varaadheenga, varadhinga, varathinga, varatheenga, kidaiyathu, illaye, "
    "irukka maatom, irukka matten, irukka maatten, irukka matom, iruka maten",
    _one(Kind.SWAP_BEFORE): "ku badhila, badhila, ku bathila, bathila",
    _OR: "illana, illaina, allathu, alladhu, illenna",
    _AND: "apparam, aprom, appuram, athanala, adhanala, athunala, yenna",
    _BUT: "aanaa, anaal, aanaal",
    _PAST: "varave illa, varave illai, netru, nethu, nethiku, nethikku, neththu, varala, "
    "varalai, varavillai, varale, "
    "varalaye, varlaye, varla, vandhar, vandhanga, vanthanga, vandhaanga, vandhuchu, vandhachu, "
    "vanthuchu, irundhen, irunthen, irundhom, pannala, pannalai, kidaikala, kidaikkala, "
    "kedaikala, kedaikkala",
    _QUESTION: "enna, yen, yaen, eppo, epo, eppozhudhu, eppadi, epdi, yaar, yaru, yaaru, enga, "
    "engey, evlo, evvalavu, eththanai, entha, endha",
    _IF: "irundha, iruntha, irundhaal, irunthal, vandha, vantha, vandhaal",
    _FILLER: "yaarum, yarum, indha, intha, mela, ku mela, romba, pannalama, pannalaama, naan, "
    "nan, en, enakku, enaku, ennoda, enga veetla, unga, neenga, ninga, ungal, "
    "ungaluku, ungalukku, avanga, avar, ku, kku, la, le, il, dhan, than, thaan, daan, um, "
    "oru, nga, da, dei, pa, ya, vanakkam, vanakam, dhayavu seidhu, thayavu seithu, "
    "thayavu seidhu, neram, nerathula, neratula, konjam, pola, mattum, ippo, ipo, ellam, "
    "ellaam, inga, anga, adhu, athu, idhu, ithu, adha, atha, akka, thambi, paravalla, "
    "paravaillai, kaalai vanakkam, kalai vanakkam, prachanai illa, prachana illa, kaga, "
    "vandhu, vanthu, eppavum, eppo venaalum, yaaravadhu, yaravathu, nalla, venum, vendum, "
    "mudiyum, mudiyuma, mudinja, mudincha, aagum, irukku, iruku, iruka, irukka",
    _MOVE: "vaanga, vanga, vaango, vango, varunga, vaarunga, varungal, vaa, vaarungal, varalam, "
    "varalaam, varalama, varalaama, varuveenga, varuvinga, varuvingala, varuveengala, varavum, "
    "vara, anuppunga, anupunga, anupu, anuppu, anuppungal, anuppuveenga, kondu, kondu vaanga, "
    "kondu vanga, konduvaanga, konduvanga, eduthutu vaanga, eduthutu vanga, eduthuttu vaanga, "
    "kuduthudunga, kodunga, kudunga, kudu, kodukkavum, tharunga, thaanga, thanga, "
    "veedu, veetla, veettula, veetula, veetuku, veettukku, veetukku, veettil, veetil, "
    "irupen, iruppen, irupom, iruppom, iruken, irukken, irukkom, irukom, iruppaanga, "
    "irupanga, irukkanga, irukanga, delivery pannunga, deliver pannunga, delivery panna, "
    "deliver panna, delivery pannidunga, thirumba vaanga, thirumba vanga, marubadiyum, thirumba",
    _VAGUE: "seekiram, sikiram, seekram, sekiram, late ah, udane, velila, veliya, velaiya, "
    "vera naal, vera nal, apram, munnadi, munadi, mathunga, maathunga, time mathunga, oorla",
    _CALL_FIRST: "call pannitu vaanga, call pannitu vanga, phone pannitu vaanga, "
    "phone pannitu vanga, call panni vaanga, phone panni vaanga, call pannittu vaanga, "
    "phone pannittu vaanga, call pannittu vanga, call panitu vanga",
    _BEFORE: "varadhuku munnadi, varathuku munnadi, varathukku munnadi, varadhukku munnadi, "
    "varuvatharku mun, varrathuku munnadi, varradhuku munnadi, vara munnadi, "
    "varathuku munadi, varadhuku munadi, varrathukku munnadi",
    _CALL: "call pannunga, phone pannunga, call pannu, phone pannu, call pannidunga, "
    "phone pannidunga, koopidunga, call panunga",
    _KIN: "manaivi, veetukaarar, kanavar, thangachi, thangai, veetla irukuravanga, kudumbam, "
    "en thambi, en anna, en amma, en appa, en akka, enga amma, enga appa, enga veetla iruka, "
    "paati, thatha, ponnu, paiyan",
    _one(Kind.KIN_TO): "ammakitta, appakitta, amma kitta, appa kitta, annakitta, anna kitta, "
    "thambikitta, thambi kitta, akkakitta, akka kitta, wife kitta, husband kitta, "
    "veetla irukuravanga kitta, family kitta, brother kitta, sister kitta, mother kitta, "
    "father kitta, veetukaaranga kitta",
    _WILL_TAKE: "vaangikuvanga, vangikuvanga, vaangipanga, vangipanga, vaangikuvaanga, "
    "vaangippaanga, "
    "vaangikuvan, vaangikuva, vangikuvan, vangikuvar, vaangikuvaar, vaangiduvanga, "
    "vangiduvanga, vaangippar, eduthupanga, eduthukuvanga, vaangikkuvaanga, vangikkuvanga",
    _GIVE: "kuduthudunga, kodunga, kudunga, kudu, kodukkavum, kuduthurunga, koduthudunga, "
    "koduthurunga, kudunga avanga",
    _THANKS: "nandri, nanri, romba nandri, romba thanks, mikka nandri",
    _ABUSE: "muttal, muttaal, muttalgal, muttaalgal, loosu, loose ah, paithiyam, paithiyama, "
    "paithiyakaran, waste fellow, waste fellows, arivu illaya, ariviliya, arivillaya, "
    "summa summa message, summa summa msg, thiruppi thiruppi message, poda, nonsense fellow",
    _ADDRESS: "mugavari, mukavari, vilasam",
    _WRONG: "thappu, thavaru, thappa irukku, thapa iruku, sariyilla, seri illa, sari illa, "
    "sari illai, seriya illa, thavarana, thappana",
    _CHANGE: "maathanum, mathanum, maatha, maatra, puthu, pudhu, pudhiya, maariduchu, maarudhu, "
    "maarirukku, maththanum, change pannanum, change pannunga, maaththanum, maathidunga",
    _HUMAN: "yaarkittayavadhu pesanum, yaaravadhu kitta pesanum, pesanum, pesa vendum, "
    "pesa mudiyuma, manushan kitta, aalu kitta pesanum, agent kitta pesanum, "
    "manager kitta pesanum, manithan kitta, oru aal kitta pesanum, yaar kittayavathu pesanum",
    _RETURN: "order venda, order vendam, order vendaam, parcel venda, parcel vendam, "
    "delivery venda, delivery vendam, cancel pannunga, cancel pannidunga, cancel panidunga, "
    "return pannunga, return pannidunga, thiruppi anuppunga, thiruppi edunga, order pannala, "
    "order pannalai, order pannave illa, order panave illa, order pannavillai, "
    "enakku venda, enakku vendam, enaku venda, enaku vendam, idhu venda, ithu vendam, ithu venda, "
    "cancel pannanum, return pannanum",
    _PAY_ONLINE: "online la pay, onlinela pay, online la panam, online payment pannalama",
    _PAY: "panam, kaasu, kasu",
    _DISCOUNT: "thallupadi, kammi pannunga, vilai kammi, kammi panna, kammi pannu, kaasu kammi, "
    "panam thirumba, kaasu thirumba, rate kammi",
    _DATE_WORD: "theethi, thethi, thedhi, theedhi, am theethi, aam theethi, am thethi, "
    "aam thethi, aam thedhi, am thedhi",
    _DAYS: "naal, nal",
    _WEEKS: "vaaram, varam",
    _LATER: "kazhichu, kazhithu, kalichu, kazhichi, aprom, apuram, appuram, kalithu, piragu, la",
    _OCLOCK: "mani, maniku, manikku, manikulla, manikkulla, mani ku",
}

_TAMIL: Phrases = {
    _day(0): "இன்று, இன்னைக்கு, இன்னிக்கு, இன்றே, இன்றைக்கு, இன்னைக்கே, இன்னிக்கே, இன்றைய",
    _day(1): "நாளை, நாளைக்கு, நாளைய, நாளைக்கே, நாளையே, நாளைக்கும்",
    _day(2): "நாளை மறுநாள், நாளைக்கு மறுநாள், நாளன்னைக்கு, நாளன்னிக்கு, நாளை மறுதினம், மறுநாள், "
    "நாளைக்கழித்து, நாளை மறு நாள், நாளான்னைக்கு, நாளை மறுநாளைக்கு, நாளை கழித்து",
    (*_day(0), *_EVENING): "இன்றிரவு",
    _BEYOND: "அடுத்த வாரம், அடுத்தவாரம், அடுத்த மாதம், அடுத்த வாரத்தில்",
    _weekday(0): "திங்கள், திங்கட்கிழமை, திங்கள்கிழமை, திங்கள் கிழமை, திங்கட் கிழமை, திங்களன்று, திங்கக்கிழமை",
    _weekday(1): "செவ்வாய், செவ்வாய்க்கிழமை, செவ்வாய் கிழமை, செவ்வாய்கிழமை, செவ்வாயன்று, செவ்வாய்க் கிழமை",
    _weekday(2): "புதன், புதன்கிழமை, புதன் கிழமை, புதனன்று, புதன்கிழமைக்கு",
    _weekday(3): "வியாழன், வியாழக்கிழமை, வியாழன் கிழமை, வியாழக் கிழமை, வியாழனன்று, வியாழன்கிழமை",
    _weekday(4): "வெள்ளி, வெள்ளிக்கிழமை, வெள்ளி கிழமை, வெள்ளிக் கிழமை, வெள்ளிகிழமை, வெள்ளியன்று",
    _weekday(5): "சனி, சனிக்கிழமை, சனி கிழமை, சனிக் கிழமை, சனிகிழமை, சனியன்று",
    _weekday(6): "ஞாயிறு, ஞாயிற்றுக்கிழமை, ஞாயிறு கிழமை, ஞாயிற்றுக் கிழமை, ஞாயிறன்று, சண்டே",
    _month(1): "ஜனவரி",
    _month(2): "பிப்ரவரி",
    _month(3): "மார்ச்",
    _month(4): "ஏப்ரல்",
    _month(5): "மே",
    _month(6): "ஜூன்",
    _month(7): "ஜூலை",
    _month(8): "ஆகஸ்ட்",
    _month(9): "செப்டம்பர்",
    _month(10): "அக்டோபர்",
    _month(11): "நவம்பர்",
    _month(12): "டிசம்பர்",
    _MORNING: "காலை, காலையில், காலைல, காலையிலே, காலையிலேயே, காத்தால",
    _AFTERNOON: "மதியம், மதியத்தில், மத்தியானம், பிற்பகல், நண்பகல், மதியத்துக்கு, மத்தியம், பகல்",
    _EVENING: "மாலை, மாலையில், மாலைல, மாலைக்கு, சாயங்காலம், சாயந்திரம், சாயந்தரம், இரவு, இரவில், "
    "ராத்திரி, சாயங்காலத்தில், மாலைநேரம், நைட்",
    _YES: "ஆம், ஆமா, ஆமாம், ஆமாங்க, சரி, சரிங்க, சரியா இருக்கு, சரியாக இருக்கிறது, சரிதான், "
    "சரி தான், ஓகே, ஓக்கே, ஓகேங்க, நிச்சயமாக, கண்டிப்பாக, கண்டிப்பா, சரியானது, யெஸ், எஸ்",
    _AGREE: "பண்ணுங்க, பண்ணிடுங்க, செய்யுங்கள், செய்யுங்க, செய்யவும், பண்ணுங்கள்",
    _NAHI: "இல்லை, இல்ல, வேண்டாம், வேணாம், வேண்டாங்க, இல்லைங்க, இல்லீங்க, முடியாது, வர வேண்டாம், "
    "வராதீங்க, வராதீர்கள், இருக்க மாட்டேன், இருக்க மாட்டோம், இருக்கமாட்டேன், இருக்கமாட்டோம், "
    "வரவேண்டாம், வேணாங்க",
    _one(Kind.SWAP_BEFORE): "பதிலாக, பதிலா, க்கு பதில், பதில்",
    _OR: "அல்லது, இல்லைன்னா, இல்லனா, இல்லையென்றால்",
    _AND: "மற்றும், அப்புறம், ஏனெனில், அதனால்",
    _BUT: "ஆனால், ஆனா",
    _PAST: "நேற்று, நேத்து, நேத்திக்கு, வரவில்லை, வரலை, வரல, வந்தார், வந்தார்கள், வந்தாங்க, "
    "வந்தது, வந்துச்சு, இருந்தேன், இருந்தோம், வரவே இல்லை, செய்யவில்லை, பண்ணல, பண்ணலை, "
    "கிடைக்கவில்லை, கிடைக்கல, அழைக்கவில்லை, போனது, வந்தீங்க, வந்தீர்கள்",
    _QUESTION: "என்ன, ஏன், எப்போ, எப்போது, எப்படி, யார், எங்கே, எங்க, எவ்வளவு, எத்தனை, எந்த, எப்ப, யாரு",
    _IF: "இருந்தால், இருந்தா, வந்தால், வந்தா, ஒருவேளை, முடிந்தால்",
    _FILLER: "யாரும், மேல், மேல, ரொம்ப, கட்டணும், செலுத்தலாமா, பண்ணலாமா, செய்யலாமா, நான், என், "
    "எனக்கு, என்னோட, என்னுடைய, எங்கள், எங்க வீட்டு, நீங்கள், நீங்க, உங்கள், "
    "உங்களுக்கு, அவர், அவர்கள், அவங்க, ஒரு, தான், மட்டும், வணக்கம், தயவு செய்து, தயவுசெய்து, "
    "ப்ளீஸ், பிளீஸ், சார், மேடம், நேரம், நேரத்தில், நேரத்துல, கொஞ்சம், இப்போ, இப்போது, எல்லாம், "
    "இங்கே, அங்கே, அது, இது, அதை, இதை, இந்த, அந்த, அண்ணா, அக்கா, தம்பி, பரவாயில்லை, "
    "காலை வணக்கம், மாலை வணக்கம், எப்போதும், எப்ப வேணும்னாலும், எப்போது வேண்டுமானாலும், "
    "வேண்டும், வேணும், முடியும், முடியுமா, இருக்கு, இருக்கிறது, இருக்கும், பா, ங்க, போல, வந்து, "
    "அன்று, என்று, உள்ள, க்கு, ஹலோ, ஹாய், பிரச்சனை இல்லை, பிரச்சினை இல்லை, குள்ள, யாராவது",
    _MOVE: "வாங்க, வாருங்கள், வாருங்க, வரவும், வரலாம், வரலாமா, வருவீங்களா, வருவீர்களா, வருவீங்க, "
    "வர, வா, வரணும், வர வேண்டும், வர முடியுமா, அனுப்புங்க, அனுப்புங்கள், அனுப்பவும், அனுப்பு, "
    "அனுப்பி, அனுப்ப, அனுப்பிடுங்க, கொண்டு, கொண்டு வாங்க, கொண்டு வாருங்கள், கொண்டு வரவும், "
    "கொண்டுவாங்க, எடுத்துட்டு வாங்க, டெலிவரி, டெலிவரி செய்யுங்கள், டெலிவரி பண்ணுங்க, "
    "டெலிவரி செய்யவும், டெலிவர், ஆர்டர், ஆர்டரை, பார்சல், பார்சலை, கூரியர், பொருள், வீடு, "
    "வீட்டில், வீட்டுல, வீட்ல, வீட்டுக்கு, வீட்டிற்கு, இருப்பேன், இருப்போம், இருக்கேன், "
    "இருக்கிறேன், இருக்கோம், இருப்பாங்க, இருப்பார்கள், மீண்டும், மறுபடியும், திரும்ப, "
    "தாங்க, தாருங்கள், தரவும், ஆபீஸ், கொடுக்கவும்",
    _VAGUE: "சீக்கிரம், உடனே, விரைவில், தாமதமாக, வெளியே, வெளியில், பிறகு, வேறு நாள், வேற நாள், "
    "முன்னாடி, மாத்துங்க, ஊரில், லேட்டா, நேரத்தை மாற்ற",
    _CALL_FIRST: "கால் பண்ணிட்டு வாங்க, போன் பண்ணிட்டு வாங்க, அழைத்துவிட்டு வாருங்கள், "
    "போன் செய்துவிட்டு வாருங்கள், கால் பண்ணிட்டு வரவும்",
    _BEFORE: "வருவதற்கு முன், வருவதற்கு முன்பு, வரும் முன், வர்றதுக்கு முன்னாடி, "
    "வரதுக்கு முன்னாடி, வருவதற்கு முன்னால், வரும்முன், வருவதற்கு முன்னாடி, வரும் முன்பு",
    _CALL: "கால், போன், ஃபோன், கால் பண்ணுங்க, போன் பண்ணுங்க, கால் செய்யுங்கள், போன் செய்யுங்கள், "
    "கால் செய்யவும், போன் செய்யவும், அழைக்கவும், அழையுங்கள், கூப்பிடுங்க",
    _KIN: "அம்மா, அப்பா, மனைவி, கணவர், கணவன், தங்கை, தங்கச்சி, குடும்பம், என் தம்பி, என் அண்ணா, "
    "என் அண்ணன், அண்ணன், என் அக்கா, மகன், மகள், பாட்டி, தாத்தா, வீட்டில் உள்ளவர்கள், சகோதரர், "
    "சகோதரி, வீட்டில் இருப்பவர்கள்",
    _one(Kind.KIN_TO): "அம்மாகிட்ட, அப்பாகிட்ட, அம்மா கிட்ட, அப்பா கிட்ட, அம்மாவிடம், அப்பாவிடம், "
    "மனைவியிடம், கணவரிடம், தம்பியிடம், தம்பிகிட்ட, தம்பி கிட்ட, அண்ணனிடம், அண்ணாகிட்ட, "
    "அண்ணன்கிட்ட, குடும்பத்தினரிடம், குடும்பத்திடம், வீட்டில் உள்ளவர்களிடம், அக்காவிடம், "
    "மகனிடம், மகளிடம், அக்காகிட்ட",
    _WILL_TAKE: "வாங்கிக்குவாங்க, வாங்கிப்பாங்க, வாங்கிக்கொள்வார், வாங்கிக்கொள்வார்கள், "
    "வாங்கிப்பார், "
    "வாங்கிக்குவார், பெற்றுக்கொள்வார், பெற்றுக்கொள்வார்கள், வாங்கிக் கொள்வார், "
    "வாங்கிக் கொள்வார்கள், வாங்கிடுவாங்க, வாங்குவார், வாங்குவார்கள், வாங்குவாங்க",
    _GIVE: "கொடுங்க, கொடுங்கள், கொடுத்துடுங்க, கொடுத்துவிடுங்கள், குடுங்க, குடுத்துடுங்க, கொடுத்திடுங்க, கொடு",
    _THANKS: "நன்றி, மிக்க நன்றி, ரொம்ப நன்றி, நன்றிங்க, தேங்க்ஸ்",
    _ABUSE: "முட்டாள், முட்டாள்கள், முட்டாள்களா, பைத்தியம், பைத்தியமா, லூசு, லூசா, முட்டாளே, "
    "அறிவில்லையா, அறிவு இல்லையா, சும்மா சும்மா மெசேஜ், நேரத்தை வீணாக்காதீங்க, போடா, "
    "திரும்ப திரும்ப மெசேஜ், பைத்தியக்காரன், வீண்",
    _ADDRESS: "முகவரி, முகவரியை, அட்ரஸ், விலாசம், முகவரிக்கு, பின்கோடு, அட்ரஸை, முகவரியில்",
    _WRONG: "தவறு, தவறான, தப்பு, தப்பா, தவறாக, தப்பான, சரியில்லை, சரி இல்லை, சரியாக இல்லை, "
    "சரியில்ல, சரி இல்ல, தப்பா இருக்கு",
    _CHANGE: "மாற்ற, மாற்றவும், மாற்றுங்கள், மாத்தணும், மாத்த, மாற்றம், மாறிடுச்சு, மாறிவிட்டது, "
    "புதிய, புது, மாற்றணும், மாற்ற வேண்டும், வேறு, வேற, மாறியுள்ளது",
    _AGENT: "ஏஜெண்ட், ஏஜென்ட், எஜெண்ட், மேனேஜர்",
    _HUMAN: "மனிதரிடம், மனிதருடன், யாரிடமாவது பேச, யாரிடமாவது பேசணும், பேசணும், பேச வேண்டும், "
    "பேசனும், பேச முடியுமா, கஸ்டமர் கேர், ஒருவரிடம் பேச, ஆளிடம் பேச, மனிதரிடம் பேச, "
    "மனிதரிடம் பேச வேண்டும், யார்கிட்டயாவது பேசணும், யாரிடமாவது பேச வேண்டும், வாடிக்கையாளர் சேவை",
    _RETURN: "ரத்து, ரத்து செய்யுங்கள், ரத்து செய்யவும், ரத்து பண்ணுங்க, கேன்சல், "
    "கேன்சல் பண்ணுங்க, கேன்சல் பண்ணிடுங்க, கேன்சல் செய்யுங்கள், ரிட்டர்ன், திருப்பி அனுப்பு, "
    "திருப்பி அனுப்புங்கள், திருப்பி அனுப்புங்க, திருப்பி எடுத்துக்கோங்க, ஆர்டர் செய்யவில்லை, "
    "ஆர்டர் பண்ணல, ஆர்டர் பண்ணலை, ஆர்டர் பண்ணவே இல்லை, ஆர்டர் செய்யவே இல்லை, ரத்து செய்",
    (*_NAHI, *_RETURN): "ஆர்டர் வேண்டாம், பார்சல் வேண்டாம், வேண்டாம் ஆர்டர், டெலிவரி வேண்டாம், "
    "எனக்கு வேண்டாம், இது வேண்டாம், ஆர்டர் வேணாம், பார்சல் வேணாம், எனக்கு வேணாம், இது வேணாம், "
    "பொருள் வேண்டாம், டெலிவரி வேணாம், இந்த ஆர்டர் வேண்டாம், தேவையில்லை, தேவை இல்லை",
    _PAY_ONLINE: "யூபிஐ, யுபிஐ, ஜிபே, கூகுள் பே, போன்பே, பேடிஎம், ஆன்லைன் பேமெண்ட், "
    "ஆன்லைனில் பணம், ஆன்லைனில் கட்ட, ஆன்லைன்ல பே, ப்ரீபெய்ட், ஆன்லைனில் செலுத்த",
    _PAY: "பணம், காசு, பேமெண்ட், கட்டணம்",
    _ONLINE: "ஆன்லைன், ஆன்லைனில், ஆன்லைன்ல",
    _DISCOUNT: "தள்ளுபடி, டிஸ்கவுண்ட், விலை குறை, பணம் திரும்ப, ரீஃபண்ட், ரீபண்ட், ஆஃபர், "
    "இலவச டெலிவரி, குறைத்து, விலை குறைக்க, விலையை குறைக்க, விலை குறைப்பு, கேஷ்பேக்",
    _DATE_WORD: "தேதி, ஆம் தேதி, ம் தேதி, தேதிக்கு, அன்னைக்கு, ஆம் தேதிக்கு, தேதி அன்று, ம் தேதிக்கு",
    _DAYS: "நாள், நாட்கள், நாளில், நாட்களில்",
    _WEEKS: "வாரம், வாரங்கள்",
    _LATER: "கழித்து, கழிச்சு, பிறகு, அப்புறம், களில், பின்",
    _OCLOCK: "மணி, மணிக்கு, மணிக்குள், மணிக்குள்ள, மணிக்கு மேல், மணிக்கு பிறகு, மணிக்கு மேல, மணிக்கு அப்புறம்",
}

# In the order of precedence for a word that two lists share. Script lists never collide.
_LISTS: tuple[tuple[Language | None, Phrases], ...] = (
    (None, _NEUTRAL),
    (Language.ENGLISH, _ENGLISH),
    (Language.HINGLISH, _HINGLISH),
    (Language.TAMIL, _ROMAN_TAMIL),
    (Language.HINDI, _HINDI),
    (Language.TAMIL, _TAMIL),
)

# Number words that count days: "teen din baad".
COUNTS: Mapping[str, int] = {
    word: number
    for number, words in enumerate(
        (
            "one ek एक oru ondru onnu ஒரு",
            "two do दो rendu irandu ரெண்டு இரண்டு couple",
            "three teen tin तीन moonu mundru munu மூன்று மூணு",
            "four char chaar चार naalu nalu நான்கு நாலு",
            "five paanch panch पांच anju ainthu aindhu ஐந்து அஞ்சு",
            "six chhe che छह छः aaru ஆறு",
            "seven saat सात ezhu yezhu ஏழு",
            "eight aath आठ ettu எட்டு",
            "nine nau नौ onbadhu ஒன்பது",
            "ten das दस pathu paththu பத்து",
        ),
        start=1,
    )
    for word in words.split()
}


def entries() -> Iterator[tuple[Language | None, str, Meaning]]:
    """Every phrase with its language. The first list that holds a phrase decides its meaning."""
    for language, phrases in _LISTS:
        for meaning, words in phrases.items():
            for phrase in words.split(","):
                yield language, phrase.strip(), meaning
