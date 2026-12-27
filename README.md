# PhirSe

[Try the live demo](https://phirse-ai.onrender.com) with sample parcels. Use made-up details. If the free host returns 502 after an idle period, give it a minute and refresh the start page. Check the receipt before repeating a shipment change.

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
| Chat in English, Hinglish, Hindi and Tamil, with booking, address corrections, prepaid requests, returns and STOP | Exercised in the hosted demo and through the judge routes on the courier sandbox |
| Operator desk, takeover, results, settings, demo parcels | Tested in Chrome and through hosted API checks. See [browser limitations](docs/HANDOFF.md). |
| Sample and open evaluations | On `a02366afa5ca`, rules scored 300/300 samples and 98/100 open cases. With free AI enabled the open score was 100/100. See [methods and misses](docs/eval-report.md). |
| 50 reserved synthetic chats | First paired run on `70741b7720ce` scored 44/50 with rules and 46/50 with the classifier enabled. Eight turns used a model. Both runs recorded zero violations in the eight automated safety checks. |
| Outbound calling | Local simulation only. Live dialing is disabled. |
| Double bookings, crashes, restarts, call limits, STOP in bad moments | Tested, see the same report |
| Cost of a rescue | Results shows **Unknown** until prices are set in [server settings](docs/runbook.md#what-a-rescue-costs) through `COST_ASSUMPTIONS`. See the [modeled ₹ per rescue](docs/eval-report.md#modeled-cost-per-rescue) using synthetic prices. |
| Public deployment | Both judge endpoints enabled. All 8 hosted sandbox scenarios passed on 27 December 2026 on `f9fbf17f9f82`. [Release evidence](docs/HANDOFF.md) |
| Sending the chat link by WhatsApp or SMS | Not built |

## Try both sides

Open the [public demo](https://phirse-ai.onrender.com) and select **Try it as the customer**. No login, API key or VPN is needed. Choose a slot and confirm it, then open **Operator desk** to compare the receipt with the case history. Each visitor gets five isolated demo parcels. There is no shared staff password. Separate staff access requires the operator's own server-configured code.

For local use, install Python 3.12, uv 0.11+, Node.js 22.12+ and Docker. Run these commands from the repository root.

```sh
python -m tools.tasks setup
python -m tools.tasks build
python -m tools.tasks dev
```

Open [the local service](http://127.0.0.1:8000). The server starts without an environment file. The demo also needs `DEMO_TMS_API_KEY`, `DEMO_SESSION_SECRET` and the three storage secrets in a local `.env`. [.env.example](.env.example) shows how to make them.

## How to verify a release

Run `python -m tools.tasks check` and `python -m tools.tasks test` from a clean setup. The [operations guide](docs/operations.md) explains the longer gates, including which need private samples or free provider access. The [release handoff](docs/HANDOFF.md) lists tested revisions and remaining limitations.

Run `python -m tools.tasks test tests/test_voice.py` for the local call simulation. The tests intercept a Twilio-format request and exercise signed keypad callbacks in four languages. No phone is dialed. A real rollout would need verified consent, a funded provider account, production callback infrastructure and end-to-end testing. The public chat, desk and judge endpoints remain text-only.

## Privacy and availability

- Two reserved cases booked a different day than expected, one only in rules mode. Review the absolute date and slot before confirming. The safety counters measure different failures and do not establish date accuracy.
- A private link opens one customer chat. Issuing a replacement invalidates the old link.
- Local rules handle messages first. Optional AI can classify unclear text after masking. Masking can miss unfamiliar names or places. Set `AI_ENABLED=false` to keep messages away from external classifiers. Only the service can authorize actions and select replies.
- The hosted demo reached Gemini. Local tests reached Groq. Hosted provider failover is unverified. Chrome checks included phone emulation. No physical phone or native-speaker review has been recorded.

## AI assistance

I used Claude Code and Codex to implement features, write tests, investigate failures and draft documentation. I chose the audit priorities, approved the design and reviewed the code, tests and docs. My [AI usage log](docs/ai-usage.md) records the work and verification for each phase. At runtime, models can classify masked input. Local code authorizes actions and chooses the reply.

[Operations and tests](docs/operations.md) · [Runbook](docs/runbook.md) · [Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Courier findings](docs/tms-findings.md) · [AI usage log](docs/ai-usage.md)
