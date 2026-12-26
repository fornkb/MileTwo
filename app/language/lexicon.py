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
    NEAR = auto()  # "near", "ke paas": speaks of a place
    GUARD = auto()  # the security desk or the reception
    OTHER_PERSON = auto()  # a neighbour or a friend, whom no note may name
    SPOT = auto()  # "door", "shop": where a parcel could be left
    LEAVE = auto()  # "leave it", "chhod do"
    ODD = auto()  # a whole instruction that we cannot pass on: "ring the bell"
    TOPIC = auto()  # something that has nothing to do with a parcel
    PLACE_PART = auto()  # "floor": the number before it is not a date
    NUMBER = auto()
    EMOJI = auto()
    BREAK = auto()
    UNKNOWN = auto()


class Hint(Enum):
    """A finer meaning inside one kind, for the few places that need it."""

    PARCEL = auto()  # MOVE: names the parcel or the delivery itself
    SEND = auto()  # MOVE: asks for the parcel, "bhej do", "come again"
    HAVE = auto()  # MOVE and FILLER: asks for it if nothing else is named, "chahiye"
    ARRIVES = auto()  # MOVE: "aayega". With a question mark it only asks about the parcel
    CAME = auto()  # PAST: "aaya", "called"
    NOT_CAME = auto()  # PAST: the negation is part of it, "varala", "didn't come"
    THING = auto()  # UNKNOWN: "send" is not about the parcel then, "OTP bhejo"
    LET_BE = auto()  # ABUSE: "don't bother me". A time beside it is no wish
    AWAY = auto()  # VAGUE: "travelling", "office". A day beside it is one that does not suit
    WAITS = auto()  # UNKNOWN: "waiting". Adds nothing to a yes
    STATUS = auto()  # MOVE: says where the parcel is. "Ok is it out for delivery" asks something
    GREETS = auto()  # FILLER: "have a nice". The day after it is no wish
    ASIDE = auto()  # FILLER: fine beside a wish. Beside a yes, something was not understood


type Value = DayWords | Slot | Want | Hint | int | None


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


def _each(starts: str, ends: str) -> str:
    """Every start with every end, for phrases that differ only in their verb form."""
    return ", ".join(f"{a} {b}" for a in starts.split(", ") for b in ends.split(", "))


_TAMIL_DO_NOT_DO = (
    "செய்யாதீர்கள், செய்யாதீங்க, செய்யாதே, செய்யாதீர், செய்ய வேண்டாம், பண்ணாதீங்க, பண்ணாதீர்கள், "
    "பண்ணாதே, பண்ண வேண்டாம், கொடுக்காதீங்க, கொடுக்காதீர்கள், தராதீங்க, தராதீர்கள்"
)
_MOVED = _one(Kind.WANT, Want.ADDRESS)
_BEYOND = _one(Kind.DAY, DayWords(beyond=True))
_MONTH_END = _one(Kind.DAY, DayWords(month_end=True))
_MORNING = _one(Kind.SLOT, Slot.MORNING)
_AFTERNOON = _one(Kind.SLOT, Slot.AFTERNOON)
_EVENING = _one(Kind.SLOT, Slot.EVENING)
_YES = _one(Kind.YES)
_AGREE = _one(Kind.AGREE)
_NOT = _one(Kind.NOT)
_NAHI = _one(Kind.NAHI)
_PAST = _one(Kind.PAST)
_CAME = _one(Kind.PAST, Hint.CAME)
_NOT_CAME = _one(Kind.PAST, Hint.NOT_CAME)
_QUESTION = _one(Kind.QUESTION)
_IF = _one(Kind.IF)
_FILLER = _one(Kind.FILLER)
_MOVE = _one(Kind.MOVE)
_PARCEL = _one(Kind.MOVE, Hint.PARCEL)
_SEND = _one(Kind.MOVE, Hint.SEND)
_GIVE_ME = _one(Kind.MOVE, Hint.HAVE)
_GETS = _one(Kind.MOVE, Hint.ARRIVES)  # "milega" can also be said of a loan
_ARRIVES = (Entry(Kind.MOVE, Hint.PARCEL), *_GETS)
_WILL_IT = (*_ARRIVES, Entry(Kind.QUESTION))
_WILL_I_GET = (*_GETS, Entry(Kind.QUESTION))
_HAVE = _one(Kind.FILLER, Hint.HAVE)
_VAGUE = _one(Kind.VAGUE)
_AWAY = _one(Kind.VAGUE, Hint.AWAY)
_WAITS = _one(Kind.UNKNOWN, Hint.WAITS)
_STATUS = _one(Kind.MOVE, Hint.STATUS)
_ASIDE = _one(Kind.FILLER, Hint.ASIDE)
_GREETS = _one(Kind.FILLER, Hint.GREETS)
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
_LET_BE = _one(Kind.ABUSE, Hint.LET_BE)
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
_NOT_ORDERED = _one(Kind.WANT, Want.NOT_ORDERED)
_NEAR = _one(Kind.NEAR)
_GUARD = _one(Kind.GUARD)
_OTHER_PERSON = _one(Kind.OTHER_PERSON)
_SPOT = _one(Kind.SPOT)
_LEAVE = _one(Kind.LEAVE)
_ODD = _one(Kind.ODD)
_TOPIC = _one(Kind.TOPIC)
_THING = _one(Kind.UNKNOWN, Hint.THING)
_CALL_FIRST = (Entry(Kind.CALL), Entry(Kind.BEFORE), Entry(Kind.MOVE))

# Said before a landmark, and after one. Shared with address.py.
NEAR_BEFORE = (
    "near, near to, nearby, near by, nearest to, nr, beside, besides, next to, adjacent to, "
    "adjacent, adj to, close to, adjoining"
)
ACROSS_BEFORE = (
    "opposite, opposite to, opp, opp to, oppo, opposit, oposite, opposite of, behind, "
    "in front of, infront of, front of, back side of, backside of, across from"
)
NEAR_AFTER = (
    "ke paas, ke pass, ke pas, k paas, k pass, k pas, ke paas mein, ke paas me, ke nazdeek, "
    "ke nazdik, ke najdik, ke najdeek, ke bagal mein, ke bagal me, ke bagal, ke near, ke nearby, "
    "ke kareeb, ke karib, के पास, के पास में, के नजदीक, के बगल में, के बगल, के करीब, के निकट, "
    "arugil, arugile, aruge, arukil, arugula, pakkathula, pakkathil, pakkathile, pakathula, "
    "pakkam, அருகில், அருகிலே, அருகே, அருகாமையில், பக்கத்தில், பக்கத்துல, பக்கத்திலே, பக்கம்"
)
ACROSS_AFTER = (
    "ke samne, ke saamne, k samne, k saamne, ke samane, ke peeche, ke piche, ke pichhe, "
    "ke peechhe, k piche, k peeche, ke opposite, ke opp, ke behind, के सामने, के पीछे, "
    "ethiril, edhiril, ethire, edhire, ethirla, ethirula, edhirla, pinnadi, pinnaadi, pinpuram, "
    "எதிரில், எதிரே, எதிர்ல, எதிர்புறம், பின்னால், பின்னாடி, பின்புறம், பின்னே"
)

# Used alike in every language, so they say nothing about the language of the customer.
_NEUTRAL: Phrases = {
    _YES: "yes, y, yeah, yep, yup, ok, okay, okk, okey, okie, oky, kk, sure, confirm, confirmed, "
    "done, correct, right, fine, 👍, 👌, ✅, ✔, ☑, 💯, 🆗",
    _one(Kind.NO): "no, nope, 👎, ❌",
    _FILLER: "please, pls, plz, plss, plese, pleas, sir, madam, maam, mam, hi, hello, hey, helo, "
    "😊, "
    "🙂, 😀, 😃, 😄, 😁",
    _AGREE: "ji, k",
    _FILLER + _FILLER: "good morning, good evening, good afternoon, good night, gud morning, gm",
    _THANKS: "thanks, thank you, thank u, thankyou, thank, thanku, thx, ty, tysm, thanx, tnx, 🙏",
    _MORNING: "morning, mornin, mrng, mrg, morng, mng",
    _AFTERNOON: "afternoon, aftrnoon, afternon, aftenoon, noon",
    _EVENING: "evening, eve, evng, evg, evening time, evenin, evning, night, nite",
    _PARCEL: "delivery, delivry, parcel, order, courier, package, product, item, delivery boy, "
    "delivery man, delivery agent, delivery executive, delivery person, delivery guy, "
    "delivery partner, courier boy, courier agent, parsal, percel",
    _SEND: "deliver, reschedule, schedule, redelivery, re delivery, reattempt, re attempt",
    _ADDRESS: "address, adress, addres, adres, addr, location, pincode, pin code, landmark, pin",
    _THING: "message, messages, msg, msgs, sms, whatsapp, otp, link, photo, photos, pic, pics, "
    "picture, pictures, "
    "video, invoice, bill, receipt, number, details, status, screenshot, proof, tracking, "
    "tracking link, tracking id, tracking number",
    _CALL: "call, phone, fone",
    _AGENT: "agent, executive, manager, supervisor",
    _HUMAN: "agent chahiye, agent se, representative, customer care, customer support, "
    "customer service, helpline, "
    "human, real person, support team, live agent, human agent",
    _PAY_ONLINE: "upi, gpay, google pay, googlepay, g pay, phonepe, phone pe se, phone pay, "
    "phone pe payment, paytm, prepaid, pre paid, payment link, online payment, pay online, "
    "online pay, netbanking, net banking, bhim, upi payment, upi se, card payment, debit card, "
    "credit card, qr code, scanner, online transfer, bank transfer, neft, imps",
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
    _GUARD: "guard, guards, security, security guard, security guards, securty, sequrity, "
    "watchman, watchmen, watch man, reception, receptionist, gatekeeper, gate keeper, "
    "security desk, security room, security cabin, security gate, guard room, security office",
    _TOPIC: "cricket, ipl, football, fifa, hockey, kabaddi, badminton, tennis, world cup, "
    "worldcup, match, match score, score, scorecard, wicket, wickets, t20, test match, "
    "cricket match, football match, joke, jokes, film, films, movie, movies, web series, "
    "netflix, bigg boss, bollywood, loan, loans, personal loan, emi, insurance, biryani, biriyani, "
    "lottery, recipe, recipes, homework, horoscope, bitcoin, crypto, share market, "
    "stock market, sensex, nifty, mutual fund, election, elections, politics, bjp, congress, "
    "dmk, admk, aiadmk, youtube, instagram, facebook, pubg, ludo, chatgpt, chat gpt, "
    "gold rate, gold price, petrol rate, petrol price, dollar rate",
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
    _MONTH_END: "month end, end of the month, end of month, end of this month, monthend",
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
    _YES: "yes yes, of course, yes of course, proceed, please proceed, "
    "agreed, perfect, great, thats fine, thats right, thats correct, sounds good, "
    "works for me, that works, this works, it works, go ahead, please do, all good, yes it is, "
    "good, absolutely, definitely, okay fine",
    _NOT: "not, dont, do not, cant, can not, cannot, wont, will not, never, wouldnt, couldnt, "
    "shouldnt, isnt, arent, nobody, no one, noone, doesnt, does not, unable, neither, nor, aint",
    _one(Kind.SWAP_AFTER): "instead of, rather than",
    _one(Kind.FIX): "instead, actually, rather, make it, change it to, change to, sorry, i mean",
    _OR: "or, either",
    _AND: "and, n, so, because, since, coz, bcoz, cuz, as, then, therefore",
    _BUT: "but, however, except, though, although",
    _CAME: "came, called, arrived, attempted, visited, contacted, showed up, turned up, phoned, "
    "bothered to come, bothered to call",
    _NOT_CAME: "didnt come, did not come, hasnt come, has not come, havent come, have not come, "
    "didnt arrive, did not arrive, hasnt arrived, has not arrived, not arrived, not come yet, "
    "didnt call, did not call, didnt even call, did not even call, hasnt called, "
    "has not called, didnt visit, did not visit, didnt show up, did not show up, "
    "didnt turn up, did not turn up, didnt reach, did not reach, didnt contact, "
    "did not contact, never show up, never showed, no one has come, nobody has come, "
    "noone has come, no show, no call came, no call received, no calls received, "
    "got no call, received no call, didnt get any call, did not get any call, "
    "didnt get a call, did not get a call, didnt receive any call, "
    "did not receive any call, didnt receive a call, did not receive a call, "
    "not received any call, didnt attempt, did not attempt, no attempt, "
    "no attempt was made, no delivery attempt, fake attempt, fake attempts, false attempt, "
    "fake delivery attempt, false delivery attempt",
    _PAST: "was, were, didnt, did not, did, wasnt, werent, yesterday, had, went, "
    "waited, missed, ago, hasnt, havent, has not, have not, delivered, tried, "
    "last night, last week, had been, received, hadnt",
    _one(Kind.THE): "the",
    _QUESTION: "what, whats, why, when, how, who, where, which, whose, how much, how many",
    _IF: "if, unless, otherwise, else, whether, only if, provided, in case, maybe, "
    "perhaps, might, depends, suppose",
    _FILLER: "you people, you guys, a, an, my, me, i, im, ill, we, us, our, you, u, ur, your, it, "
    "its, is, are, r, be, "
    "will, would, can, could, shall, should, to, at, in, on, for, of, by, this, that, thats, "
    "these, there, here, now, just, also, again, any, some, anytime, any time, dear, kindly, "
    "have, has, do, does, he, she, they, him, them, his, her, theyll, youll, hell, ive, "
    "time, day, slot, around, about, between, with, from, like, prefer, better, "
    "possible, convenient, suitable, suits, best, ideal, id, lets, let, get, getting, make, both, "
    "all, "
    "ma, dude, brother pls, team, itself, next, coming, good morning, good evening, "
    "good afternoon, good night, morning sir, no problem, no issue, no issues, no worries, "
    "not a problem, right now, told, said, say, saying, asked, am i, i am, okay so, well, "
    "yours, mine, everyone, someone, somebody, anyone, anybody, one, too, very, bit, "
    "guys, usually, earliest, sometime, preferably, half, second half, first half, up to",
    _HAVE: "want, need, want it, need it, wanted it",
    _PARCEL: "parcels, orders, shipment, delivery is, deliveries",
    _SEND: "come, send, send it, bring, bring it, drop, drop it, drop it off, visit, come back, "
    "come again, try again, redeliver, re deliver, deliver it, deliver again, deliver it again, "
    "delivery again, send again, send it again, retry, resend, attempt again, attempt delivery, "
    "attempt the delivery, arrange, bring it again, get it delivered, please come",
    (*_SEND, *_day(1)): "return tomorrow",
    _WILL_I_GET: "will i get, will i get it, will i receive, will i receive it",
    _WILL_IT: "will it come, will it arrive, will it reach, will it get delivered, "
    "will it be delivered, is it coming, is it arriving, will parcel come, will my parcel come, "
    "will the parcel come, will order come, will my order come, will the order come, "
    "will my parcel arrive, will the parcel arrive, will my order arrive, "
    "will the order arrive, will parcel reach, will my parcel reach, will my order reach, "
    "is my parcel coming, is my order coming, is the parcel coming, is the order coming, "
    "is parcel coming, will delivery happen, will the delivery happen, will delivery come, "
    "will the delivery come, will my delivery come, will the delivery boy come, "
    "will delivery boy come",
    _MOVE: "comes, delivering, sent, arrive, reach, home, house, at home, available, "
    "availability, free, works, work, ok to come, try, attempt, collect it, pick up, plan, "
    "book, keep, accept it, receive, work for me",
    _GREETS: "have a nice, have a good, have a great, have a lovely, enjoy, enjoy your, happy",
    _ASIDE: "see you, see u",
    _one(Kind.NO): "changed my mind, change my mind, changed mind, mann badal gaya, man badal gaya",
    _AWAY: "office, am out, i am out, im out, i m out, be out, i will be out, ill be out, "
    "came up, something came up, something has come up, something urgent came up, "
    "will be out, are out, we are out, going out, out all day, out the whole day, out of town, "
    "out of station, not in town, busy, travelling, traveling, in a meeting, in meetings, at work",
    _STATUS: "out for delivery",
    _WAITS: "waiting, will wait, ill wait",
    _VAGUE: "sending, messaging, texting, texts, next time, same, some time, "
    "some more time, more time, i will come, ill come, i can come, i will collect, "
    "ill collect, self pickup, self pick up, i will pick, ill pick, "
    "early, earlier, late, later, soon, asap, fast, quickly, quick, urgent, urgently, "
    "immediately, out, until, till, wait, already, only, "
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
    _GIVE: "give, hand, handover, hand over, give it, hand it, hand it over, hand it to, "
    "leave it with, give the parcel",
    _LET_BE: "dont bother me, do not bother me, stop bothering me, dont disturb me, "
    "do not disturb me, stop disturbing me, dont trouble me, do not trouble me, "
    "stop troubling me, dont irritate me, stop irritating me, dont annoy me, stop annoying me, "
    "stop harassing me, dont harass me, leave me alone, dont bother us, dont disturb us",
    _ABUSE: "idiot, idiots, stupid, useless, nonsense, pathetic, rubbish, worst, shut up, moron, "
    "morons, dumb, fool, fools, bloody, bastard, bastards, shit, bullshit, fuck, fucking, "
    "fuck off, "
    "damn, ridiculous, disgusting, wasting my time, waste my time, stop wasting my time, "
    "waste of time, wasting time, stop wasting time, go to hell, cheaters, scammers, losers, "
    "irresponsible, spamming me, stop calling me, stop calling, stop phoning, "
    "crap, crappy, terrible, horrible, awful, hopeless, garbage, jerk, jerks, loser, liar, liars, "
    "thief, thieves, clown, clowns, shame on you, shameless, get lost, wtf, asshole, assholes, "
    "dumbass, screw you, brainless, incompetent, good for nothing, sucks, you suck, sick of you, "
    "fed up with you, piss off, pissed off, third class, fraud company, fraudsters, "
    "worthless, donkey, donkeys, are you mad, you mad, lazy fellows, "
    "waste company, cheating company, cheater, cheats, fcuk, fuk",
    _WRONG: "wrong, incorrect",
    _CHANGE: "switch, switch it, "
    "change, changed, new, update, updated, modify, different, moved, shifted, edit",
    _MOVED: "new house, new home, moved house, shifted house, shifted home, old address",
    _HUMAN: "talk to a person, talk to person, talk to someone, talk to somebody, talk to a human, "
    "talk to human, speak to a person, speak to someone, speak to somebody, speak to a human, "
    "speak with someone, speak to human, talk with someone, connect me to someone, "
    "talk to a real person, speak to a real person, talk to an agent, speak to an agent, "
    "talk to your team, speak to your team, talk to manager, speak to manager, "
    "talk to a manager, speak to a manager, human being, talk to some person, talk to support",
    _PAY_ONLINE: "pay by upi, pay with upi, pay by card, pay with card, pay using card, "
    "pay through card, pay via card, pay by phone pe, pay via upi, pay using upi, "
    "pay by gpay, pay with gpay, pay through gpay, by card, by upi, via upi, "
    "pay through upi, digital payment, send link, send the link, send me link, "
    "send me the link, send a link, send me a link, send payment link, send me payment link, "
    "send me the payment link, send the payment link, share link, share the link, "
    "share payment link, share the payment link, pay digitally, pay now, pay in advance, "
    "advance payment, pay from phone, pay on phone, pay from my phone, pay it online, "
    "pay for it online, pay the amount online, make it prepaid, switch to online, "
    "switch to prepaid, change to online, change to prepaid, pay by link, swipe card, "
    "scan and pay, "
    "scan to pay, convert to online, convert to prepaid",
    _THING: "send location, send me location, send me the location, send live location",
    _RETURN: "stop delivery, stop the delivery, stop my delivery, stop this delivery, "
    "dont need, do not need, "
    "no longer need, no longer want, not interested, send it back, send back, take it back, "
    "return it, dont want it anymore, not needed, not required, "
    "refuse the order, call off",
    _NOT_ORDERED: "never ordered, never ordered this, never ordered it, never ordered anything, "
    "didnt order, did not order, not ordered, havent ordered, have not ordered, "
    "didnt place, did not place, never placed, havent placed, have not placed, not placed, "
    "no order placed, not my order, not my parcel, not my package, isnt my order, "
    "isnt my parcel, isnt mine, not mine, didnt buy, did not buy, never bought, "
    "havent bought, have not bought, not bought, didnt purchase, did not purchase, "
    "never purchased, didnt book, did not book, never booked, didnt request, "
    "did not request, never requested, didnt ask for, did not ask for, never asked for, "
    "nobody ordered, no one ordered, nobody here ordered, no one here ordered, "
    "never made this order, never made any order, didnt make this order, "
    "did not make this order, dint order, didn order",
    _GUARD: "front desk, concierge, doorman",
    _OTHER_PERSON: "neighbour, neighbours, neighbor, neighbors, neighbhour, naighbour, "
    "neighbouring flat, next door, nextdoor, friend, friends, colleague, colleagues, maid, "
    "driver, landlord, tenant, servant, flatmate, roommate, housekeeper, office boy, owner, "
    "house owner, "
    "someone else, cook",
    _ODD: "ring the bell, ring bell, ring my bell, ring the doorbell, ring doorbell, "
    "dont ring the bell, do not ring the bell, dont ring bell, dont ring, do not ring, "
    "press the bell, knock, knock the door, knock on the door, dont knock, do not knock, "
    "bring change, carry change, keep change, bring exact change, handle with care, "
    "handle carefully, wait outside, wait at the gate, wear a mask, "
    "use the back door, use the lift, use the stairs, dont open the box, "
    "do not open the box",
    _NEAR: f"{NEAR_BEFORE}, {ACROSS_BEFORE}",
    _TOPIC: "how are you, how r u, how are u, how r you, how are you doing, how is life, "
    "hows life, how do you do, hows it going, how is it going, how was your day, "
    "how is your day, whats up, what is up, wassup, wassap, sup, wyd, what are you doing, "
    "what r u doing, what are u doing, what do you do, who are you, who r u, who are u, "
    "who r you, who is this, whos this, who am i talking to, who is speaking, "
    "what is your name, whats your name, what is ur name, whats ur name, your name, "
    "ur name please, how old are you, "
    "where are you from, are you a robot, are you robot, are you a bot, are you bot, "
    "are you an ai, are you ai, are you a human, are you human, are you real, "
    "are you a real person, is this a bot, is this a robot, is this ai, are you a machine, "
    "are you a computer, are you single, are you married, do you love me, i love you, love you, "
    "i miss you, marry me, will you marry me, be my friend, be my girlfriend, "
    "girlfriend, boyfriend, had lunch, had dinner, did you eat, have you eaten, bored, "
    "i am bored, chat with me, talk to me, sing, sing a song, sing me a song, song, songs, "
    "music, lyrics, dance, poem, poems, riddle, riddles, puzzle, a story, me a story, stories, "
    "tell me a joke, tell a joke, send me a joke, make me laugh, funny, weather, weathers, "
    "forecast, temperature, raining, rainy, rain, rains, is it raining, will it rain, humid, "
    "cyclone, how hot, how cold, "
    "batsman, bowler, innings, tournament, olympics, chess, "
    "who won, who is winning, who will win, who is playing, play a game, "
    "play games, video game, game of thrones, actor, actress, actors, celebrity, serial, trailer, "
    "minister, prime minister, chief minister, president of, pm of india, prime minister of, "
    "capital of, king of, vote, voting, parliament, political, "
    "cooking, how to make, how to cook, how do i make, how do i cook, ingredients, "
    "free fire, home loan, home work, assignment, maths, math, algebra, equation, physics, "
    "chemistry, essay, "
    "solve this, exam result, exam results, exam date, exam dates, board exam, syllabus, "
    "astrology, astrologer, zodiac, my future, lucky number, "
    "jobs, want a job, any job, get a job, give me a job, job for me, vacancy, vacancies, hiring, "
    "job vacancy, job opening, resume, salary, "
    "internship, need a job, work from home, earn money, make money, "
    "invest, investment, trading, stocks, borrow money, "
    "todays news, latest news, news today, breaking news, the news, headlines, "
    "general knowledge, who invented, who discovered, who wrote, who is the president, "
    "who is the prime minister, who is the pm, who is the cm, who is the ceo, "
    "who is the king, who is the richest, tallest, population, history of, "
    "how many planets, meaning of life, meaning of, translate, python code, programming, "
    "write code, write a code, javascript, what time is it, whats the time now, "
    "what is the time now, tell me about yourself, tell me something, tell me a story, "
    "recommend a, suggest a movie, suggest me a movie, recharge, mobile recharge, "
    "flight ticket, flight tickets, train ticket, train tickets, book a cab, book a ticket, "
    "book ticket, book tickets, book flight, hotel booking, pnr",
    _one(Kind.UNKNOWN): "does not match, doesnt match, dont match, do not match, not match, "
    "not matching, on the job, at my job, on leave, taking leave",
    (*_NOT, *_RETURN): "dont want, do not want, not want, dont want it, do not want it, "
    "dont want this, do not want this, dont want the, didnt want",
    _DISCOUNT: "knock off, knock something off, knock some off, knock a bit off, "
    "money back, reduce the price, less price, reduce price, lower price, "
    "free shipping, best price, price less, extra off, % off, percent off, rupees off, rs off, "
    "% discount, percent discount",
    _one(Kind.ORDINAL): "st, nd, rd, th",
    _DATE_WORD: "date",
    _DAYS: "days, day",
    _WEEKS: "weeks, week",
    _LATER: "later, later on, time",
    _one(Kind.WITHIN): "after, in, within",
    _OCLOCK: "oclock, o clock, hrs, hours",
    _one(Kind.PLACE_PART): "floor, street, cross, main, block, phase, stage, sector, road, lane, "
    "avenue, flat, tower, wing, building, apartment, door, gate",
    # From here on second meanings, which count only beside each other: "keep it at the door".
    _LEAVE: "leave, leave it, leave it at, leave at, leave the parcel, leave my parcel, "
    "leave parcel, leave the package, leave package, leave the order, leave my order, "
    "leave it there, keep, keep it, keep the parcel, keep my parcel, keep parcel, "
    "keep it there, drop, drop it, drop it off, drop the parcel, put, put it, "
    "put the parcel, place it, place the parcel, deliver, deliver it, hand over, handover, "
    "hang it, throw it, submit",
    _SPOT: "door, doorstep, door step, front door, back door, main door, my door, doormat, "
    "gate, main gate, outside, shop, my shop, store, lobby, lift, elevator, stairs, staircase, "
    "shoe rack, rack, window, balcony, terrace, mailbox, mail box, letter box, letterbox, box, "
    "porch, garage, parking, parking area, parking lot, basket, meter box, corridor, locker, "
    "office, counter, near the door, at the door, near door",
}

_HINGLISH: Phrases = {
    _day(0): "aaj, aj, aaj hi, aaj he, aajj, aj hi",
    _day(1): "kal, kl, kal hi, kall, kal ko",
    _day(2): "parso, parson, parsu, parsoon, parso hi, parsho, parsi ko, parso ko, parson ko",
    (*_day(0), *_EVENING): "aaj raat, aaj raat ko",
    _MONTH_END: "mahine ke end, mahine ke end me, mahine ke end mein, mahine ke aakhir, "
    "mahine ke aakhir me, mahine ke akhir, mahine ke akhir me, month ke end, month ke end me",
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
    _CAME: "aaya, aaye, aayi, aya, aye, ayi, aai, pahuncha, pahunche, pahucha",
    _NOT_CAME: "attempt nahi kiya, attempt nahi hua, attempt hi nahi hua, attempt hi nahi kiya, "
    "attempt nhi kiya, koshish nahi ki, jhootha attempt, jhuta attempt, "
    "attempt kiya hi nahi, attempt hua hi nahi, delivery nahi hui, delivery nhi hui, "
    "delivery hui hi nahi",
    _PAST: "tha, thi, thaa, gaya, gayi, gaye, gya, gyi, "
    "kiya, kia, kiye, mila, mili, mile, hua, hui, hue, diya, liya, beeta, nikla, "
    "lautaya, chala gaya, beet gaya",
    _QUESTION: "kya, kyun, kyu, kyon, kiyu, kab, kaise, kaisa, kaun, kon, kahan, kaha par, "
    "kidhar, kitna, kitne, kitni, kaunsa, konsa, kaunse, kis, kisne",
    _IF: "agar, agr, yadi, warna, varna, nahi to, nahi toh, nahin to, shayad, jab tak, jab, agar",
    _FILLER: "karunga, karungi, karenge, kar dunga, kar dungi, kar denge, "
    "maine, itne, bar bar, baar baar, payega, payegi, paega, payenge, paunga, paungi, "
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
    "lagbhag, pe, dono, sab, log, hota, hoti, hote, wahi, yahi, yehi, wahin, yahin, yahan, yaha, "
    "wahan, waha, agle, agla, is baar, khud, sun lo, suno, suniye, sun bhai, sun na, dekho, "
    "dekhiye, bolo, bola, boliye, bol, bataya, kaha, "
    "shubh prabhat, suprabhat, theek se, der, tarah, apna, apne, apni, ne, baje tak, zara, jara, "
    "chalo, matlab, itna, inko, isko, ise, use kar, unka, liye, taraf",
    _GREETS: "shubh",
    _ASIDE: "milte hain, milte hai, phir milte hain, phir milenge, ek kaam karo, ek kaam karna, "
    "ek kaam kijiye, chutti, chhutti, chuti, holiday, day off",
    _SEND: "aana, ana, aao, aaiye, aaiyega, aiye, aiyega, aa jao, aajao, ajao, aa jana, "
    "aajana, ajana, aa jaiye, aa jaiyega, aaein, aayein, aa sakte, aa jaye, aa jayein, "
    "aa jaana, aajaye, bhej, bhejo, bhejna, bhejiye, bhejiyega, bhejein, bheje, bhej do, "
    "bhej dijiye, bhej dena, bhejdo, bhej dijiyega, bhej dein, bhejde, bhej de, bhejwa do, "
    "bhejwa dijiye, bhejwa, bhijwa, bhijwao, bhijwa do, bhijwa dijiye, bhijva do, "
    "lao, laao, laana, lana, laiye, laiyega, le aana, le aao, le aaiye, leke aana, lekar aana, "
    "leke aao, lekar aao, le ke aao, le ke aana, "
    "pahuncha do, pahunchao, pahucha do, pahunchana, pahucha dena, pahuncha dena, "
    "pahuncha dijiye, wapas aana, wapas aao, wapas aa, wapas aa jao, dilwa, dilwa do, "
    "deliver kar, deliver karo, deliver karna, deliver kar do, deliver kardo, deliver krdo, "
    "deliver kar dena, deliver kar dijiye, deliver karwa do, delivery kar do, delivery kardo, "
    "delivery karo, delivery kar dena, delivery karna, delivery de do, delivery kar dijiye, "
    "delivery karwa do, delivery karwao, delivery karaiye, reschedule kar do, reschedule karo, "
    "dobara delivery, delivery dobara, dobara try, dobara try karo, dobara attempt, "
    "phir se delivery, fir se delivery, phir se try, de jana, de jao, de jaiye, "
    "bhej skte, bhej sakte, order bhej do",
    _GIVE_ME: "chahiye, chaiye, chahie, chaahiye, chahye, chiye, dedo, dedena, de dena, de do, "
    "de dijiye",
    _ARRIVES: "aayega, ayega, aaega, aega, aayegi, ayegi, aa jayega, aa jayegi, aajayega, "
    "aajayegi, pahunchega, pahuchega, pahunch jayega, pahuch jayega, pahunchegi, delivery hogi, "
    "delivery hoga, "
    "delivery ho jayegi, delivery ho jayega, delivery ho payegi, delivery milegi, "
    "deliver hoga, deliver hogi, deliver ho jayega, deliver ho jayegi, aa raha hai, "
    "aa rahi hai, aa rha hai, aa rhi hai, aa rahe hain, aa rahe hai, aane wala hai, "
    "aane wali hai, ane wala hai",
    _GETS: "milega, milegi, mil jayega, mil jayegi, mil payega, mil payegi, mil paega",
    _MOVE: "aa, aayenge, aaoge, aaogay, aaye to, ayenge, aaenge, aate, bhejoge, "
    "ghar, ghr, ghar pe, ghar par, ghar mein, "
    "rahunga, rahungi, rahega, rahegi, rahenge, rhunga, rhungi, rahoonga, "
    "milunga, milungi, milenge, dobara, dubara, phir se, fir se, hoon ghar",
    _PARCEL: "saman, samaan, delivery wala, delivery wale, delivery vala, delivery waala, "
    "courier wala, courier wale",
    _AWAY: "daftar, vyast, bahar, bahar jana, bahar ja raha, bahar ja rahi, gaon, gaon ja raha, "
    "shehar se bahar",
    _WAITS: "wait kar raha, wait kar rahi, wait kar rahe, wait karunga, wait karungi, intezaar, "
    "intezar",
    _VAGUE: "main aa jaunga, main aaunga, khud le lunga, khud le jaunga, khud aa jaunga, "
    "khud lene, unko, unhe, usko, ek aur, batao, batana, bata do, "
    "rehne do, jaldi, jldi, turant, foran, deri, der se, baad, baad mein, "
    "baad me, bad me, ruko, "
    "rukiye, ruk jao, thoda, thodi, thodi der, badal do din, "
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
    _LET_BE: _each(
        "pareshan, pareshaan, paresan, tang, disturb",
        "mat karo, mat kro, mat kar, mat karna, mat kariye, mat kijiye, mat kare, mat karein, "
        "na karo, na kare, na karein, na kijiye",
    ),
    _ABUSE: "bakwas, bakwaas, pagal, paagal, bewakoof, bevkoof, bewkoof, bewaqoof, gadha, gadhe, "
    "gadhon, ullu, nalayak, nikamma, nikamme, kamina, kamine, harami, saala, saale, chutiya, "
    "chutiye, murkh, pagal ho kya, pagal ho, pagal hai kya, dimag kharab, dimaag kharab, "
    "call karna band karo, phone karna band karo, call band karo, phone band karo, "
    "time waste, time barbad, baar baar message, bar bar message, baar baar msg, bar bar msg, "
    "baar baar messages, bar baar message, baar baar call, bar bar call, bakwas band karo, "
    "chup, chup raho, ghatiya, bekar, bekaar, "
    "kutta, kutte, kuttay, kutton, suar, haramkhor, haramzada, haramzade, besharam, "
    "chor, choron, chor ho, chor log, dhokebaaz, dhokebaz, jhoothe, jhoote, jhuthe, jhootha, "
    "bhaad mein jao, bhad mein jao, bhad me jao, bhaad me jao, chal nikal, dafa ho, "
    "dafa ho jao, sharam karo, sharam nahi aati, sharm nahi aati, sharam aani chahiye, "
    "faltu, faaltu, jahil, gawar, ganwar, bewkuf, bevkuf, bekuf, buddhu, "
    "wahiyat, vahiyat, dimag mat khao, dimag kharab mat karo, dimag kharab hai, mental ho, "
    "ulloo, ullu ke patthe, gadhe ho, chutya, chutiyapa, chutiyo, kameene, kameena, "
    "nautanki, natak mat karo, fraud log, fraud company, thug log",
    _ADDRESS: "pata, patta",
    _FILLER + _VAGUE: "pata nahi, pata nahin, pata nhi",
    _WRONG: "galat, glt, sahi nahi, sahi nahi hai, theek nahi, theek nahi hai, thik nahi, "
    "thik nahi hai, sahi nhi, theek nhi, galat hai, sahi nhi hai, thik nhi",
    _CHANGE: "badal dein, "
    "naya, nayi, naye, badal, badal do, badlo pata, badalna, badal gaya, badal gya, "
    "badla, badla hai, badal dijiye, shift ho gaya, shift ho gaye, shift, change karna, "
    "change karo, change kar do, change ho gaya, change karna hai, dusra, doosra, dusre, doosre, "
    "update kar do, update karo, update karna",
    _MOVED: "naya ghar, naye ghar, ghar badal, ghar shift, purana address, purane address",
    _NEAR: "ke paas, ke pass, ke pas, k paas, k pass, k pas, ke paas mein, ke paas me, "
    "ke nazdeek, ke nazdik, ke najdik, ke najdeek, ke bagal mein, ke bagal me, ke bagal, "
    "ke near, ke nearby, ke kareeb, ke karib, ke samne, ke saamne, k samne, k saamne, "
    "ke samane, ke peeche, ke piche, ke pichhe, ke peechhe, k piche, k peeche, ke opposite, "
    "ke opp, ke behind",
    _GUARD: "chowkidar, chaukidar, chokidar, choukidar, guard bhaiya, guard saab, darbaan, "
    "gate wale guard, gate pe guard",
    _OTHER_PERSON: "padosi, padoshi, parosi, padosiyon, pados, padosan, pados wale, "
    "pados mein, pados me, bagal wale, bagal wali, bagal wale ghar, bagal mein, bagal me, "
    "samne wale, saamne wale, samne wale ghar, saamne wale ghar, upar wale, neeche wale, "
    "niche wale, padosi ke ghar, padosi ke yahan, mera dost, mere dost, dost, makan malik, "
    "makaan malik, kaam wali, kaamwali, naukar, kirayedar, kisi aur ko, kisi bhi ko",
    _LEAVE: "rakh do, rakh dijiye, rakh dena, rakhna, rakh dein, rakh jana, rakh jao, "
    "rakh ke jao, rakh ke chale jao, rakhwa do, rakhwa dena, rakhwa dijiye, rakh lena, "
    "rakh dijiyega, rkh do, rkh dena, chhod do, chod do, chhod dena, chod dena, chhod jana, "
    "chod jana, chhod jao, chod jao, chhod dijiye, chhod dijiyega, chod dijiye, chhor do, "
    "chhor dena, chor dena, chor do, chhodna, chhod dein, daal do, daal dena, dal dena, "
    "dal do, jama kar do, jama kara do, tang dena, latka dena, phenk dena, "
    "deliver kar do, deliver kar dena, deliver karna, delivery kar do, delivery kar dena",
    _SPOT: "darwaza, darwaze, darwaaza, darwaaze, darwaje, darvaze, dukaan, dukan, dukkan, "
    "bahar, bahar hi, seedhi, seedhiyon, chhat, gate ke bahar, ghar ke bahar, "
    "darwaze ke bahar, office",
    _ODD: "bell mat bajana, bell mat bajao, bell bajana, bell bajao, bell baja dena, "
    "ghanti mat bajana, ghanti mat bajao, ghanti bajana, ghanti bajao, ghanti baja dena, "
    "darwaza khatkhatana, khatkhata dena, chillar lana, chillar leke aana, khulle lana, "
    "khulle paise lana, chutta lana, chhutta lana, khulla lana, change leke aana, "
    "change lekar aana, sambhal ke lana, dhyan se lana, sambhal kar lana",
    _TOPIC: "kaise ho, kaise ho aap, aap kaise ho, aap kaise hain, kaise hain aap, kaise hain, "
    "kaise hai aap, aap kaise hai, tum kaise ho, kaisi ho, kaisi hain, kaise h, kese ho, "
    "kaise ho bhai, kya haal hai, kya haal, kya haal h, kya haal chaal, kya hal hai, haal chaal, "
    "kya chal raha hai, kya chal rha hai, kya chal raha, aur batao, aur sunao, "
    "kya kar rahe ho, kya kr rhe ho, kya kr rahe ho, kya kar rahe hain, kya kar rahe ho aap, "
    "kya kar rahi ho, kya karte ho, kya karte hain, khana khaya, khaana khaya, khana khaya kya, "
    "khana kha liya, chai pee, chai piyoge, kaun ho, kaun ho aap, aap kaun ho, aap kaun hain, "
    "aap kaun, aap kaun hai, tum kaun ho, tum kaun, kaun ho tum, kaun hain aap, kon ho, "
    "aap kon ho, tum kon ho, kon ho tum, kon ho aap, aap kon, tu kaun hai, tu kon hai, "
    "kaun bol raha hai, kon bol raha hai, kaun bol rahe ho, kon bol rha hai, ye kaun hai, "
    "yeh kaun hai, kaun hai ye, kaun hai yeh, aapka naam, aap ka naam, tumhara naam, "
    "tera naam, tumara naam, apna naam batao, naam kya hai aapka, naam kya hai tumhara, "
    "kahan se ho, kahan rehte ho, umar kya hai, kya tum robot ho, "
    "robot ho kya, robot ho, bot ho kya, bot ho, kya aap robot ho, insaan ho ya robot, "
    "insaan ho kya, kya tum insaan ho, kya aap insaan ho, machine ho, computer ho, "
    "shaadi karoge, shadi karoge, shaadi hui, dosti karoge, pyaar karte ho, "
    "pyar karte ho, bore ho raha, bore ho rahi, bore ho raha hoon, timepass, time pass, "
    "gaana, gaane, gana, gane, gana gao, gaana gao, gaana sunao, gana sunao, geet sunao, "
    "shayari, shayri, kavita sunao, kahani, kahaani, kahani sunao, chutkula, chutkule, chutkla, "
    "joke sunao, joke suna do, mazak sunao, paheli bujhao, "
    "mausam, mosam, baarish, barish, baarish hogi, barish hogi, garmi, sardi, thand, thandi, "
    "dhoop, toofan, toofaan, tapman, kitni garmi, "
    "kaun jeeta, kon jeeta, kaun jeetega, kon jeetega, kaun jita, kon jita, kaun jitega, "
    "kon jitega, kisne jeeta, kitne run, kitne wicket, khel, match dekha, "
    "picture dekhi, picture dekhne, gaane bhejo, joke bhejo, shayari bhejo, "
    "rajneeti, rajniti, chunav, chunaav, pradhan mantri, pradhanmantri, mukhya mantri, "
    "mukhyamantri, neta, netaji, sansad, vote kisko, rashtrapati, "
    "pm kaun hai, pm kon hai, cm kaun hai, cm kon hai, rajdhani, "
    "kaise banaye, kaise banaen, kaise banaate, kaise banate, kaise banate hain, kaise banta hai, "
    "kaise banti hai, kaise banau, kaise banayein, banane ki vidhi, banane ka tarika, "
    "khana banana, padhai, pariksha, sawal hal karo, result kab aayega, "
    "result kab ayega, karz, karza, karja, byaj, udhaar, paise kamane, paise kamaye, "
    "paise kaise kamaye, paise kaise kamaaye, naukri, nokri, naukri chahiye, "
    "job chahiye, job milegi, job milega, job hai kya, job do, koi job, job dila do, "
    "job lagwa do, kaam chahiye, kaam milega, kaam dila do, "
    "rashifal, rashiphal, kundli, kundali, mera bhavishya, bhavishya batao, meri shaadi kab, "
    "meri shadi kab, khabar sunao, taza khabar, taaza khabar, aaj ki khabar, samachar, "
    "aaj ki news, news sunao, kya khabar, time kya hua, time kya ho raha, kitne baje hain, "
    "kitne baj gaye, kitne baje hai abhi, sone ka bhav, sone ka rate, petrol kitne ka, "
    "petrol ka rate, petrol ka daam, recharge kar do, recharge karo, ticket book, "
    "ticket book kar do, train kab, bharat ki rajdhani, india ki rajdhani",
    _one(Kind.UNKNOWN): "samajh nahi aaya, samajh mein nahi aaya, samajh me nahi aaya, "
    "samajh nhi aaya, samajh me nhi aaya, samajh nahi aayi, samajh nahi aya, "
    "pasand nahi aaya, pasand nahi aayi, yaad nahi aaya, match nahi, match nahi karta, "
    "match nahi ho raha, chhutti par, kaam par",
    _HUMAN: "insaan se baat, insan se baat, kisi se baat, kisi se baat karao, baat karao, "
    "baat karwao, baat karwa do, baat kara do, baat karni hai, baat karna hai, "
    "baat karna chahta, baat karna chahti, agent se baat, manager se baat, baat karaiye, "
    "baat karwaiye, aadmi se baat, kisi insaan, baat krni hai, baat krna hai, kisi aadmi se baat, "
    "kisi insaan se baat, kisi se baat karni hai, customer care se baat",
    _RETURN: "delivery band karo, delivery band kar do, delivery rok do, delivery roko, "
    "wapas bhej dein, wapas bhej den, wapas kar dein, wapis bhej dein, vapas bhej dein, "
    "wapas kar do, wapas karo, wapas karna, wapas karna hai, wapas le jao, wapas le lo, "
    "wapas bhej do, wapas bhejo, wapis kar do, wapis karo, wapis karna hai, wapis le jao, "
    "wapis bhej do, wapis bhejo, wapas kar dijiye, wapas kardo, wapas bhej dijiye, wapas krdo, "
    "vapas kar do, vapas karo, vapas le jao, vapas bhej do, wapas, wapis, vapas, lauta do, "
    "loutado, order nahi lena, order nahi karna, zaroorat nahi, jarurat nahi, "
    "zarurat nahi, jarurat nhi, nahi lena, nahi lena hai, nhi lena, lena nahi hai, "
    "nahi lunga, nahi lungi, nahi loonga, nhi lunga, nahi lenge",
    _NOT_ORDERED: "order nahi kiya, order nhi kiya, order nahin kiya, order nai kiya, "
    "order nahi kia, order nhi kia, order kiya hi nahi, order kiya nahi, order kiya hi nhi, "
    "order kia hi nahi, order hi nahi kiya, order hi nhi kiya, order nahi kiya tha, "
    "order nhi kiya tha, order to nahi kiya, order toh nahi kiya, "
    "maine order nahi diya, maine koi order nahi diya, humne order nahi diya, "
    "order nahi dala, order nahi daala, "
    "order nahi mangwaya, order nahi mangaya, order nahi kari, order nahi ki, "
    "order kabhi nahi kiya, "
    "kabhi order nahi kiya, order place nahi kiya, booking nahi ki, book nahi kiya, "
    "mangwaya nahi, nahi mangwaya, nhi mangwaya, mangwaya hi nahi, mangwaya nhi, "
    "nahi mangaya, mangaya nahi, nhi mangaya, mangaya hi nahi, mangaya nhi, nahi mangayi, "
    "nahi mangvaya, order maine nahi kiya, order maine kiya hi nahi, order maine kiya nahi, "
    "order maine nhi kiya, order humne nahi kiya, order mene nahi kiya, kharida nahi, "
    "nahi kharida, kharida hi nahi, "
    "mera order nahi hai, mera nahi hai, mera parcel nahi hai, "
    "mera saman nahi hai, kisi aur ka hai, kisi aur ka order, kisi aur ka parcel, "
    "mera order nhi hai, mera nhi hai, mera parcel nhi hai",
    (*_NAHI, *_RETURN): "order nahi chahiye, order nhi chahiye, order nahin chahiye, "
    "nahi chahiye, nahin chahiye, nhi chahiye, nai chahiye, nahi chaiye, "
    "nhi chaiye, nahi chahie, nahi chahye, nahi chahiye mujhe, nahi chahiye ab, nahi chaahiye",
    _PAY_ONLINE: "online pay kar, online paisa, online paise, online bhugtan, online kar dunga, "
    "online kar dungi, online de dunga, online payment karna, online payment kar, online kar do, "
    "online kardo, online krdo, online kar dijiye, online kar dena, online kar lo, "
    "online karna hai, online karna, online karunga, online karungi, online karu, online karoon, "
    "online de du, online de doon, online de dungi, online dunga, online dungi, online de deta, "
    "online kar deta, online kar du, online kar doon, online bhej dunga, online bhej dungi, "
    "online transfer kar, online karwa do, online me convert, online mein convert, "
    "upi se de dunga, upi se de dungi, upi kar dunga, upi kar dungi, upi kar du, upi kar deta, "
    "link bhejo, link bhej do, link bhej dijiye, link bhej dena, link bhejiye, link bhejdo, "
    "link do, link de do, link dedo, link dijiye, link send karo, link send kar do, "
    "payment link bhejo, payment link bhej do, payment link do, link se pay, link se payment, "
    "card se, card se pay, card se payment, card se de dunga, card se dunga, card chalega, "
    "card chalta hai, gpay kar dunga, gpay kar du, phonepe kar dunga, phonepe kar du, "
    "paytm kar dunga, paytm kar du, gpay se, phonepe se, paytm se, scan karke, scan kar ke, "
    "qr bhejo, qr bhej do, prepaid kar do, prepaid karo, prepaid karna",
    _THING: "tracking link bhejo, tracking link bhej do, tracking link do, location bhejo, "
    "location bhej do, location bhej dijiye, location link bhejo, otp bhejo, otp bhej do",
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
    _MONTH_END: "महीने के आखिर, महीने के आखिर में, महीने के अंत, महीने के अंत में, महीने के एंड में",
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
    _CAME: "आया, आयी, आई, आए, आये, पहुंचा",
    _NOT_CAME: "अटेम्प्ट नहीं किया, डिलीवरी नहीं हुई, डिलिवरी नहीं हुई, कोशिश नहीं की, कोशिश ही नहीं की",
    _PAST: "था, थी, थे, गया, गई, गयी, गए, गये, किया, मिला, मिली, मिले, हुआ, हुई, हुए, दिया, लिया",
    _QUESTION: "क्या, क्यों, क्यूं, कब, कैसे, कैसा, कौन, कहां, कितना, कितने, कितनी, कौनसा, किस, किसने, किधर",
    _IF: "अगर, यदि, वरना, नहीं तो, शायद, जब, जब तक",
    _GREETS: "शुभ",
    _ASIDE: "मिलते हैं, फिर मिलते हैं, फिर मिलेंगे, एक काम करो, एक काम कीजिए, छुट्टी",
    _FILLER: "चलो, चलिए, "
    "मैंने, बार बार, पाएगा, पाएगी, पाऊंगा, पाऊंगी, पाएंगे, देने, कराइए, इतने, "
    "है, हैं, हो, हूं, का, की, के, से, में, मैं, मुझे, मुझको, मेरा, मेरी, मेरे, हम, "
    "हमें, हमारा, हमारे, हमारी, आप, आपका, आपके, आपको, आपकी, तुम, यह, ये, वह, वो, इस, उस, तो, ही, "
    "भी, लो, ले, लेना, लीजिए, करो, कर, करना, करें, करे, करके, कीजिए, कीजिये, कीजिएगा, दे, दो, "
    "देना, दें, दीजिए, दीजिएगा, दीजिये, जाना, जाओ, जाए, जाएं, जाइए, जाइएगा, जाइये, सकते, सकता, "
    "सकती, रहे, रहा, रही, होगा, होगी, होंगे, चाहता, चाहती, चाहते, वाला, वाले, वाली, तक, दिन, समय, "
    "टाइम, एक, बार, सिर्फ, बस, अभी, अब, यार, साहब, नमस्ते, नमस्कार, अच्छा, कृपया, "
    "प्लीज, कोई बात नहीं, कोई दिक्कत नहीं, कोई, किसी, कुछ, कभी, कभी भी, लगभग, करीब, आसपास, दोनों, "
    "सब, लोग, वही, यही, यहां, वहां, अगले, ने, सर, मैडम, हेलो, हैलो, शुभ प्रभात, सुप्रभात, जरा, "
    "बोला, बताया, कहा, अपना, अपने, अपनी, इसे, लिए, घर वाले सब",
    _SEND: "आना, आओ, आइए, आइये, आइएगा, आ जाओ, आ जाना, आ जाइए, आ जाइएगा, आजाओ, आएं, आयें, "
    "आ सकते, आ जाएं, भेज, भेजो, भेजना, भेजिए, भेजिये, भेजिएगा, भेजें, भेज दो, "
    "भेज दीजिए, भेज दीजिये, भेज दें, भेज देना, भेज दीजिएगा, भिजवा, भिजवा दो, भिजवा दीजिए, लाओ, "
    "लाना, लाइए, ले आना, ले आओ, ले आइए, लेकर आना, लेकर आएं, लेकर आओ, पहुंचा दो, पहुंचा दीजिए, "
    "पहुंचा देना, पहुंचाना, पहुंचाओ, वापस आना, वापस आओ, वापस आ, डिलीवर, डिलीवर करो, डिलीवर कर दो, "
    "डिलीवर कीजिए, डिलीवर कर दीजिए, डिलीवर करें, डिलीवर करना, डिलीवर कर देना, डिलीवरी करो, "
    "डिलीवरी कर दो, डिलीवरी कर दीजिए, डिलीवरी कीजिए, डिलीवरी करें, डिलीवरी कर देना, "
    "दोबारा डिलीवरी, डिलीवरी दोबारा, दे जाना, दे जाओ",
    _GIVE_ME: "चाहिए, चाहिये, दे देना, दे दो, दे दीजिए",
    _ARRIVES: "आएगा, आयेगा, आएगी, आयेगी, आ जाएगा, आ जाएगी, आ जायेगा, पहुंचेगा, पहुंच जाएगा, "
    "डिलीवरी होगी, डिलीवरी हो जाएगी, डिलीवर होगा, "
    "डिलीवर हो जाएगा, आ रहा है, आ रही है, आ रहे हैं, आने वाला है",
    _GETS: "मिलेगा, मिलेगी, मिल जाएगा, मिल जाएगी, मिल पाएगा",
    _MOVE: "आ, आएंगे, आओगे, आते, घर, घर पर, "
    "रहूंगा, रहूंगी, रहेगा, रहेगी, रहेंगे, मिलूंगा, मिलूंगी, दोबारा, दुबारा, फिर से",
    _PARCEL: "सामान, डिलीवरी, डिलिवरी, डिलेवरी, पार्सल, ऑर्डर, आर्डर, कूरियर, कुरियर, पैकेट, "
    "डिलीवरी वाला, डिलीवरी वाले, डिलीवरी बॉय, कूरियर वाला",
    _AWAY: "ऑफिस, आफिस, दफ्तर, व्यस्त, बिजी, बाहर, गांव, शहर से बाहर",
    _WAITS: "इंतजार, इंतजार कर रहा, इंतजार कर रही, इंतजार करूंगा, इंतजार करूंगी",
    _VAGUE: "उन्हें, उनको, उसे, एक और, बताओ, बताइए, "
    "जल्दी, तुरंत, देर, देर से, बाद, बाद में, रुको, रुकिए, थोड़ा, थोड़ी, थोड़ी देर, "
    "दूसरा दिन, दूसरे दिन, किसी और दिन, पहले, से पहले, समय बदल, समय बदलो, दिन बदलो",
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
    _LET_BE: _each(
        "परेशान, तंग, डिस्टर्ब",
        "मत करो, मत कर, मत करना, मत कीजिए, मत करिए, मत करें, न करें, ना करें, न करो, ना करो, न कीजिए",
    ),
    _ABUSE: "मूर्ख, बेवकूफ, बेवकूफों, बकवास, पागल, गधा, गधे, नालायक, निकम्मे, निकम्मा, कमीना, "
    "कमीने, हरामी, साला, साले, उल्लू, बार बार मैसेज, बार बार संदेश, समय बर्बाद, टाइम वेस्ट, "
    "घटिया, बेकार, पागल हो क्या, दिमाग खराब, चुप, बार बार कॉल, "
    "कुत्ता, कुत्ते, कुत्तों, सुअर, हरामखोर, बेशर्म, चोर, चोर हो, धोखेबाज, झूठे, झूठा, "
    "भाड़ में जाओ, "
    "चल निकल, दफा हो जाओ, शर्म करो, शर्म नहीं आती, शर्म आनी चाहिए, फालतू, जाहिल, गंवार, बुद्धू, "
    "वाहियात, दिमाग मत खाओ, उल्लू के पट्ठे, कमीनों, गधों, बकवास बंद करो, चुप रहो, चुप कर",
    _ADDRESS: "पता, एड्रेस, पते, अड्रेस, लोकेशन, पिनकोड, पिन कोड",
    _FILLER + _VAGUE: "पता नहीं, पता नही",
    _WRONG: "गलत, गलत है, सही नहीं, सही नहीं है, ठीक नहीं, ठीक नहीं है",
    _CHANGE: "बदल दें, नया, नई, नये, नए, बदल, बदलना, बदलो, बदल दो, बदल गया, बदला, बदल दीजिए, बदलें, "
    "बदलना है, चेंज, दूसरा, दूसरे, अपडेट",
    _AGENT: "एजेंट, मैनेजर",
    _HUMAN: "इंसान से बात, किसी से बात, बात कराओ, बात करवाओ, बात करनी है, बात करना है, "
    "कस्टमर केयर, एजेंट से बात, बात करवा दो, बात करा दो, बात कराइए, बात करवाइए, "
    "किसी इंसान से बात, आदमी से बात, बात करना चाहता, बात करना चाहती, किसी व्यक्ति से बात",
    _RETURN: "वापस भेज दें, वापस कर दें, रद्द कर दें, "
    "रद्द, कैंसिल, कैंसल, रद्द कर दो, रद्द कर दीजिए, कैंसिल कर दो, कैंसिल कर दीजिए, वापस, "
    "वापिस, रिटर्न, जरूरत नहीं, नहीं लेना, वापस ले जाओ, वापस कर दो, वापस भेज दो, "
    "वापस ले जाइए, वापस कर दीजिए, वापस भेज दीजिए, नहीं लूंगा, नहीं लूंगी, लेना नहीं है",
    _NOT_ORDERED: "ऑर्डर नहीं किया, आर्डर नहीं किया, ऑर्डर ही नहीं किया, आर्डर ही नहीं किया, "
    "ऑर्डर किया ही नहीं, आर्डर किया ही नहीं, ऑर्डर नहीं किया था, ऑर्डर कभी नहीं किया, "
    "ऑर्डर मैंने नहीं किया, ऑर्डर मैंने किया ही नहीं, ऑर्डर हमने नहीं किया, "
    "ऑर्डर नही किया, आर्डर नही किया, ऑर्डर तो नहीं किया, मैंने ऑर्डर नहीं दिया, "
    "नहीं मंगाया, नहीं मंगवाया, नही मंगाया, नही मंगवाया, मंगाया नहीं, मंगवाया नहीं, "
    "मंगाया ही नहीं, "
    "मंगवाया ही नहीं, नहीं खरीदा, खरीदा नहीं, खरीदा ही नहीं, मेरा ऑर्डर नहीं है, "
    "मेरा नहीं है, मेरा पार्सल नहीं है, किसी और का है, किसी और का ऑर्डर, किसी और का पार्सल",
    (*_NAHI, *_RETURN): "नहीं चाहिए, नही चाहिए, नहीं चाहिये, नही चाहिये",
    _PAY_ONLINE: "यूपीआई, जीपे, गूगल पे, फोनपे, पेटीएम, प्रीपेड, ऑनलाइन पेमेंट, ऑनलाइन भुगतान, "
    "ऑनलाइन पे, पेमेंट लिंक, ऑनलाइन पैसे, यूपीआई से, यूपीआई से दे दूंगा, ऑनलाइन कर दो, "
    "ऑनलाइन कर दीजिए, ऑनलाइन कर दूंगा, ऑनलाइन कर दूंगी, ऑनलाइन दे दूंगा, ऑनलाइन दे दूंगी, "
    "ऑनलाइन करना है, ऑनलाइन दूंगा, ऑनलाइन करूंगा, ऑनलाइन करूंगी, ऑनलाइन कर दूं, लिंक भेजो, "
    "लिंक भेज दो, लिंक भेजिए, लिंक भेज दीजिए, लिंक दो, लिंक दे दो, लिंक दीजिए, कार्ड से, "
    "कार्ड से पेमेंट, कार्ड से भुगतान, कार्ड से दूंगा, प्रीपेड कर दो",
    _THING: "मैसेज, संदेश, ओटीपी, लिंक, फोटो, बिल, रसीद, नंबर, ट्रैकिंग लिंक भेजो, लोकेशन भेजो, लोकेशन भेज दो",
    _NEAR: "के पास, के पास में, के नजदीक, के बगल में, के बगल, के करीब, के निकट, के सामने, के पीछे",
    _GUARD: "गार्ड, सिक्योरिटी, सिक्युरिटी, सिक्यूरिटी, सिक्योरिटी गार्ड, चौकीदार, वॉचमैन, वाचमैन, "
    "रिसेप्शन, रिसेप्शनिस्ट, दरबान",
    _OTHER_PERSON: "पड़ोसी, पड़ोसियों, पड़ोस, पड़ोसन, पड़ोस में, पड़ोस वाले, बगल वाले, "
    "बगल वाले घर, "
    "बगल में, सामने वाले, सामने वाले घर, ऊपर वाले, नीचे वाले, दोस्त, मेरे दोस्त, मकान मालिक, "
    "कामवाली, नौकर, किरायेदार, किसी और को",
    _LEAVE: "रख दो, रख दीजिए, रख देना, रखना, रख दें, रख जाना, रख जाओ, रखवा दो, रखवा देना, "
    "रखवा दीजिए, रख दीजिएगा, छोड़ दो, छोड़ देना, छोड़ जाना, छोड़ जाओ, छोड़ दीजिए, छोड़ दें, "
    "छोड़ दीजिएगा, "
    "छोड़ना, डाल दो, डाल देना, जमा कर दो, डिलीवर कर दो, डिलीवर कर देना, डिलीवरी कर दो",
    _SPOT: "दरवाजा, दरवाजे, दुकान, गेट, बाहर, बाहर ही, छत, सीढ़ी, सीढ़ियों, घर के बाहर, "
    "दरवाजे के बाहर, "
    "गेट के बाहर, ऑफिस, लिफ्ट",
    _ODD: "घंटी मत बजाना, घंटी मत बजाओ, घंटी बजाना, घंटी बजाओ, घंटी बजा देना, बेल मत बजाना, "
    "बेल बजाना, छुट्टे लाना, छुट्टा लाना, चिल्लर लाना, खुल्ले लाना, संभाल कर लाना, ध्यान से लाना, "
    "दरवाजा खटखटाना",
    _TOPIC: "कैसे हो, आप कैसे हो, आप कैसे हैं, कैसे हैं आप, कैसे हैं, तुम कैसे हो, कैसी हो, "
    "कैसी हैं, "
    "क्या हाल है, क्या हाल, हाल चाल, क्या हाल चाल है, क्या चल रहा है, क्या कर रहे हो, "
    "क्या कर रहे हैं, "
    "क्या कर रही हो, आप क्या करते हैं, आप क्या करते हो, खाना खाया, खाना खा लिया, कौन हो, "
    "आप कौन हो, आप कौन हैं, आप कौन, तुम कौन हो, कौन हो तुम, कौन हैं आप, कौन बोल रहा है, "
    "कौन बोल रहे हैं, यह कौन है, ये कौन है, आपका नाम, तुम्हारा नाम, आप का नाम, अपना नाम बताओ, "
    "क्या आप रोबोट हैं, क्या तुम रोबोट हो, रोबोट हो, रोबोट हो क्या, क्या आप इंसान हैं, "
    "इंसान हो क्या, शादी करोगे, "
    "क्रिकेट, आईपीएल, फुटबॉल, मैच, स्कोर, वर्ल्ड कप, कौन जीता, कौन जीतेगा, किसने जीता, कितने रन, "
    "मौसम, बारिश, गर्मी, सर्दी, ठंड, धूप, तूफान, तापमान, "
    "चुटकुला, चुटकुले, जोक, गाना, गाने, गीत सुनाओ, शायरी, कविता सुनाओ, कहानी, पहेली बूझो, "
    "फिल्म, फिल्में, मूवी, पिक्चर, सिनेमा कौन सा, अभिनेता, "
    "राजनीति, चुनाव, प्रधानमंत्री, मुख्यमंत्री, राष्ट्रपति, नेता, वोट, संसद, राजधानी, "
    "रेसिपी, कैसे बनाते हैं, कैसे बनाएं, कैसे बनाये, कैसे बनता है, कैसे बनती है, बनाने की विधि, "
    "खाना बनाना, बिरयानी, होमवर्क, गृहकार्य, पढ़ाई, परीक्षा, "
    "लोन, कर्ज, कर्जा, उधार, ब्याज, बीमा, पैसे कैसे कमाएं, लॉटरी, शेयर बाजार, "
    "नौकरी, जॉब चाहिए, काम चाहिए, नौकरी चाहिए, "
    "राशिफल, कुंडली, मेरा भविष्य, भविष्य बताओ, मेरी शादी कब, समाचार, आज की खबर, ताजा खबर, "
    "खबर सुनाओ, "
    "न्यूज, कितने बजे हैं, कितने बज गए, समय क्या हुआ है, टाइम क्या हुआ, सोने का भाव, "
    "पेट्रोल का भाव, पेट्रोल का दाम, रिचार्ज, टिकट बुक",
    _one(Kind.UNKNOWN): "समझ नहीं आया, समझ में नहीं आया, समझ नहीं आयी, पसंद नहीं आया, "
    "पसंद नहीं आयी, "
    "याद नहीं आया",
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
    _MONTH_END: "month endla, month end la, maasa kadaisi, maasa kadaisila, maasa kadasila, "
    "maasa kadasi",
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
    _YES: "kandippa, "
    "seri, sari, serii, seringa, saringa, seri seri, aama, aamaa, aamam, aam, ama, amaam, "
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
    _CAME: "vandhar, vandhanga, vanthanga, vandhaanga, vandhuchu, vandhachu, vanthuchu",
    _NOT_CAME: "varave illa, varave illai, varala, varalai, varavillai, varale, varalaye, varlaye, "
    "varla, varaliye, call pannala, phone pannala, call pannalai, phone pannalai, "
    "call pannave illa, phone pannave illa, call panala",
    _PAST: "netru, nethu, nethiku, nethikku, neththu, irundhen, irunthen, irundhom, pannala, "
    "pannalai, kidaikala, kidaikkala, "
    "kedaikala, kedaikkala",
    _QUESTION: "enna, yen, yaen, eppo, epo, eppozhudhu, eppadi, epdi, yaar, yaru, yaaru, enga, "
    "engey, evlo, evvalavu, eththanai, entha, endha",
    _IF: "irundha, iruntha, irundhaal, irunthal, vandha, vantha, vandhaal",
    _ASIDE: "paakalam, pakalam, paapom, papom, leavu",
    _FILLER: "ennai, ennaiya, panna, yaarum, yarum, indha, intha, mela, ku mela, romba, "
    "pannalama, pannalaama, naan, "
    "nan, en, enakku, enaku, ennoda, enga veetla, unga, neenga, ninga, ungal, "
    "ungaluku, ungalukku, avanga, avar, ku, kku, la, le, il, dhan, than, thaan, daan, um, "
    "oru, nga, da, dei, pa, ya, vanakkam, vanakam, dhayavu seidhu, thayavu seithu, "
    "thayavu seidhu, neram, nerathula, neratula, konjam, pola, mattum, ippo, ipo, ellam, "
    "ellaam, inga, anga, adhu, athu, idhu, ithu, adha, atha, akka, thambi, paravalla, "
    "paravaillai, kaalai vanakkam, kalai vanakkam, prachanai illa, prachana illa, kaga, "
    "vandhu, vanthu, eppavum, eppo venaalum, yaaravadhu, yaravathu, nalla, "
    "mudiyum, mudiyuma, mudinja, mudincha, aagum, irukku, iruku, iruka, irukka",
    _HAVE: "venum, vendum, veenum, venu",
    _SEND: "vaanga, vanga, vaango, vango, varunga, vaarunga, varungal, vaarungal, varavum, "
    "anuppunga, anupunga, anupu, anuppu, anuppungal, anuppidunga, anupidunga, anuppi vidunga, "
    "anuppavum, anuppi vainga, "
    "kondu vaanga, kondu vanga, konduvaanga, konduvanga, eduthutu vaanga, eduthutu vanga, "
    "eduthuttu vaanga, delivery pannunga, deliver pannunga, delivery pannidunga, "
    "deliver pannidunga, delivery panunga, thirumba vaanga, thirumba vanga, thirumba anuppunga, "
    "marubadiyum anuppunga, marubadiyum vaanga, marupadiyum vaanga, marupadiyum anuppunga, "
    "anuppa mudiyuma, vara mudiyuma, delivery panna mudiyuma, vandhudunga, vanthudunga, "
    "vandhidunga, vanthidunga, vandhurunga, vanthurunga, kondu vandhudunga, "
    # "If you came in the morning, good" is how a wish is said politely.
    "vandha nalladhu, vandha nallathu, vantha nallathu, vandha nallarkum, vandha nallaarukum, "
    "vandha nalla irukkum, vandhaal nalladhu",
    _GIVE_ME: "kuduthudunga, kodunga, kudunga, kudu, kodukkavum, tharunga, thaanga, thanga",
    _WILL_IT: "varuma, varumaa, vandhuduma, vanthuduma, vandhudumaa, vandhu seruma, "
    "delivery aaguma, delivery varuma",
    _WILL_I_GET: "kidaikuma, kidaikkuma",
    _MOVE: "vaa, varalam, "
    "varalaam, varalama, varalaama, varuveenga, varuvinga, varuvingala, varuveengala, "
    "vara, anuppuveenga, kondu, "
    "veedu, veetla, veettula, veetula, veetuku, veettukku, veetukku, veettil, veetil, "
    "irupen, iruppen, irupom, iruppom, iruken, irukken, irukkom, irukom, iruppaanga, "
    "irupanga, irukkanga, irukanga, delivery panna, deliver panna, marubadiyum, marupadiyum, "
    "thirumba",
    _AWAY: "velila, veliya, velaiya, oorla illa, oorla illai, oorla irukka maaten, velila poren, "
    "veliya poren",
    _VAGUE: "oorla, seekiram, sikiram, seekram, sekiram, late ah, udane, "
    "vera naal, vera nal, apram, munnadi, munadi, mathunga, maathunga, time mathunga, "
    "maathi kudunga, mathi kudunga, maathi kodunga, maathidunga, mathidunga",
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
    _LET_BE: _each(
        "thontharavu, thondharavu, thontaravu, thondaravu, thollai, tholla, disturb",
        "pannadheenga, pannadhinga, pannatheenga, pannathinga, pannadinga, pannadhe, "
        "panna vendam, panna vendaam, pannadheergal, seiyadheenga, seiyadheergal, "
        "kudukadheenga, kudukadhinga",
    ),
    _ABUSE: "muttal, muttaal, muttalgal, muttaalgal, loosu, loose ah, paithiyam, paithiyama, "
    "paithiyakaran, waste fellow, waste fellows, arivu illaya, ariviliya, arivillaya, "
    "summa summa message, summa summa msg, thiruppi thiruppi message, poda, nonsense fellow, "
    "payanatra, payanatravargal, udhavakkarai, udavakkarai, useless fellow, "
    "madaya, madaiya, madayan, madaiyan, naaye, erumai, erumamadu, kazhudhai, kaludhai, "
    "kazhutha, thirudan, thirudanga, thirudargal, thiruttu pasanga, thiruttu, ayokkiyan, "
    "ayokiyan, kirukkan, kirukku, mokka, muttapaya, kevalam, kevalama, vekkama illaya, "
    "vetkama illaya, vetti pasanga, loosu paya, loosu payale, mental, mentala, poda loosu, "
    "arive illaya, vaaya moodu, vaya moodu, po da, waste paya, dubakoor, dubakur, fraud pasanga",
    _ADDRESS: "mugavari, mukavari, vilasam",
    _WRONG: "thappu, thavaru, thappa irukku, thapa iruku, sariyilla, seri illa, sari illa, "
    "sari illai, seriya illa, thavarana, thappana",
    _CHANGE: "maathalam, maatralam, "
    "maathanum, mathanum, maatha, maatra, puthu, pudhu, pudhiya, maariduchu, maarudhu, "
    "maarirukku, maththanum, change pannanum, change pannunga, maaththanum, maathidunga",
    _HUMAN: "yaarkittayavadhu pesanum, yaaravadhu kitta pesanum, pesanum, pesa vendum, "
    "pesa mudiyuma, manushan kitta, aalu kitta pesanum, agent kitta pesanum, "
    "manager kitta pesanum, manithan kitta, oru aal kitta pesanum, yaar kittayavathu pesanum",
    _RETURN: "thirumba eduthukonga, thirumba eduthukongo, thirumba eduthukko, "
    "thirumba eduthukkonga, thirumba eduthutu ponga, thirumba eduthuttu ponga, "
    "thirupi eduthukonga, thiruppi eduthukonga, "
    "thirupi eduthutu ponga, return eduthukonga, "
    "order venda, order vendam, order vendaam, parcel venda, parcel vendam, "
    "delivery venda, delivery vendam, cancel pannunga, cancel pannidunga, cancel panidunga, "
    "thiruppi anuppalam, return pannalam, cancel pannalam, "
    "return pannunga, return pannidunga, thiruppi anuppunga, thiruppi edunga, "
    "enakku venda, enakku vendam, enaku venda, enaku vendam, idhu venda, ithu vendam, ithu venda, "
    "cancel pannanum, return pannanum",
    _NOT_ORDERED: "order pannala, order pannalai, order pannave illa, order panave illa, "
    "order pannavillai, order panala, order pannale, order pannaliye, order seiyala, "
    "order seyyala, order seiyavillai, order podala, order pottathu illa, order kudukala, "
    "order kudukkala, naan vaangala, nan vangala, enoda order illa, ennoda order illa, "
    "en order illa, ennodathu illa, ennodadhu illa, enodathu illa, ennoda parcel illa, "
    "en parcel illa, enoda parcel illa",
    _PAY_ONLINE: "online la pay, onlinela pay, online la panam, online payment pannalama, "
    "online la kattaren, online la katren, online la kattidaren, online la kattuven, "
    "onlinela kattaren, onlinela katren, online la pannidaren, online la pannaren, "
    "online pannidaren, online pannidunga, online la pay pannaren, upi la pannaren, "
    "upi la pay, upi pannaren, upi pannidaren, upi la anuparen, gpay pannaren, gpay pannidaren, "
    "gpay la, gpay panren, card la pay, card la kattaren, card la, link anuppunga, "
    "link anupunga, link anupu, link kudunga, payment link anuppunga",
    _THING: "location anuppunga, location anupunga, otp anuppunga",
    _NEAR: "arugil, arugile, aruge, arukil, arugula, pakkathula, pakkathil, pakkathile, "
    "pakathula, pakkam, ethiril, edhiril, ethire, edhire, ethirla, ethirula, edhirla, pinnadi, "
    "pinnaadi, pinpuram",
    _GUARD: "security kitta, securitykitta, security ta, watchman kitta, watchmankitta, "
    "guard kitta, reception la, receptionla, reception kitta, kaavalali, kavalali, kaavalaali, "
    "kaavalaalikitta, security anna",
    _OTHER_PERSON: "pakkathu veedu, pakkathu veetla, pakkathu veettula, pakkathu veetula, "
    "pakkathu veetuku, pakkathu veetukku, pakkathu veettukku, pakkathu veetu, pakkathu veetil, "
    "pakkathu veettil, pakkathu veetukarar, pakkathu veetukaranga, pakkathu veetu kaaranga, "
    "pakathu veetla, pakathu veedu, pakathu veetuku, edhir veetla, ethir veetla, ethir veedu, "
    "maadi veetla, keezh veetla, nanban, nanban kitta, friend kitta, neighbour kitta, "
    "house owner kitta, owner kitta",
    _LEAVE: "vainga, vaiyunga, vaiyungal, vaikkavum, vachidunga, vechidunga, vachudunga, "
    "vechudunga, vitudunga, vittudunga, vitrunga, vittutu ponga, vechitu ponga, vachitu ponga, "
    "vachuttu ponga, vechuttu ponga, vachutu ponga, pottutu ponga, podunga",
    _SPOT: "vaasal, vasal, vaasalla, vasalla, vaasalil, vaasal la, vasal la, kadaila, kadaiyil, "
    "kadai la, kadaiyila, kathavu, kadhavu, kathavu kitta, gate la, door la, velila, veliya",
    _ODD: "bell adikkadhinga, bell adikadinga, bell adikka vendam, bell adinga, bell adikavum, "
    "bell adichitu, chillarai, chillarai kondu vaanga, sillarai, sillarai kondu vaanga, "
    "change kondu vaanga, change eduthutu vaanga, bathirama kondu vaanga",
    _TOPIC: "epdi irukeenga, epdi irukinga, epdi irukkinga, epdi irukkeenga, eppadi irukkeenga, "
    "eppadi irukinga, eppadi irukkinga, eppadi irukeenga, epdi iruka, epdi irukka, "
    "eppadi irukka, eppadi iruka, epdi irukka da, nalama, nallama, nalla irukingala, "
    "nalla irukeengala, sowkiyama, soukiyama, saptingala, sapteengala, saptiya, saaptiya, "
    "saaptingala, saapteengala, saptacha, saaptacha, enna panreenga, enna panringa, enna panra, "
    "enna panringa ippo, enna pannitu irukeenga, enna pannitu irukinga, enna seiringa, "
    "enna pandringa, enna vishayam, enna news, neenga yaar, neenga yaaru, neenga yaru, "
    "yaar neenga, yaaru neenga, yaru neenga, nee yaar, nee yaaru, nee yaru, yaar nee, "
    "yaaru nee, yaar pesurathu, yaaru pesuradhu, yaar pesuradhu, yaar idhu, yaaru idhu, "
    "unga peru, unga per, un peru, un per, unga pera, ungal peyar, peru enna, per enna, "
    "neenga robot ah, robot ah, robota, manushana, neenga manushana, bot ah, "
    "endha ooru, entha ooru, kalyanam pannikalama, "
    "match yaaru, yaaru jeichanga, yaar jeichanga, yaaru jeichadhu, yaar jeyichanga, "
    "yaaru jeipanga, yaar jeyipaanga, score enna, score sollu, score sollunga, "
    "vaanilai, vaanila, mazhai, mazhai varuma, mazhai peiyuma, mazhai peyyuma, "
    "veyil, veyyil, kulir, puyal, "
    "joke sollu, joke sollunga, kadi joke, kadhai sollu, kathai sollu, kadhai sollunga, paattu, "
    "pattu paadu, paattu paadu, paadu, paadunga, paadal, kavithai sollu, vidukathai, "
    "padam eppadi, padam epdi, pudhu padam, puthu padam, padam paakalama, padam paathacha, "
    "padam pathiya, "
    "arasiyal, therthal, muthalvar, mudhalvar, mudhalamaichar, pradhamar, pirathamar, "
    "yaaruku vote, yaarukku ottu, katchi, thalainagaram, "
    "samayal, samaiyal, epdi seivadhu, eppadi seivathu, epdi samaikanum, eppadi samaikanum, "
    "epdi samaikradhu, eppadi samaippathu, veettu paadam, veetu paadam, kanakku podu, "
    "paritchai, pariksai, thervu eppo, result eppo, "
    "kadan, kadan venum, loan venum, loan kidaikuma, vatti, vatti evlo, panam sambadhikka, "
    "velai venum, vela venum, velai kidaikuma, vela kidaikuma, velai vaippu, velaivaippu, "
    "velai irukka, job irukka, job venum, "
    "rasi palan, raasi palan, rasipalan, raasipalan, jathagam, jadhagam, josiyam, jothidam, "
    "enakku eppo kalyanam, seithigal, inniku news, time enna, mani enna, ippo mani enna, "
    "thangam vilai, petrol vilai, ticket book pannu, ticket book pannunga, recharge pannu, "
    "recharge pannunga",
    _one(Kind.UNKNOWN): "puriyala varala, message varala, msg varala, otp varala, link varala, "
    "naan varala, nan varala, sms varala",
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
    _MONTH_END: "மாத கடைசி, மாத கடைசியில், மாத இறுதியில், மாசக் கடைசி, மாச கடைசி, மாச கடைசில, மாசக் கடைசில",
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
    _CAME: "வந்தார், வந்தார்கள், வந்தாங்க, வந்தது, வந்துச்சு, வந்தீங்க, வந்தீர்கள்",
    _NOT_CAME: "வரவில்லை, வரலை, வரல, வர்ல, வரலையே, வரவில்லையே, வரவே இல்லை, வரவேயில்லை, வரவே இல்ல, "
    "அழைக்கவில்லை, அழைக்கவே இல்லை, கால் பண்ணல, கால் பண்ணலை, போன் பண்ணல, போன் பண்ணலை, "
    "கால் செய்யவில்லை, போன் செய்யவில்லை, கால் பண்ணவே இல்லை, போன் பண்ணவே இல்லை, "
    "டெலிவரி முயற்சி செய்யவில்லை, டெலிவரி ஆகவில்லை, டெலிவரி செய்யவில்லை",
    _PAST: "நேற்று, நேத்து, நேத்திக்கு, இருந்தேன், இருந்தோம், செய்யவில்லை, பண்ணல, பண்ணலை, "
    "கிடைக்கவில்லை, கிடைக்கல, போனது",
    _QUESTION: "என்ன, ஏன், எப்போ, எப்போது, எப்படி, யார், எங்கே, எங்க, எவ்வளவு, எத்தனை, எந்த, எப்ப, யாரு",
    _IF: "இருந்தால், இருந்தா, வந்தால், வந்தா, ஒருவேளை, முடிந்தால்",
    _GREETS: "இனிய",
    _ASIDE: "பார்க்கலாம், பாக்கலாம், பார்ப்போம், சந்திப்போம், லீவு, விடுமுறை",
    _FILLER: "என்னை, எங்களை, பண்ண, செய்ய, யாரும், மேல், மேல, ரொம்ப, கட்டணும், செலுத்தலாமா, "
    "பண்ணலாமா, செய்யலாமா, "
    "நான், என், "
    "எனக்கு, என்னோட, என்னுடைய, எங்கள், எங்க வீட்டு, நீங்கள், நீங்க, உங்கள், "
    "உங்களுக்கு, அவர், அவர்கள், அவங்க, ஒரு, தான், மட்டும், வணக்கம், தயவு செய்து, தயவுசெய்து, "
    "ப்ளீஸ், பிளீஸ், சார், மேடம், நேரம், நேரத்தில், நேரத்துல, கொஞ்சம், இப்போ, இப்போது, எல்லாம், "
    "இங்கே, அங்கே, அது, இது, அதை, இதை, இந்த, அந்த, அண்ணா, அக்கா, தம்பி, பரவாயில்லை, "
    "காலை வணக்கம், மாலை வணக்கம், எப்போதும், எப்ப வேணும்னாலும், எப்போது வேண்டுமானாலும், "
    "முடியும், முடியுமா, இருக்கு, இருக்கிறது, இருக்கும், பா, ங்க, போல, வந்து, "
    "அன்று, என்று, உள்ள, க்கு, ஹலோ, ஹாய், பிரச்சனை இல்லை, பிரச்சினை இல்லை, குள்ள, யாராவது",
    _HAVE: "வேண்டும், வேணும், வேண்டுமே",
    _SEND: "வந்தா நல்லது, வந்தால் நல்லது, வந்தா நல்லா இருக்கும், வந்தா நல்லாருக்கும், வந்துடுங்க, "
    "வந்திடுங்க, வந்துவிடுங்கள், வாங்க, வாருங்கள், வாருங்க, வரவும், வா, வரணும், வர வேண்டும், வர முடியுமா, அனுப்புங்க, "
    "அனுப்புங்கள், அனுப்பவும், அனுப்பு, அனுப்பிடுங்க, அனுப்பி வைங்க, அனுப்பி வையுங்கள், "
    "அனுப்பிவிடுங்கள், அனுப்பி விடுங்கள், அனுப்ப வேண்டும், அனுப்பணும், அனுப்ப முடியுமா, "
    "கொண்டு வாங்க, கொண்டு வாருங்கள், கொண்டு வரவும், கொண்டுவாங்க, எடுத்துட்டு வாங்க, "
    "டெலிவரி செய்யுங்கள், டெலிவரி பண்ணுங்க, டெலிவரி செய்யவும், டெலிவரி செய்யுங்க, "
    "டெலிவரி பண்ணிடுங்க, டெலிவரி வேண்டும், டெலிவரி வேணும், டெலிவரி செய்ய முடியுமா, "
    "திரும்ப வாங்க, மீண்டும் வாருங்கள், மீண்டும் அனுப்புங்கள், மறுபடியும் வாங்க, "
    "மறுபடியும் அனுப்புங்க",
    _GIVE_ME: "தாங்க, தாருங்கள், தரவும், கொடுக்கவும்",
    _ARRIVES: "வரும்",
    _WILL_IT: "வருமா, வந்துடுமா, வந்துவிடுமா, வந்திடுமா, வந்து சேருமா",
    _WILL_I_GET: "கிடைக்குமா",
    _PARCEL: "டெலிவரி, டெலிவரியை, டெலிவர், ஆர்டர், ஆர்டரை, ஆர்டரைத், பார்சல், பார்சலை, கூரியர், பொருள், பொருளை, "
    "டெலிவரி பாய், டெலிவரி ஆள், டெலிவரி பையன்",
    _MOVE: "வரலாம், வரலாமா, வருவீங்களா, வருவீர்களா, வருவீங்க, வர, அனுப்பி, அனுப்ப, கொண்டு, வீடு, "
    "வீட்டில், வீட்டுல, வீட்ல, வீட்டுக்கு, வீட்டிற்கு, இருப்பேன், இருப்போம், இருக்கேன், "
    "இருக்கிறேன், இருக்கோம், இருப்பாங்க, இருப்பார்கள், மீண்டும், மறுபடியும், திரும்ப",
    _AWAY: "வெளியே, வெளியில், வெளில, ஊர்ல இல்ல, ஊர்ல இல்லை, ஊரில் இல்லை, ஆபீஸ், ஆஃபீஸ், பிஸி",
    _VAGUE: "ஊரில், ஊர்ல, மாத்தி கொடுங்க, மாத்தி குடுங்க, மாத்திடுங்க, "
    "சீக்கிரம், உடனே, விரைவில், தாமதமாக, பிறகு, வேறு நாள், வேற நாள், "
    "முன்னாடி, மாத்துங்க, லேட்டா, நேரத்தை மாற்ற",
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
    "திரும்ப திரும்ப மெசேஜ், பைத்தியக்காரன், வீண், மடையன், மடையா, மடையர்கள், நாயே, எருமை, "
    "எருமை மாடு, கழுதை, திருடன், திருடர்கள், திருடனுங்க, திருட்டு பசங்க, திருட்டு, அயோக்கியன், "
    "அயோக்கியர்கள், கிறுக்கன், கிறுக்கு, கேவலம், கேவலமான, வெட்கமா இல்லையா, வெட்கமாக இல்லையா, "
    "வாயை மூடு, மோசமான சேவை, மோசடி கும்பல், ஏமாற்றுக்காரர்கள், ஏமாத்துக்காரங்க, வெட்டி பசங்க, "
    "போடா லூசு, மெண்டல், முட்டாப்பய, பயனற்ற சேவை, பயனற்ற, பயனற்றவர்கள், பயனற்றவர், பயனற்றவன், "
    "பயனற்றது, "
    "பயனில்லாத, பயனில்லாதவர்கள், உபயோகமற்ற, உபயோகமில்லாத, உதவாக்கரை, உருப்படாத",
    _LET_BE: _each("தொந்தரவு, தொல்லை, டிஸ்டர்ப்", _TAMIL_DO_NOT_DO),
    _ADDRESS: "முகவரி, முகவரியை, அட்ரஸ், விலாசம், முகவரிக்கு, பின்கோடு, அட்ரஸை, முகவரியில்",
    _WRONG: "தவறு, தவறான, தப்பு, தப்பா, தவறாக, தப்பான, சரியில்லை, சரி இல்லை, சரியாக இல்லை, "
    "சரியில்ல, சரி இல்ல, தப்பா இருக்கு",
    _CHANGE: "மாற்றலாம், மாத்தலாம், "
    "மாற்ற, மாற்றவும், மாற்றுங்கள், மாத்தணும், மாத்த, மாற்றம், மாறிடுச்சு, மாறிவிட்டது, "
    "புதிய, புது, மாற்றணும், மாற்ற வேண்டும், வேறு, வேற, மாறியுள்ளது",
    _AGENT: "ஏஜெண்ட், ஏஜென்ட், எஜெண்ட், மேனேஜர்",
    _HUMAN: "மனிதரிடம், மனிதருடன், யாரிடமாவது பேச, யாரிடமாவது பேசணும், பேசணும், பேச வேண்டும், "
    "பேசனும், பேச முடியுமா, கஸ்டமர் கேர், ஒருவரிடம் பேச, ஆளிடம் பேச, மனிதரிடம் பேச, "
    "மனிதரிடம் பேச வேண்டும், யார்கிட்டயாவது பேசணும், யாரிடமாவது பேச வேண்டும், வாடிக்கையாளர் சேவை",
    _RETURN: "திரும்ப எடுத்துக்கோங்க, திரும்ப எடுத்துக்கங்க, திரும்ப எடுத்துட்டு போங்க, "
    "திருப்பி எடுத்துட்டு போங்க, ரிட்டர்ன் எடுத்துக்கோங்க, "
    "திருப்பி அனுப்பலாம், ரத்து செய்யலாம், "
    "ரத்து, ரத்து செய்து, ரத்து செய்யுங்கள், ரத்து செய்யவும், ரத்து பண்ணுங்க, கேன்சல், "
    "கேன்சல் பண்ணுங்க, கேன்சல் பண்ணிடுங்க, கேன்சல் செய்யுங்கள், ரிட்டர்ன், திருப்பி அனுப்பு, "
    "திருப்பி அனுப்புங்கள், திருப்பி அனுப்புங்க, திருப்பி எடுத்துக்கோங்க, ரத்து செய்",
    _NOT_ORDERED: "ஆர்டர் செய்யவில்லை, ஆர்டர் பண்ணல, ஆர்டர் பண்ணலை, ஆர்டர் பண்ணவே இல்லை, "
    "ஆர்டர் செய்யவே இல்லை, ஆர்டர் பண்ணவில்லை, ஆர்டர் செய்யல, ஆர்டர் செய்யலை, ஆர்டர் செய்ததில்லை, "
    "ஆர்டர் கொடுக்கவில்லை, ஆர்டர் கொடுக்கல, ஆர்டர் போடல, ஆர்டர் போடவில்லை, ஆர்டரே பண்ணல, "
    "ஆர்டரே செய்யவில்லை, நான் வாங்கவில்லை, நான் வாங்கல, என் ஆர்டர் இல்லை, என்னுடைய ஆர்டர் இல்லை, "
    "என்னோட ஆர்டர் இல்லை, என்னுடையது இல்லை, என்னுடையது அல்ல, என்னோடது இல்லை, இது என்னுடையதல்ல, "
    "என் பார்சல் இல்லை, என்னுடைய பார்சல் இல்லை, என் ஆர்டர் அல்ல, என்னுடைய ஆர்டர் அல்ல",
    (*_NAHI, *_RETURN): "ஆர்டர் வேண்டாம், பார்சல் வேண்டாம், வேண்டாம் ஆர்டர், டெலிவரி வேண்டாம், "
    "எனக்கு வேண்டாம், இது வேண்டாம், ஆர்டர் வேணாம், பார்சல் வேணாம், எனக்கு வேணாம், இது வேணாம், "
    "பொருள் வேண்டாம், டெலிவரி வேணாம், இந்த ஆர்டர் வேண்டாம், தேவையில்லை, தேவை இல்லை",
    _PAY_ONLINE: "யூபிஐ, யுபிஐ, ஜிபே, கூகுள் பே, போன்பே, பேடிஎம், ஆன்லைன் பேமெண்ட், "
    "ஆன்லைனில் பணம், ஆன்லைனில் கட்ட, ஆன்லைன்ல பே, ப்ரீபெய்ட், ஆன்லைனில் செலுத்த, "
    "ஆன்லைனில் கட்டுகிறேன், ஆன்லைனில் கட்டறேன், ஆன்லைன்ல கட்டறேன், ஆன்லைன்ல கட்டுறேன், "
    "ஆன்லைனில் கட்டிவிடுகிறேன், ஆன்லைன்ல கட்டிடறேன், ஆன்லைனில் செலுத்துகிறேன், "
    "ஆன்லைனில் கட்டலாமா, ஆன்லைனில் செலுத்தலாமா, ஆன்லைன்ல பண்றேன், ஆன்லைனில் பண்றேன், "
    "ஆன்லைனில் கட்டணும், ஆன்லைனில் கட்டுவேன், ஆன்லைனில் செலுத்த வேண்டும், யூபிஐ மூலம், "
    "யுபிஐ மூலம், ஜிபே பண்றேன், ஜிபே மூலம், லிங்க் அனுப்புங்க, லிங்க் அனுப்புங்கள், "
    "லிங்க் அனுப்பு, "
    "லிங்க் கொடுங்க, பேமெண்ட் லிங்க், கார்டில், கார்டுல, கார்டு மூலம், கார்டில் கட்ட, "
    "ஆன்லைன் பேமெண்ட் பண்றேன்",
    _THING: "மெசேஜ், செய்தி, ஓடிபி, லிங்க், போட்டோ, பில், ரசீது, நம்பர், எண், லொகேஷன் அனுப்புங்க",
    _NEAR: "அருகில், அருகிலே, அருகே, அருகாமையில், பக்கத்தில், பக்கத்துல, பக்கத்திலே, பக்கம், "
    "எதிரில், "
    "எதிரே, எதிர்ல, எதிர்புறம், பின்னால், பின்னாடி, பின்புறம், பின்னே",
    _GUARD: "செக்யூரிட்டி, செக்யூரிட்டியிடம், செக்யூரிட்டிகிட்ட, செக்யூரிட்டி கிட்ட, "
    "செக்யூரிட்டிக்கிட்ட, "
    "செக்யூரிடி, செக்யூரிடியிடம், செக்யூரிட்டிய, வாட்ச்மேன், வாட்ச்மேனிடம், வாட்ச்மேன்கிட்ட, "
    "வாட்ச்மேன் கிட்ட, காவலாளி, காவலாளியிடம், காவலாளிகிட்ட, காவலாளி கிட்ட, பாதுகாவலர், "
    "பாதுகாவலரிடம், ரிசெப்ஷன், ரிசப்ஷன், ரிசெப்ஷனில், ரிசப்ஷனில், வரவேற்பறையில், வரவேற்பறை",
    _OTHER_PERSON: "பக்கத்து வீடு, பக்கத்து வீட்டில், பக்கத்து வீட்டுல, பக்கத்து வீட்ல, "
    "பக்கத்து வீட்டுக்கு, பக்கத்து வீட்டிற்கு, பக்கத்து வீட்டு, பக்கத்து வீட்டுக்காரர், "
    "பக்கத்து வீட்டுக்காரரிடம், பக்கத்து வீட்டாரிடம், பக்கத்து வீட்டுக்காரங்க, "
    "பக்கத்து வீட்டுக்காரங்ககிட்ட, எதிர் வீட்டில், எதிர் வீட்டுல, எதிர் வீட்ல, மாடி வீட்டில், "
    "கீழ் வீட்டில், அண்டை வீட்டாரிடம், நண்பர், நண்பரிடம், நண்பன், நண்பனிடம், நண்பன்கிட்ட, "
    "வீட்டு உரிமையாளரிடம், வேலைக்காரியிடம்",
    _LEAVE: "வைங்க, வையுங்கள், வைக்கவும், வச்சிடுங்க, வச்சுடுங்க, வெச்சிடுங்க, வைத்துவிடுங்கள், "
    "வைத்து விடுங்கள், வைத்துவிட்டு செல்லுங்கள், வைத்துவிட்டு போங்கள், வச்சுட்டு போங்க, "
    "வச்சிட்டு போங்க, விட்டுடுங்க, விட்டுவிடுங்கள், விட்டு செல்லுங்கள், விட்டுட்டு போங்க, போடுங்க, "
    "போட்டுட்டு போங்க, ஒப்படைக்கவும், ஒப்படையுங்கள்",
    _SPOT: "கதவு, கதவில், கதவு பக்கத்தில், வாசல், வாசலில், வாசல்ல, வாசலிலே, கடை, கடையில், கடைல, "
    "கேட், கேட்டில், வெளியே, வெளியில், மாடியில்",
    _ODD: "பெல் அடிக்காதீங்க, பெல் அடிக்க வேண்டாம், பெல் அடிங்க, பெல் அடிக்கவும், "
    "மணி அடிக்காதீங்க, "
    "மணி அடிக்க வேண்டாம், மணி அடிக்காதீர்கள், சில்லறை கொண்டு வாங்க, சில்லறை கொண்டு வாருங்கள், "
    "சில்லறை, கதவை தட்டுங்க, கதவை தட்டுங்கள், கதவை தட்ட வேண்டாம்",
    _TOPIC: "எப்படி இருக்கீங்க, எப்படி இருக்கிறீர்கள், எப்படி இருக்க, எப்படி இருக்கே, நலமா, "
    "நல்லா இருக்கீங்களா, சௌக்கியமா, சாப்பிட்டீங்களா, சாப்டீங்களா, சாப்பிட்டீர்களா, சாப்பிட்டாச்சா, "
    "என்ன பண்றீங்க, என்ன பண்ற, என்ன செய்கிறீர்கள், என்ன செய்றீங்க, என்ன விஷயம், "
    "நீங்க யார், நீங்க யாரு, நீங்கள் யார், நீ யார், நீ யாரு, யார் நீங்க, யார் நீங்கள், யார் நீ, "
    "யாரு நீங்க, யார் பேசுறது, யார் இது, இது யார், உங்க பேர், உங்க பேரு, உங்க பெயர், உங்கள் பெயர், "
    "உன் பெயர், உன் பேர், உன் பேரு, நீங்க ரோபோவா, நீங்கள் ரோபோவா, ரோபோவா, நீங்க மனுஷனா, "
    "நீங்கள் மனிதரா, "
    "கிரிக்கெட், மேட்ச், ஸ்கோர், கால்பந்து, ஐபிஎல், யார் ஜெயிச்சாங்க, யார் வென்றார்கள், "
    "யார் ஜெயித்தது, யார் வெல்வார்கள், யார் ஜெயிப்பாங்க, உலக கோப்பை, உலகக் கோப்பை, "
    "வானிலை, மழை, மழை வருமா, மழை பெய்யுமா, வெயில், வெப்பநிலை, குளிர், புயல், "
    "ஜோக், ஜோக் சொல்லு, நகைச்சுவை, கதை, கதை சொல்லு, கதை சொல்லுங்க, பாட்டு, பாடல், பாடு, பாடுங்க, "
    "பாட்டு பாடு, கவிதை சொல்லு, விடுகதை, "
    "படம், படங்கள், திரைப்படம், சினிமா, நடிகர், நடிகை, "
    "அரசியல், தேர்தல், முதல்வர், முதலமைச்சர், பிரதமர், கட்சி, ஓட்டு, வாக்கு, தலைநகரம், "
    "சமையல், எப்படி சமைப்பது, சமைப்பது எப்படி, செய்வது எப்படி, பிரியாணி, "
    "வீட்டுப்பாடம், ஹோம்வொர்க், தேர்வு, பரீட்சை, "
    "கடன், லோன், வட்டி, காப்பீடு, லாட்டரி, "
    "வேலை வேண்டும், வேலை வேணும், வேலை கிடைக்குமா, வேலை இருக்கா, வேலைவாய்ப்பு, வேலை வாய்ப்பு, "
    "ராசிபலன், ராசி பலன், ஜாதகம், ஜோசியம், ஜோதிடம், எனக்கு எப்போ கல்யாணம், "
    "இன்றைய செய்தி, இன்றைய செய்திகள், செய்திகள் என்ன, மணி என்ன, இப்போ மணி என்ன, நேரம் என்ன, "
    "தங்கம் விலை, பெட்ரோல் விலை, ரீசார்ஜ், டிக்கெட் புக்",
    _one(Kind.UNKNOWN): "மெசேஜ் வரவில்லை, மெசேஜ் வரல, மெசேஜ் வரலை, ஓடிபி வரவில்லை, ஓடிபி வரல, "
    "லிங்க் வரவில்லை, லிங்க் வரல, நான் வரவில்லை, நான் வரல",
    _PAY: "பணம், காசு, பேமெண்ட், கட்டணம், கட்டணத்திற்கு, கட்டணத்துக்கு",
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
