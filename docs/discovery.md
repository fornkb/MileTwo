# Recovering failed deliveries

The [demo](https://phirse-ai.onrender.com) uses synthetic parcels and a courier sandbox. Dellivery still needs to agree on the pilot scope and targets.

## How the desk works today

Dellivery reports that 18% of cash-on-delivery (COD) orders fail on the first attempt. Each failure creates a non-delivery report (NDR). A 40-person desk in Gurugram calls from a spreadsheet and reaches about 35% of customers, often after the courier has marked the parcel for return to origin (RTO). Brands pay INR 150–200 in two-way freight per return. High RTO rates are costing Dellivery clients.

Dellivery wants to reach every affected customer by chat within 30 minutes, in their language. Customers need a way to correct the problem before the next run. The desk needs to see the outcome in the transport management system (TMS) and take over any chat.

## Who needs what

- **Ritu Malhotra, Head of Last-Mile Operations** wants fewer returns, faster resolution and a cost finance can justify.
- **Karan, TMS engineer** needs safe retries and polling within 30 requests per minute per key. Pages hold 50 events. Webhooks can go missing and servers can fail. A vendor retry once booked twice. The sandbox accepts a second booking with a new key, so we read the courier record before retrying.
- **Fatima, NDR desk lead** needs the full history, quick takeover, polite endings and reliable opt-outs.

## Pilot mix

The file contains 2,000 COD events across 985 first and 1,015 second attempts.

| Reason | Events | Proposed response |
|---|---|---|
| Customer unreachable | 757 | Offer another slot |
| Address issue | 462 | Check pincode, collect house number and landmark |
| Future delivery requested | 270 | Offer an eligible slot |
| Customer refused | 266 | Ask once and confirm RTO if refusal stands |
| COD not ready | 245 | Offer prepaid and let the TMS send the link |

Language preferences were Hindi 675, unspecified 613, English 452 and Tamil 260. Many northern customers reply in Hinglish, so follow the conversation. Reproduce the counts with `python -m tools.tasks profile` ([results](HANDOFF.md)).

## What we have measured so far

- **Courier sandbox.** The local app passed 10/10 judge scenarios on 25 Dec. The hosted app passed 8/8 on 27 Dec. The [sandbox findings](tms-findings.md) explain the differing coverage.
- **Simulated courier.** On 26 Dec, about 1,200 injected faults across 1,000 bookings produced zero duplicates. See the [chat evaluation](eval-report.md) for accuracy and misses.

We have no real customer outcomes or agreed prices. Actual RTO, re-attempt success and cost per rescue remain unknown.

## Proposed scope

Web chat supports English, Hindi, Hinglish and Tamil. Customers can confirm a morning, afternoon or evening slot from today through three days ahead, excluding Sundays. The service records bookings, address corrections, prepaid changes, returns and opt-outs in the TMS. After one unanswered reminder, the desk takes over. STOP gets one acknowledgement followed by silence. Abuse ends the chat politely.

We exclude WhatsApp delivery, a payment gateway and live calls. Keypad tests use a simulator. Never promise discounts, refunds or free delivery, or send phone numbers or addresses to external models.

## Proposed success measures

| Measure | Numerator or statistic | Denominator or cohort | Target |
|---|---|---|---|
| RTO rate | Shipments finally returned | Pilot brand shipments on the same basis as the 31% baseline | Below 24% |
| Re-attempt success | Booked re-attempts marked delivered by the TMS | Booked re-attempts with a final outcome | Above 70% |
| Chat available within 30 minutes | NDRs with chat open within 30 minutes of failure | All NDRs, reporting opt-outs separately | Every NDR |
| Resolution time | Median minutes from failure to confirmed TMS outcome | Resolved NDRs, reporting unresolved count alongside | Under 2 hours |
| Cost per rescue | Messaging, AI, hosting and desk costs | Rescued shipments | Justify above INR 10 |

The 18% first-attempt failure rate uses COD orders. The 31% RTO baseline covers pilot brands. Confirm its denominator before comparing or multiplying the rates. Opening chat shows availability, not readership. Until we have delivery outcomes, count a confirmed re-attempt as a proxy and report cost per proxy rescue.

## Risks and controls

| Risk | Control |
|---|---|
| Duplicate after timeout or 500 | Keep one key per action. Leave uncertain writes unresolved. |
| Missed events | Poll even when webhooks work. |
| Rate limits delay outreach | Share the polling and write budget. Track delays. |
| Mixed-language misunderstanding | Confirm the exact change before writing. |
| Messages after STOP | Check suppression before every send. |
| Exposure of personal data | Mask identifiers before AI use and exclude them from logs. |

## Open questions

The sandbox leaves nine production questions.

1. **Ritu** — Which shipments and dates define the 31% baseline and 24% target?
2. **Ritu** — Do quiet hours pause the 30-minute clock?
3. **Ritu** — Which costs count toward INR 10?
4. **Karan** — What are same-day cutoffs? The sandbox accepted a morning slot at 22:50.
5. **Karan** — Is a second booking a revision or a duplicate? The sandbox lists both.
6. **Karan** — How many attempts remain after a second-attempt NDR?
7. **Karan** — Must we book again to close an address or prepaid NDR, as in the sandbox?
8. **Karan** — Who closes opted-out shipments if all writes, including RTO, are blocked?
9. **Fatima** — How quickly must staff respond to handovers, and who covers nights?

## Proposed rollout

Start with a few brands. Have the desk review every outcome. Within each brand and reason, randomly keep 10% on the current process for comparison. Pause a brand after any duplicate booking or message after STOP. Ritu must approve the split and stop rules. Track replies and handovers in week one. Compare RTO and delivery once outcomes mature.
