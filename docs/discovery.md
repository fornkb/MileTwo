# Discovery note: recovering failed deliveries

Status on 26 Dec 2026: built and tested on a developer's machine, not deployed. "Proposed" parts need Dellivery's agreement.

## Problem and today's process

Dellivery says 18% of cash on delivery (COD) orders fail the first attempt. Each failure creates a non-delivery report (NDR). A 40-person desk in Gurugram calls customers from a spreadsheet and reaches about 35%, usually after the courier has marked the shipment for return (RTO). Each return costs the brand INR 150 to 200 in two-way freight, and brands are leaving over RTO rates.

The client wants to reach every NDR customer within 30 minutes, on chat, in their language. The service should fix what it can, write the outcome to the transport system (TMS) for the courier's next run, and let the desk take over any chat.

## Who the brief quotes

| Person | What they care about |
|---|---|
| Ritu Malhotra, Head of Last-Mile Operations | Lower RTO, faster resolution, a cost finance accepts |
| Karan, TMS engineer | Polling within 30 requests a minute per key, safe retries, no double bookings |
| Fatima, NDR desk lead | Seeing everything, taking over, polite endings, respecting STOP |

Karan's constraints: 50 events per feed page, a webhook that drops events, an API that returns 500s. A vendor retry once double-booked a shipment. The TMS deduplicates on an `Idempotency-Key` header.

## Pilot mix

The file has 2,000 COD events: 985 first attempts and 1,015 second attempts.

| Reason | Events | Proposed route |
|---|---|---|
| Customer not reachable | 757 | Offer a new slot |
| Address issue | 462 | Collect house number, landmark and pincode; check the pincode first |
| Future delivery requested | 270 | Offer an allowed slot |
| Customer refused | 266 | Ask once; if they insist, mark RTO |
| COD not ready | 245 | Offer prepaid; the TMS sends the link |

Preferred language: Hindi 675, not set 613, English 452, Tamil 260. Northern customers often reply in Hinglish, so this is only a starting point. `python -m tools.tasks profile` repeats the counts ([result](HANDOFF.md)).

## What we have measured so far

- **Courier sandbox, 25 Dec:** 10 of 10 judge scenarios passed, with the app on our machine ([result](HANDOFF.md)). How the sandbox behaves: [tms-findings.md](tms-findings.md).
- **Simulated courier, 26 Dec:** 1,000 bookings, about 1,200 injected faults, 0 duplicates.
- **Test chats:** current scores are in the [test report](eval-report.md).

There are no delivery results, real customers or agreed prices yet. So RTO rate, re-attempt success and cost for each rescue are unknown.

## Proposed scope

- Web chat in English, Hindi, Hinglish and Tamil.
- Slots in the morning, afternoon or evening, from today to 3 days ahead, never Sunday.
- Address correction, prepaid switch, RTO and opt-out, written to the TMS.
- One reminder when there is no reply, then the desk.
- A desk view with takeover.
- STOP calls opt-out and ends all messages. Abuse gets a polite ending.

**Excluded:** actual WhatsApp messages, a payment gateway and phone calls. The service must not promise discounts, refunds or free delivery, or send customer numbers or addresses to third-party AI.

## Proposed success definitions

| Measure | Numerator | Denominator | Target |
|---|---|---|---|
| RTO rate | Shipments finally returned | Pilot brand shipments on the same basis as the 31% baseline | Below 24% |
| Re-attempt success | Booked re-attempts the TMS shows as delivered | Booked re-attempts with a final result | Above 70% |
| Available in chat within 30 minutes | NDRs whose chat was available within 30 minutes of the failed attempt | All NDRs, with opt-outs shown separately | Every NDR |
| Time to resolve | Median minutes from failed attempt to confirmed TMS outcome | Resolved NDRs, with unresolved count alongside | Under 2 hours |
| Cost per rescue | Messaging, AI, hosting and desk cost | Rescued shipments | Above INR 10 needs justification |

- **The 18% and 31% figures have different denominators.** The first covers COD orders failing their first attempt, the second is the pilot brands' RTO baseline. Do not equate or multiply them until Dellivery confirms the basis of the 31%.
- **Opening the web chat counts as "available in chat".** It does not prove the customer read it.
- **A confirmed re-attempt is a rescue proxy, not a confirmed delivery.** Until delivery results arrive, call it "cost per proxy rescue".

## Risks

| Risk | Proposed response |
|---|---|
| Double booking after a timeout or 500 | Reuse one idempotency key per action; leave unknown results unresolved |
| Missed events | Poll even when the webhook works |
| Request limit delays outreach | Share one budget between polling and writes; track delay |
| Misread mixed-language replies | Confirm the action with the customer before writing |
| Message after STOP | Check opt-out before every send |
| Personal data exposure | Remove identifiers before AI use; keep them out of logs |

## Open questions

The sandbox does not prove how production behaves. Owners in bold.

1. What do the 31% and 24% RTO rates count, and over what period? **Ritu**
2. Do quiet hours apply, and do they pause the 30-minute promise? **Ritu**
3. What are the cut-off times for booking each slot today? The sandbox accepted this morning's slot at 22:50. **Karan**
4. Is a second booking a revision or a duplicate for the courier? The sandbox accepts it and lists both. **Karan**
5. How many attempts remain after a second-attempt NDR? **Karan**
6. After an address or prepaid change, the sandbox NDR stays open until a re-attempt is booked. Is production the same? **Karan**
7. In the sandbox, opt-out blocks every later write, including RTO. Who closes those shipments? **Karan**
8. When must the desk respond to a takeover, and who covers nights? **Fatima**
9. Which costs does finance include in the INR 10 threshold? **Ritu**

## Proposed rollout

Start with a few brands and desk review of every outcome, then expand if STOP handling and TMS writes are reliable. Compare final RTO and delivery results with a group on today's process, assigned at random within brand and NDR reason. Ritu must approve the group, its size and the stop conditions.
