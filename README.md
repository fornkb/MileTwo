# PhirSe

[Try the live demo](https://phirse-ai.onrender.com) with sample parcels. The first request after 18 minutes idle took about 31 seconds in our test. Please use made-up details.

When a cash-on-delivery attempt fails, the customer can use chat to choose what happens next. They can pick a new delivery day and time slot, correct an address, switch to online payment or request a return. Chat supports English, Hinglish, Hindi and Tamil.

The customer and the operator see the same receipt. It shows **what the customer agreed to**, **what the service sent** and **what the courier confirmed**. A confirmed reattempt means the courier accepted the booking. The parcel may still be in transit.

## How a reattempt works

1. **Choose a slot.** The customer types a preference or taps a reply. The chat shows the exact day and slot for confirmation.
2. **Confirm the details.** A standalone “Hann” or “yess” can confirm the latest offer. A question or condition needs clarification. If the customer changes the day, the earlier offer expires.
3. **Check the courier's answer.** The receipt shows **Checked** when the courier provides evidence. If the connection drops after the request, the case stays unresolved. An operator can check the courier's record again without placing another booking.

Address changes, payment changes and returns each require their own confirmation. **STOP** works even during a handover. The service records the opt-out, acknowledges it once and stops messaging. If a request is already in flight, the service checks its outcome silently.

## At the operator desk

The queue helps staff find parcels that still need a slot, disputed delivery attempts and cases waiting for a person. Opening a case shows the conversation, previous offers, customer decisions and the courier's responses in order.

For new address corrections, the timeline keeps the names of the fields that changed even after the courier refreshes the order. It hides the address values. The timeline also distinguishes a model call from a decision that actually used the model’s answer.

An operator can take over, ask a question and propose a change. Automated replies pause during takeover. The operator still needs the customer's confirmation to submit the change.

Results distinguish recovery actions from final delivery. Delivery and cost remain **Unknown** when the necessary evidence is missing.

## What works today

| Part | Status |
|---|---|
| Chat in English, Hinglish, Hindi and Tamil, with booking, address, payment, return and STOP | Works, tested on this machine with a simulated courier |
| Operator desk, takeover, results, settings, demo parcels | Works, tested in Chrome |
| Test with 300 sample chats (rules only) and 100 harder ones (with and without AI) | Done. Scores, misses and method: [test report](docs/eval-report.md) |
| 50 reserved hard chats | Not run yet. They run once, with the final version |
| Double bookings, crashes, restarts, call limits, STOP in bad moments | Tested, see the same report |
| Cost of a rescue | Calculated once prices are entered. No price is set, so it shows **Unknown** |
| Public deployment | Both judge endpoints enabled. All 8 hosted sandbox scenarios passed on 27 December 2026. See [deployment evidence](docs/HANDOFF.md). |
| Sending the chat link by WhatsApp or SMS | Not built |

## Try both sides

With a sandbox demo key configured, open the home page and select **Try it as the customer**. Choose a slot and confirm it, then open **Operator desk** to compare the receipt with the case history. Each visitor gets five isolated demo parcels. Staff and customer access use separate credentials.

For local use, install Python 3.12, uv 0.11+, Node.js 22.12+ and Docker. Run these commands from the repository root.

```sh
python -m tools.tasks setup
python -m tools.tasks build
python -m tools.tasks dev
```

Open [the local service](http://127.0.0.1:8000). The server starts without an environment file. The demo also needs `DEMO_TMS_API_KEY`, `DEMO_SESSION_SECRET` and the three storage secrets in a local `.env`. [.env.example](.env.example) shows how to make them.

## Privacy and availability

- A private link opens one customer chat. Issuing a replacement invalidates the old link.
- Local rules handle messages first. Optional AI can classify unclear text after masking. Masking can miss unfamiliar names or places. Set `AI_ENABLED=false` to keep messages away from external classifiers. Only the service can authorize actions and select replies.
- The screens were tested locally in Chrome. On 27 December 2026 the hosted demo passed 27 checks against the courier sandbox, including booking, takeover and STOP. A hosted chat reached Gemini. A separate local check reached Groq. The app does not distribute chat links through WhatsApp or SMS.

[Operations and tests](docs/operations.md) · [Runbook](docs/runbook.md) · [Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Courier findings](docs/tms-findings.md) · [AI usage log](docs/ai-usage.md)
