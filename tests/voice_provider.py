"""Subset of Twilio Calls and TwiML Gather. No socket transport or public endpoint."""

import base64
import hmac
import secrets
from dataclasses import dataclass
from urllib.parse import parse_qs
from uuid import UUID, uuid4
from xml.etree.ElementTree import Element, SubElement, tostring

import httpx

from app.core.rules import Reattempt
from app.language.types import Language

ACCOUNT = "AC" + "0" * 32
ENDPOINT = f"https://api.twilio.com/2010-04-01/Accounts/{ACCOUNT}/Calls.json"
BASE = "https://simulation.invalid"
FROM = "client:localdesk"
END = "<Response><Hangup /></Response>"


@dataclass(frozen=True)
class Script:
    locale: str
    menu: str
    confirm: str
    options: str

    def say(self, day: str, slot: str = "") -> str:
        return (self.confirm if slot else self.menu).format(day=day, slot=slot) + " " + self.options


SCRIPTS = {
    Language.ENGLISH: Script(
        "en-IN",
        "Delivery on {day}. Press 1 for morning or 2 for evening.",
        "{day}, {slot}. Press 5 to confirm delivery.",
        "7 to repeat, 0 for staff, 8 to cancel this request, 9 to stop contact.",
    ),
    Language.HINGLISH: Script(
        "hi-IN",
        "{day} ki delivery ke liye subah 1, shaam 2 dabayein.",
        "{day}, {slot}. Delivery confirm karne ke liye 5 dabayein.",
        "Repeat ke liye 7, staff 0, request cancel 8, sampark band karne ke liye 9.",
    ),
    Language.HINDI: Script(
        "hi-IN",
        "{day} की डिलीवरी के लिए सुबह 1 या शाम 2 दबाएँ।",
        "{day}, {slot}। डिलीवरी की पुष्टि के लिए 5 दबाएँ।",
        "फिर सुनने के लिए 7, कर्मचारी के लिए 0, अनुरोध रद्द करने के लिए 8, संपर्क रोकने के लिए 9।",
    ),
    Language.TAMIL: Script(
        "ta-IN",
        "{day} அன்று காலையில் பெற 1, மாலையில் பெற 2 அழுத்தவும்.",
        "{day}, {slot}. விநியோகத்தை உறுதி செய்ய 5 அழுத்தவும்.",
        "மீண்டும் கேட்க 7, ஊழியருக்கு 0, கோரிக்கையை ரத்து செய்ய 8, தொடர்பை நிறுத்த 9.",
    ),
}
TIMES = {
    Language.ENGLISH: ("morning", "evening"),
    Language.HINGLISH: ("subah", "shaam"),
    Language.HINDI: ("सुबह", "शाम"),
    Language.TAMIL: ("காலை", "மாலை"),
}


def prompt(language: Language, choices: tuple[Reattempt, ...], selected: int) -> str:
    day = choices[0].date.strftime("%d-%m-%Y")
    return SCRIPTS[language].say(day, TIMES[language][selected - 1] if selected else "")


def gather(url: str, language: Language, words: str) -> str:
    root = Element("Response")
    listen = SubElement(
        root,
        "Gather",
        input="dtmf",
        numDigits="1",
        timeout="8",
        action=url,
        method="POST",
        actionOnEmptyResult="true",
    )
    SubElement(listen, "Say", language=SCRIPTS[language].locale).text = words
    SubElement(root, "Hangup")
    return tostring(root, encoding="unicode")


def signature(secret: bytes, url: str, form: dict[str, str]) -> str:
    # Twilio's default X-Twilio-Signature for single-valued form POSTs.
    signed = url + "".join(name + form[name] for name in sorted(form))
    return base64.b64encode(hmac.digest(secret, signed.encode(), "sha1")).decode()


class Simulator:
    """Injected only by a test. The test provider retains one call's wire data in memory."""

    def __init__(self) -> None:
        self.secret = secrets.token_bytes(32)
        self.sid = "CA" + uuid4().hex
        self.attempts = 0
        self.fields: dict[str, str] = {}
        self.transport = httpx.MockTransport(self.receive)

    def receive(self, request: httpx.Request) -> httpx.Response:
        self.attempts += 1
        assert request.method == "POST"
        assert str(request.url) == ENDPOINT
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        auth = base64.b64encode(ACCOUNT.encode() + b":" + self.secret.hex().encode()).decode()
        assert hmac.compare_digest(request.headers["authorization"], "Basic " + auth)
        self.fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        return httpx.Response(201, json={"sid": self.sid, "status": "queued"})

    def callback(self, step: str, **fields: str) -> tuple[str, dict[str, str], str]:
        url = self.fields["Url"].removesuffix("answer") + step
        form = {
            "AccountSid": ACCOUNT,
            "CallSid": self.sid,
            "CallStatus": "in-progress",
            "To": self.fields["To"],
            "From": FROM,
            **fields,
        }
        return url, form, signature(self.secret.hex().encode(), url, form)


async def create_call(provider: Simulator, ref: UUID) -> str | None:
    """One request. No fallback transport, redirect, DNS lookup or automatic retry."""
    if type(provider.transport) is not httpx.MockTransport:
        raise TypeError("only the in-process simulator is allowed")
    fields = {
        "To": f"client:synthetic{ref.hex}",
        "From": FROM,
        "Url": f"{BASE}/{ref}/answer",
        "Method": "POST",
        "StatusCallback": f"{BASE}/{ref}/status",
        "StatusCallbackMethod": "POST",
        "StatusCallbackEvent": "completed",
        "Timeout": "20",
    }
    async with httpx.AsyncClient(transport=provider.transport, trust_env=False) as client:
        try:
            result = await client.post(ENDPOINT, data=fields, auth=(ACCOUNT, provider.secret.hex()))
            if result.status_code == 201 and isinstance(result.json(), dict):
                sid = result.json().get("sid")
                if isinstance(sid, str) and sid == provider.sid:
                    return sid
        except (httpx.HTTPError, ValueError):
            pass
    return None
