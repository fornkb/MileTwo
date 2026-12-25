/* The fixed words on the customer's phone, in the four languages we write. */

import type { Language } from "../api/types";

type Words = Record<Language, string>;

export const PHONE = {
  auto: { en: "Automatic replies", "hi-Latn": "Automatic jawab", hi: "अपने आप भेजे गए जवाब", ta: "தானியங்கி பதில்கள்" },
  person: { en: "A person is answering", "hi-Latn": "Team se koi jawab de raha hai", hi: "टीम से कोई जवाब दे रहा है", ta: "குழுவிலிருந்து ஒருவர் பதிலளிக்கிறார்" },
  write: { en: "Type a message", "hi-Latn": "Message likhein", hi: "संदेश लिखें", ta: "செய்தியை எழுதுங்கள்" },
  send: { en: "Send", "hi-Latn": "Bhejein", hi: "भेजें", ta: "அனுப்பு" },
  check: { en: "Checking with the courier. Not booked yet.", "hi-Latn": "Courier se confirm ho raha hai. Abhi book nahi hua.", hi: "कूरियर से पुष्टि हो रही है। अभी तय नहीं हुआ।", ta: "கூரியரிடம் உறுதி செய்கிறோம். இன்னும் பதிவாகவில்லை." },
  has: { en: "The courier has this", "hi-Latn": "Courier ke paas yeh darj hai", hi: "कूरियर के पास यह दर्ज है", ta: "கூரியரிடம் இது பதிவாகியுள்ளது" },
  stop: { en: "Stop messages", "hi-Latn": "Messages band karein", hi: "संदेश बंद करें", ta: "செய்திகளை நிறுத்து" },
  sure: { en: "Stop all messages? This cannot be undone here.", "hi-Latn": "Saare messages band karein? Yahan se wapas chalu nahi honge.", hi: "सारे संदेश बंद करें? यहाँ से वापस चालू नहीं होंगे।", ta: "எல்லா செய்திகளையும் நிறுத்தவா? இங்கே மீண்டும் தொடங்க முடியாது." },
  keep: { en: "Keep them", "hi-Latn": "Rehne dein", hi: "रहने दें", ta: "வேண்டாம்" },
  over: { en: "Messages are off. You will not hear from us here again.", "hi-Latn": "Messages band hain. Yahan aur message nahi aayega.", hi: "संदेश बंद हैं। यहाँ और संदेश नहीं आएगा।", ta: "செய்திகள் நிறுத்தப்பட்டன. இங்கே இனி செய்தி வராது." },
  day: { en: "Pick a day", "hi-Latn": "Din chunein", hi: "दिन चुनें", ta: "நாளைத் தேர்ந்தெடுக்கவும்" },
  time: { en: "Pick a time", "hi-Latn": "Samay chunein", hi: "समय चुनें", ta: "நேரத்தைத் தேர்ந்தெடுக்கவும்" },
  // The approved design had the next ones in English only.
  writing: { en: "Writing", "hi-Latn": "Likh rahe hain", hi: "लिख रहे हैं", ta: "எழுதுகிறோம்" },
  unsent: { en: "Not sent.", "hi-Latn": "Nahi gaya.", hi: "नहीं भेजा गया।", ta: "அனுப்பப்படவில்லை." },
  again: { en: "Send again", "hi-Latn": "Phir se bhejein", hi: "फिर से भेजें", ta: "மீண்டும் அனுப்பு" },
  trying: { en: "We keep trying.", "hi-Latn": "Hum koshish kar rahe hain.", hi: "हम कोशिश कर रहे हैं।", ta: "தொடர்ந்து முயற்சிக்கிறோம்." },
  used: { en: "The sample messages are used up.", "hi-Latn": "Sample messages khatam ho gaye.", hi: "नमूना संदेश समाप्त हो गए।", ta: "மாதிரி செய்திகள் முடிந்துவிட்டன." },
  offline: { en: "No connection.", "hi-Latn": "Connection nahi hai.", hi: "कनेक्शन नहीं है।", ta: "இணைப்பு இல்லை." },
} satisfies Record<string, Words>;

/** The script tells the language of one message. The chat may have changed its language since. */
export function langOf(text: string, chat: Language): Language {
  if (/[\u0900-\u097f]/.test(text)) return "hi";
  if (/[\u0b80-\u0bff]/.test(text)) return "ta";
  return chat === "hi-Latn" ? chat : "en";
}
