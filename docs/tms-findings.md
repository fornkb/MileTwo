# TMS sandbox findings

We tested `https://d2fx6o52qv8n2b.cloudfront.net` on 22 Dec 2026 from 22:47 to 22:56 IST using one disposable tenant. Each write targeted an NDR created by the probe. We retained only masked response structures, excluding names, phone numbers, addresses, AWBs and keys.

To repeat experiments E2 and E4, run

```powershell
python -m tools.tasks probe E2 E4 --allow-sandbox-writes
```

The tool stays under 28 calls in a rolling minute, retries included, and saves masked output under the ignored `private/probe/` folder.

## How sandbox behavior shapes the design

1. **The TMS does not stop a second booking.** The sandbox accepts a second date under a new key (E4). We enforce one booking per failed delivery locally.
2. **A reused key hides a changed request.** Reusing a key with a different payload returns HTTP 200 and the original result (E3). We must compare the returned booking with the one the customer confirmed.
3. **RTO is not final.** The sandbox accepts a re-attempt after RTO (E8). Our application must block it.
4. **Opt-out blocks every write, including RTO,** and the NDR stays open (E9). An opted-out shipment keeps appearing in the feed.
5. **The sandbox accepts expired slots.** At 22:50 IST it accepted a morning booking for the same day (E5). We enforce the cutoff locally.

## Results

| # | Status | Observation | Conclusion |
|---|---|---|---|
| E1 | Observed | NDR list, NDR by AWB and shipment read all return 200. Shapes below. `closed` was empty on a new tenant. | Contract confirmed |
| E2 | Observed | Same key and body twice: 200 both times, identical bodies, one `REATTEMPT_SCHEDULED` event | Dedupe works |
| E3 | Observed | Same key, different date and slot: 200, first answer repeated, booking unchanged, no error | Verify the response against the confirmed payload |
| E4 | Observed | New key, new date and slot: 200. `next_attempt` is replaced and a second `REATTEMPT_SCHEDULED` event is added | Accepted, not rejected. **Automatic revisions stay off** (see decisions) |
| E5 | Observed. Sunday check on 24 Dec 2026 at 11:13 IST | Sunday 27 Dec, inside the window: 422 `SUNDAY`, "No deliveries on Sunday". Yesterday, four days ahead, a Sunday outside the window and a malformed date: 422 `BAD_DATE`, "date must be between (today) and (today + 3)". Bad slot: 422 `BAD_SLOT`. Today is accepted for morning and evening at 22:50 IST. A rejected call leaves the shipment unchanged | An in-window Sunday returns `SUNDAY`, consistent with the local rule |
| E6 | Observed | Address update: 200, all four fields stored, event `ADDRESS_UPDATED`. Status stays `NDR` and the NDR stays open. Unserved pincode: 422 `NOT_SERVICEABLE`. Missing pincode: 422 `BAD_PINCODE` | **A re-attempt must still be booked.** Send all four fields |
| E7 | Observed | Prepaid switch: 200, mode becomes `PREPAID_PENDING`, `payment_link` appears, event `PAYMENT_LINK_SENT`. Status stays `NDR`. A second switch with a new key adds a second `PAYMENT_LINK_SENT` event | **A re-attempt must still be booked.** Never switch twice |
| E8 | Observed | RTO: 200, `RTO_CONFIRMED`, NDR closed. A later re-attempt: 200, `REATTEMPT_SCHEDULED` | RTO can be undone by accident. Guard it locally |
| E9 | Observed | Opt-out: 200, `opted_out: true`, NDR stays open. Afterwards re-attempt, address, prepaid and RTO all return 409 `OPTED_OUT`. Repeating opt-out with a new key returns 200 and adds another event | Any agreed write must happen before opt-out, or go to the desk |
| E10 | Observed | Six digits: 200 with `valid` and `serviceable`. Five digits: 200, `valid: false`. Letters: 404. No city is returned. `560001` and `012345` are `valid: true`, `serviceable: false` | Check the format locally, then require `serviceable` |
| E11 | Not observed | No 429 in 185 calls at our pace. A local simulation proves that the client honours `Retry-After` | Real header format, and whether rejected calls count, are **unknown** |
| E12 | Observed | A new NDR appears on the **last** page. Page 1 did not change. The order does not follow `attempted_at`. `per_page` is capped at 50. A page past the end returns an empty list with `next_page: null` | Poll from the last page. Bookings remove rows from `status=open`, so pages shift during a sweep: deduplicate and sweep again |
| E13 | Deferred | Needs an authorized public HTTPS endpoint | Phase 2 or later |
| E14 | Observed | 300 characters accepted with 200, only the first 200 kept. Hindi text is stored correctly with the same 200 limit. The note appears in the timeline | Limit notes to 200 characters and never put personal data in them |
| E15 | Observed | 63 reads: 5 returned 500, 3 failed in transport, 4 took over 3 s. Median 110 ms, p95 1.6 s, max 5.3 s. 39 writes in the same run: no 5xx, p95 0.5 s | About 1 read in 8 needed a retry. The write sample is too small to call writes reliable |
| E16 | Observed | 4 sandbox NDRs with distinct names: 4 phones, **1** distinct phone. 0 customer IDs. The phone was stable across reads. 50 seeded rows: 50 distinct phones | See below |

### E16: who does STOP apply to?

Sandbox-created NDRs share one placeholder phone and carry no customer ID. After one of them opted out (E9), others with the same phone could still be booked, so the TMS itself blocks by AWB.

Decision: STOP always binds to (tenant, AWB). For real traffic it also covers the customer across shipments, by customer ID or phone HMAC. For isolated sandbox and evaluation tenants only, where this shared placeholder is proven, the phone is not used to spread STOP to other AWBs. The server decides this from the traffic source. A client cannot choose it.

## Observed shapes

```text
GET /v1/ndr
  data[]: ndr_id, awb, brand, reason_code, courier_remark, attempt_no, attempted_at (UTC offset),
          payment_mode, cod_amount,
          customer {name, phone (10 digits), preferred_language: hi | en | ta | null},
          address {line1, city, pincode}, items[] {sku, name, qty}
          status: open | closed   (seen when filtering by awb)
  page, per_page, total, next_page (null at the end)

GET /v1/shipments/{awb}
  awb, brand, status, payment_mode, cod_amount, address {line1, city, pincode, landmark after an update},
  next_attempt: null | {date, slot}, opted_out, payment_link (after a prepaid switch),
  timeline[] {at (UTC offset), event, detail}

Every successful write
  awb, status, next_attempt, address, payment_mode, payment_link (null or a URL), opted_out

status         NDR, REATTEMPT_SCHEDULED, RTO_CONFIRMED
payment_mode   COD, PREPAID_PENDING
timeline event DELIVERY_FAILED, REATTEMPT_SCHEDULED, ADDRESS_UPDATED, PAYMENT_LINK_SENT,
               RTO_CONFIRMED, CUSTOMER_OPTED_OUT

Errors  {"error": {"code", "message"}}
  404 NOT_FOUND   409 OPTED_OUT   422 BAD_DATE, SUNDAY, BAD_SLOT, BAD_PINCODE, NOT_SERVICEABLE
```

## Phase 2 write check

Observed on 23 Dec 2026, 02:28 IST, with `python -m tools.tasks write-check --allow-sandbox-writes`: our own write code, the disposable tenant, four new synthetic NDRs, 23 calls. Two reads returned 500 and were retried. No 429.

| Step | Result | Calls for the write | Proof |
|---|---|---|---|
| Booking | Succeeded in 1.0 s. A second run of the same write made no call | read, write | Reply matched. Timeline: one `REATTEMPT_SCHEDULED` |
| Booking, reply dropped on our side after it arrived | Succeeded in 0.4 s | read, write, read | A fresh read matched. Timeline: one `REATTEMPT_SCHEDULED` |
| Prepaid link | Succeeded after one read returned 500 | read, read, write | Reply matched |
| STOP on that parcel | Opt-out accepted. Our side then refused a booking without a call | write | Reply matched |
| Return | Succeeded. Our side then refused a booking without a call | read, write | Reply matched |

Repeated at 10:42 IST after the review fixes, with four more synthetic NDRs: the same five results in 21 calls, with no 500 and no 429.

The NDR row was identical in two reads, `attempted_at` included. That matters because a changed row counts as an update.

## Phase 3 judge check

Observed on 23 Dec 2026, 13:07 IST, with `python -m tools.tasks smoke-eval --allow-sandbox-writes`. The tool made a new key, new synthetic parcels, and talked to our own process on this computer only through the two judge routes. AI was off. Then it read the parcels back from the TMS itself. 7 of 7 scenarios passed with 20 calls of the tool and at most 66 of our service. No 429, no 503.

| Scenario | Answers | What the TMS shows afterwards |
|---|---|---|
| "kal", then "parso", then yes | 200 | Fri 25 Dec, morning. One `REATTEMPT_SCHEDULED` |
| Start the same parcel again | 200, same conversation, the receipt | Still one booking |
| STOP before a booking | One acknowledgement, then `{"messages": []}` | `opted_out` is true, no booking |
| STOP after a booking | One acknowledgement, then `{"messages": []}` | `opted_out` is true. The booking stays |
| Made-up key, unknown parcel, unknown conversation | 401, 404, 404 | Nothing |
| Our process restarted between the offer and the yes | 200 | Thu 24 Dec, evening. One `REATTEMPT_SCHEDULED` |

Seconds per request, median and longest: start 0.16 and 0.36, a message 0.07 and 0.23, a yes that books 0.27 and 0.39, STOP 0.17 and 0.19. After the restart `/healthz` answered in 2.4 s and the first judge request in 3.0 s. This is a small sample from one computer and not a promise for the deployed service.

Two earlier runs, at 12:21 and 12:34 IST, before fixes from two code reviews, had the same results in the TMS. Their longest yes took 1.8 s.

New here: the TMS refuses a made-up key when we read a shipment with it. Until now `fake_tms/` only guessed that. Our service treats 401 and 403 alike, and we did not record which one it was.

## Phase 4 judge check

`smoke-eval` on 24 Dec 2026, 12:25 IST, commit 8319100, own throwaway tenant, real clock, AI off, app as a local process. 10 of 10 scenarios: booking with a correction, start again, STOP before and after a booking, errors 401 and 404, restart, address with a corrected pincode (`ADDRESS_UPDATED`), online payment (`PAYMENT_LINK_SENT`), return (`RTO_CONFIRMED`) and a check of the app log. Longest answers: start 1.25 s, booking 0.81 s, first answer after a restart 6.99 s. An earlier run at 11:18 IST on 574e3be also passed 10 of 10, with 3.94 s as its longest booking.

## Unresolved

- Whether a write that returns 500 or times out took effect. None failed here. Treat every such write as unknown and read the shipment back.
- How a second failed delivery of one AWB looks. We expect a new NDR ID and a newer `DELIVERY_FAILED` event, and reopen only when both exist.
- Real 429 format, and how long the TMS remembers an idempotency key.
- Webhook payload and delay (E13).
- What `payment_mode` becomes once a customer pays.

`fake_tms/` reproduces these observations. The parts it had to guess are marked `Provisional` in the code: the status and body for a wrong key, and the 429 body.

## Hosted judge check on 27 December 2026

At 01:43 IST the hosted run on `bfe1eb31dd93` completed with 8 of 8 scenarios passing. The test tool made 28 sandbox calls using a fresh tenant. The two judge routes handled a corrected booking, a repeated start, STOP before and after booking, error responses, a corrected pincode, online payment and a return. The final shipment showed one return event and no next attempt. Payment evidence was a pending link. Restart and local log inspection were separate local checks.

On the warm service, eight confirmation requests took a median of 1.00 s and a maximum of 2.11 s. These times exclude waits between scenarios for the sandbox call budget. See the [handoff](HANDOFF.md) for the separate idle test.

## Release verification on 27 December 2026

At 16:57–17:03 IST the deployed revision `f9fbf17f9f82` passed 8/8 hosted judge scenarios with a new sandbox tenant. The test tool made 32 courier calls. Pausing the visitor's demo silenced its chat while the judge continued to work. The visitor resumed afterward.

The corrected booking matched its confirmed day and slot. The corrected address matched the confirmed fields including landmark and serviceable pincode. The payment change created one link and stayed pending. The return produced one confirmation with no next attempt. Repeating the confirmation for each action added no event. STOP produced one opt-out and silence on both sides of a booking, preserving any existing booking. The test does not establish how the courier would handle a new key for a second booking.

Median and maximum confirmation times across eleven requests were 0.50 s and 2.27 s, excluding quota waits. See [release handoff](HANDOFF.md) for error cases, timings and cold-start limitations. Lost replies and restarts were exercised locally.
