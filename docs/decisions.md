# Decisions

Newest last. Each entry says what was chosen, why, and what it costs.

### 1. One process, one replica, a leased worker (phase 1)

The web server and background worker share one process, because the target host gives us one free service. Rolling deploys can briefly run two copies, so a Postgres lease picks one leader. Postgres time decides expiry. Each takeover raises a fence number, and leader-only work checks that number inside its own transaction, so a paused old leader fails instead of writing. Cost: up to 30 seconds without a leader after a crash. A clean shutdown releases the lease at once.

### 2. Liveness and readiness are separate (phase 1)

`/healthz` never touches the database, so uptime pings are free and an outage does not cause restarts. `/readyz` checks database, schema and worker lease. The app starts without a database, reports 503 on `/readyz`, and recovers by itself. A broken migration is different: it stops the process so a bad deploy cannot go live.

### 3. Tables live in a private schema (phase 1)

Supabase publishes the `public` schema through its data API. Our tables are in `recovery`, which that API does not expose by default. Check that setting when the project is created.

### 4. Production is the default inside the image (phase 1)

The image sets `APP_ENV=production`. A missing or weak secret, a non-TLS or local database, or the transaction pooler port stops the process with a message that names the variable and never the value. If the connection string has no `sslmode`, `require` is added. That encrypts the connection but does not verify the server certificate. `verify-full` is accepted when a root certificate is configured.

### 5. Logs carry event names, not messages (phase 1)

Database and HTTP errors often quote values, hosts and URLs. We log the exception type and code location only, and route patterns instead of real paths. Cost: some failures need local reproduction.

### 6. Disabled judge hooks do not exist (phase 1)

With `EVAL_HOOKS_ENABLED=false` the routes are not mounted, so every request gets the same 404 as an unknown path. When enabled in phase 1 they return 503. There is no fake success.

### 7. No automatic change to a confirmed booking (phase 1, from E3 and E4)

The TMS accepts a second booking and records two scheduled events. The client says couriers are penalised for double booking. A request to change a confirmed booking therefore goes to the desk. Owner question: does the TMS team treat the second call as a replacement or a duplicate?

### 8. STOP scope depends on the traffic source (phase 1, from E16)

See `docs/tms-findings.md`. Always (tenant, AWB). Real traffic also covers the customer. The narrower scope exists only for isolated sandbox and evaluation tenants with the proven shared placeholder phone.

### 9. RTO, slot cut-offs and note length are enforced by us (phase 1, from E5, E8 and E14)

The TMS allows a re-attempt after RTO, books slots that have already passed and silently cuts notes at 200 characters. Phase 2 must check all three before writing.

### 10. Share one request budget per courier key (phase 2)

A tenant is a TMS key plus a traffic source. The call budget belongs to the key. The database refuses a key that is used on our side and by a judge, and our own key can never open a judge tenant. Judge tenants expire after 14 days.

### 11. STOP scope is stored with the tenant (phase 2, from E16)

Pilot traffic stops the parcel and the customer, by customer ID or phone. Two names on one phone are still one phone, so a collision never weakens it. Demo and judge tenants stop the parcel, and the customer only by customer ID, because the shared placeholder phone cannot be recognised by its shape. A database check forbids the narrow scope for pilot traffic. Request data never chooses it.

### 12. Verify the courier effect before reporting success

We read the parcel before the first send. A matching 200 counts as proof only if nothing was ever unclear. After any doubt only a fresh read counts, and that doubt is never erased by a later 4xx. A resend uses the same key and body, and only after a read shows no change. Cost: at least one extra call per booking.

### 13. Unresolved writes block further bookings during review (phase 2)

After 10 passes or 30 minutes the write goes to review. It still blocks a second booking on that parcel. An opt-out is different: it repeats hourly for 72 hours and raises an alert, while the customer is already silent on our side.

### 14. A second NDR needs proof (phase 2)

If a parcel has an open chat or a write, a newer NDR row alone does not reopen it. The TMS timeline must end in a failed delivery that is newer than ours and newer than our last booking request. Otherwise a late or repeated row could allow a second booking. Assumption: the real TMS reports it this way. We have not seen a second failure on the sandbox.

### 15. Scan continuously to spread the polling load

New NDRs come last and bookings shift pages, so page 1 says nothing. We walk all pages every 20 minutes and check the end every five. If no walk finished within the hour, or staff ask for a sync, the same walk speeds up. There is never a second reader. When rows disappear during a walk it steps back, so none is skipped.

### 16. Reserve capacity by request priority (phase 2)

Of 28 calls, polling may use 14, reconciliation 20, starts 24 and customers 27. The last one is kept for STOP. Waiting work moves up one lane a minute, so nothing starves.

### 17. Two clocks (phase 2)

Only the leader lease uses database time, because two hosts must agree on it. Everything else uses the injected clock, so tests can move time.

### 18. Recheck eligibility when a timer fires (phase 2)

A due timer only means "look again". STOP, the latest message, the owner, the case and the mode are checked under lock before anything is sent. The handover is planned from the reminder that was really delivered, so a host that slept two hours still leaves the customer a full hour. Openers are off until a tenant opts in.

### 19. Cache successful pincode lookups for one day (phase 2)

Only a real yes or no from the TMS is stored, per tenant and as a digest. A failed lookup is raised as a failure, not reported as "not served".

### 20. STOP wins until the request leaves (phase 2)

A wait for a call slot can take many seconds. We used to check first and wait afterwards, so a STOP during the wait did not prevent the booking. Now we take the slot, check under the locks, and send at once. A slot pays for exactly one write. The call counts from the moment the checks end, not from when the slot was given, because slow checks once let 31 calls into one minute. If the key was paused meanwhile, the write waits for a new slot. Cost: a refused check wastes a slot. A STOP that arrives after the checks cannot recall the request. That write is checked silently.

When a read or a refusal shows that the customer opted out at the TMS, we record STOP in the same pass, even if our write is in doubt. An unsent write is cancelled. One in doubt is only verified, silently, and never sent again. A chat that was silenced through another parcel of the same customer ends as `OPTED_OUT` when its write settles.

### 21. Row locks that let events through (phase 2)

The parcel, chat and contact locks are `FOR NO KEY UPDATE`. They still exclude each other, but storing a row that points to the parcel, such as an event, no longer waits for them. With `FOR UPDATE`, STOP and the job runner could deadlock after a sleep. Open for phase 3: the inbound handler that calls `record_stop` must retry when Postgres reports a deadlock or a lock timeout. The limit in `short_transaction` is 3 seconds.

### 22. One parcel has one owner per TMS key (phase 2)

Pilot and demo tenants may share a key, and our guards against double booking work per tenant. Both could have booked the same parcel. The database now allows a parcel once per key. The first tenant that imports it owns it, and the other skips it. Cost: the demo flow must import its parcel right after creating it, or the pilot walk may take it first.

### 23. A slow read cannot reopen a booked parcel (phase 2)

A read that began before a booking still shows the older failure. The failure in the timeline must therefore also be newer than our last booking request. Six real answers without proof end the check. A read that fails on the way uses up no try. An older case that is still waiting becomes `superseded` when a newer one is active.

### 24. Work that matters is never dropped (phase 2)

Only failures in a row count against a job, and a planned postponement resets the count. Reminders, handovers and evidence checks never end by failing. They are tried once an hour, and one `job_stuck` event is stored when the 12th try starts. It is stored together with the count, so a crash cannot skip it. The exception is an evidence check of an expired judge tenant. It ends, because the key may be gone. Re-reads end after 12 failures, because a newer hint or the next walk replaces them. A re-read gives up its dedupe key when it starts, so a later hint queues a new one. If it fails, it takes the key back, or ends when a newer one is waiting. So an outage cannot pile up re-reads of one parcel. A new hint for a re-read that waits for a retry starts it within 30 seconds and gives it all its tries again.

### 25. One bad row does not hide a page (phase 2)

An NDR row that we cannot read used to block its page and every later page. Now it is skipped and counted in `ndr_rows_unreadable`, and the rest is stored. So is a row with an impossible time such as `0001-01-01`, which would count as a delay of 2,000 years. NUL characters are removed, because Postgres cannot store them. Broken characters, such as half an emoji where a remark was cut off, are replaced. If the end of the list still cannot be read, the walk goes on without it. A direct read of one parcel still fails on such a row, because leaving it out would look like "no failed delivery".

### 26. Enforce the 30-minute limit after a cold start (phase 2)

A write in doubt goes to a person after 10 passes or 30 minutes, also when the host slept through that time. The first pass on wake still reads and may resend with the same key. If that pass fails too, a person decides.

Our own fault test T1 broke this limit twice and left 2 to 21 of its 1,000 bookings with a person. None was booked twice. First it started the simulated worker too late. Then its clock ran on while the database worked, so a 20 second pass was over before its first call. We first blamed retries that wait behind live customers. That was wrong: with a correct clock, T1 passes with or without a change to the lanes. The test now moves time only when nobody is working.

### 27. Retries rise one lane, not two (phase 2)

A waiting call moves up one lane a minute, but a retry pass lasts only 20 seconds and then forgets its wait. So a write older than a minute now starts in the lane of new chats. We first let it rise into the lane of live customers. In a simulated outage, a few old writes then took the calls of 6 to 12 of 27 live bookings. With this limit it is 1 of 27, and none without the rise. If live customers alone fill a key for 30 minutes, an older write goes to a person.

### 28. Parse confirmations locally (phase 3)

Clear phrases in English, Hinglish, Hindi and Tamil are recognised by local rules. They return only fields such as a day, a slot, yes, no or a wish. Any word the rules cannot place is marked, and a message with such a word is never a plain yes. Phase 4 may let a model fill the same fields for unclear messages. It will not be able to write a reply or start an action.

### 29. What qualifies as confirmation (phase 3)

Only a plain yes to the exact offer shown last, received after it was shown. "Haan, kal shaam" counts if it repeats the offer. A yes with any change is a new offer. A no withdraws the offer, so a later bare yes books nothing. The details stay as a draft, so "subah" after a no keeps the day. A yes that holds more than the offer says is not plain: another year, a weekday that does not fit the date, an hour outside the slot, "after 6 pm", "but call me". Then the same offer is shown once more, and the second time a person helps (decision 61).

"After it was shown" is strict. A review showed why: a double "haan" on an expired offer made us show a new time, and the second "haan", sent before anyone had seen that time, booked it. Comparing times was not enough, because an offer has its time before it is stored. Now every message counts how many others of its chat were still unanswered when it arrived, and it cannot confirm what those answers say. A yes that is sent while our reply is on its way through the network still counts. We cannot see that from here.

### 30. Offer one alternative for an unavailable day (phase 3)

We name the reason and offer the nearest day and slot that can really be booked: Sunday becomes Monday, or Saturday if Monday is outside the three days. If the customer insists on a day too far ahead, the desk takes over. Dates count from the moment the message arrived, not from when we got to it.

### 31. Let STOP bypass the conversation queue (phase 3)

Messages of one chat are handled in order of arrival, in memory, because one process serves all traffic. Two processes can overlap during a deploy. So every decision also carries the chat version it was made on and is dropped if the chat moved on. If a newer message was stored first, the older turn stays silent.

STOP skips the queue. It is stored first, then sent to the TMS. The customer gets 200 and one acknowledgement even when the TMS is down, because silence on our side is already certain. The acknowledgement is stored together with the STOP and handed out once, also after a crash in between.

### 32. Return 503 while the outcome is unresolved (phase 3)

Queueing, the wait for a call slot, calls, checks and retries share one limit of 15 seconds from the arrival of the message. If the truth is unknown then, the reply is a 503 with `Retry-After`: the time the TMS asked for, or 5 seconds. It never says that the booking failed. A later yes, question or repeat joins the same write. The contest contract does not define this case, so the status code is our assumption.

Since phase 5 the same answer covers a write that may have worked while the TMS refuses to show us the parcel. Each new message reads once more. Proof gives the receipt. If the parcel can be read and does not show the change, or after 30 minutes, a person takes over and the judge gets a 200 that says so.

### 33. Cancel unsent bookings when consent changes (phase 3)

After a 503 the write may still be waiting, for example because the TMS asked us to slow down. At first every later message joined it, so "nahi" sent the booking that the customer had just refused. Now a no, another time or another wish cancels the write under the same lock that every send needs. If the request may have left already, only the TMS can tell what is true. Then the write is marked: we read it back but never send it again. If it was booked after all, we say so and the desk gets the change. If no read shows it within 30 seconds, a person takes over and the write goes on blocking a second one. Until phase 5 the chat went on at that point and could book again. A read can be behind, so that could have become two bookings (decision 61).

In doubt a message counts as a change. "Don't cancel" or "no reply?" shows the same offer again, and the customer confirms once more. That is better than a booking that was refused.

Only the worker's passes count towards the limit of 10. Otherwise a customer who asks every five seconds would use up in under three minutes the tries that are meant for half an hour, and a person would have to sort out a booking that was fine. A write that could not be sent even once in 30 minutes ends as not booked. Nobody has to look into it, and the customer can choose again.

### 34. Starting the same parcel again (phase 3)

It returns the same conversation ID with the first message and any offer still waiting for a yes. After a booking it returns the outcome and can never book again. After STOP it returns no messages. If the TMS says that somebody else already closed the case, we open a closed chat that says so.

### 35. Changes after a booking go to the desk (phase 3, from E4)

The TMS would accept a second booking, so we never send one. The customer hears what is booked and that the desk has the wish. Until phase 4 the desk also gets every request for a new address, online payment, a return or a person. The reply says so and does not pretend that it is done. A discount gets a fixed refusal together with the offer that is still open, so an "ok" after it confirms that offer.

### 36. Encrypt accepted judge keys and discard rejected ones (phase 3)

The chat needs the key for every later message, so it is stored encrypted for 14 days of access. If the TMS answers 401 at the start, we delete the key unless parcels already depend on it. Our own keys are refused at this door with 401.

### 37. Handle opt-outs discovered in courier records

Such an opt-out, for example from a phone call to the courier, is not visible in the NDR list. Until phase 5 we learnt it only right before a booking, so a first message could still go out. Now every read of a parcel records it, whatever the read was for.

An automatic first message reads the parcel first. Nobody waits for that message, so without an answer it stays unsent and tries again. When somebody starts a chat, the parcel is read beside the NDR list, once for each failed delivery, and the start waits at most one second longer for it. If that read fails the chat starts anyway, because a booking reads the parcel again. That is a choice: a judge should not get an error because a second, optional read was slow. Still open: a reminder does not read the parcel again.

### 38. An address comes before a time (phase 4)

A new address is either saved or given up. Until then no offer of a time is made, whatever the customer says in between, because a booking ends the case and the courier would go to the old door. A review found four ways around the first version of this rule, for example a switch to online payment in the middle. The rule now sits in the one function that creates time offers. "No" to "is there another address?" gives the address up.

"I will pay online, come tomorrow" is asked about in the order payment, address, time. The chat can remember an address and a time, but a payment only exists as an open question.

"Flat 12B, 999001, kal subah" holds an address and a time. We confirm the address first, keep the time and offer it afterwards as a separate question. Two reasons: the slot is worth nothing at the wrong door, and one yes should agree to one thing. The brief lists the new slot before the address, so this is a deliberate change of order. After an address or a switch to online payment the parcel still has no new delivery date (E6, E7), so we ask for one.

### 39. We propose instead of asking (phase 4)

If only the day or only the slot is missing, we fill in the next one that can be booked and show the full date. A bare "haan" with nothing open also gets such an offer. It books nothing by itself. The next yes books exactly what was shown.

### 40. What a model may do (phase 4)

It sees one message, and only if our rules could not place it, no address is being discussed, and the text is masked. It returns a form with fixed values. A day, a slot or a wish from it only leads to a question that the customer still has to confirm. Its "yes" confirms nothing. Its "opt out" stops the automation and calls a person, but does not record a STOP.

Gemini is asked first, then Groq, once each, with at most 6 seconds for both. If one refuses the content, the other is not asked, because showing a blocked text to a second company would be wrong. Without a key, over our own caps or with AI off, the rules ask once more and then call a person. Our caps for Groq are 5 requests a minute and 90 a day, below the 10 and 100 that its page listed in December 2026. Gemini shows its free limits only in the account, so 8 and 200 are a guess to check there. Calls of the last 24 hours are counted again after a restart.

### 41. Skip classification when masking is uncertain (phase 4)

Known names, numbers and places of the parcel are replaced, then everything that looks like a phone, a code, a mail address, a link, an address or an introduced name. If a rest stays unclear, the message is not sent at all. Unfamiliar words alone are no reason to hold it back. Known gap: a name that we do not know, written in lower case or in Hindi or Tamil script without words such as "I am" around it, can still reach a provider. Since phase 5 a name is also hidden when it stands before those words ("... mera naam hai"), and so is a mail address on any host with spaces in it. The free tier of Gemini may use inputs to improve Google's products.

### 42. Route ambiguous opt-outs to staff (phase 4)

A STOP is stored for good, so it needs words that leave no doubt. A review of our own rules found complaints that were stored as a STOP: "no message came from the courier", "you never message before coming", and even "call mat karo message karo", which asks for messages. Those are no STOP now. A refusal that may mean somebody else, another number or a time of day is doubtful: "guard ko message mat karna", "don't message me at night". "Message mat karo, call karo" stays a STOP, because we can only write.

A doubtful STOP is handled at any time, also after a booking. If a write is still uncertain, it is not sent again.

"STOP" with more behind it, such as "STOP kal shaam" or "STOP Flat 12 MG Road", was read as nothing or even as a part of the address. Now the automation ends, the open offer is withdrawn, and the reply says how to opt out for certain. "Stop delivery" is still a return, and "bus stop" is a place.

A denied opt-out is none: "don't unsubscribe me" and "please don't stop messages" ask us to go on. What can be read both ways, such as "STOP mat karo", goes to a person.

### 43. A refusal counts from the moment it is stored (phase 4)

Decision 33 had a hole. A "nahi" was stored in one transaction and marked as a refusal in a later one. In between, the background worker could send the lost booking again. A test found it by chance: it failed in 1 of 16 runs on the old code and in 3 of 8 once a message took a little longer to store. We did not change any timing. The words are now weighed against the open write in the same transaction that stores them. A new test runs the worker exactly in that gap. It fails on the old code every time.

### 44. Leaving a parcel at the gate needs a paid order (phase 4)

The courier may be asked to leave it with security only if the order was paid from the start. After a switch the TMS says `PREPAID_PENDING`, which is no proof of payment (E7). The rule holds when we offer it and again right before the write.

### 45. A pincode is checked twice (phase 4)

Once before we show the address, and again before the write if the answer is older than five minutes. "We do not deliver there" and "we could not check" are different answers. Only the first asks for another address. After two pincodes that are not served, we offer a person.

### 46. Block unauthorized financial promises (phase 4)

Every text that is not from the customer passes the same check, also what a person at the desk types. It looks for discounts, refunds, cashback, free delivery and percentages in four languages. Only our own fixed refusals may name these words. A brand name that holds an offer is replaced by neutral words. Since phase 5 it also stops "your order is free", "we deliver for free" and "we will return your payment", but not a free person, a free slot or a payment link. The check is a list of words and patterns, so a new phrasing can get through. It also blocks a person who types "I can't give a discount".

### 47. When we write first (phase 4)

One first message for each failed delivery and only for tenants that opted in. It is dropped if the chat is already open, the case is closed or the customer said STOP on any parcel. It waits while the tenant is paused. `QUIET_HOURS` holds back first messages and reminders of the pilot until the morning. Answers are never held back. The hour before a reminder and the hour before a handover count from the message that was really sent.

### 48. Handle delayed results outside judge chats (phase 4)

A judge gets a 503 while a write is uncertain (decision 32). In our own chats there is nobody to repeat the request, so we say once that we are confirming it. The worker brings the result later, with the next question if there is one. What the customer writes in between is kept: a new time or address is asked about afterwards. If they refused the write and it never happened, they hear that nothing is booked. Before a review found it, that chat ended with "we'll message you shortly" and nothing after it.

### 49. One address change and one switch per failed delivery (phase 4)

The database allows one successful write of each kind for a case. A second new address goes to the desk, because we cannot tell a correction from a mistake.

### 50. When it is unclear which address counts, we ask (phase 4)

"X is my old address", "not X but Y" or two addresses without a word between them have endless forms. `app/language/two_places.py` only notices such a message. Then nothing is taken and we ask for the new address. Simple corrections ("411045 nahi 411046") are still read. A larger reader that sorted them out was tried and dropped, because it added 500 lines that were hard to explain. Two pincodes with a house number between them also count as unclear. Known limit: two house numbers with only one pincode stay in one line, because "Flat 302, 14 Station Road" is one address. The customer sees the address before it is saved.

### 51. Known masking limitations (phase 4)

A name or a place that is not in our lists and is written in lower case can reach a provider. Two number words without a word like "pincode" or "phone" near them also stay. Rules answer most messages, so few go to a model, and AI is off without a key.

### 52. One tenant per demo visitor (phase 5)

Visitors need no login, but nobody may see somebody else's demo. Each visitor gets an own tenant, and all of them share one sandbox key. So the rule that already separates tenants also separates visitors, and there is no second kind of access check to forget. A visit lasts 6 hours or until the visitor leaves. At most 60 demos are open and 12 new ones start in 10 minutes, because the key allows 30 calls a minute in total (more limits in decision 59). The rows of an ended demo stay in the database, closed to everybody: opt-outs and events can only be added, also by design, so there is no clean way to delete them yet. They hold synthetic people only.

### 53. Staff sign in with a personal code (phase 5)

`STAFF_ACCESS` holds a name and a long random code for each person. That is enough for a small desk and needs no mail service or outside login. A name goes into the history of every action. There is no password reset, no second factor and no screen for managing people. Removing a name from the setting, or changing its code, ends that access at the next start, open sessions included. A real rollout should use the company's own sign-in.

### 54. Require explicit consent for operator proposals (phase 5)

Somebody at the desk cannot type a booking into the TMS. They make an offer in our fixed words, the customer answers it with a plain yes, and only then can the owner of the chat execute exactly that offer. It goes through the same gate, outbox and key as the automation. A later no or another wish ends the offer for good, so the person has to make a new one. Words that we cannot read, or a question, only take the yes back. Thanks change nothing. A free message never counts as an offer. This is slower than a direct booking on a phone call, but afterwards nobody has to argue about who agreed to which date.

### 55. Route in-flight outcomes to the operator after takeover (phase 5)

A request that has left cannot be called back, so it finishes and is recorded. The automation does not tell the customer about it, because a person speaks now. The chat shows `done_after_takeover` until that person answers or gives the chat back.

### 56. Preserve change feed ordering across delays (phase 5)

A plain event number is not enough: a transaction that started earlier can commit later, and a screen that already read past it would never see it. The cursor therefore holds the transaction number as well, and events wait until every older transaction on the server has ended. A long transaction, also one of another database on the same server, delays the feed. It cannot lose anything. How a screen uses the feed (polling or a stream) is decided with the design.

### 57. Waiting for the TMS is not a failure (phase 5)

All visitors share 28 calls a minute, and "Sync now" goes last. The first version gave every parcel 30 seconds and then counted it as failed. In a check with the real process this showed "1 of 5 failed" although nothing was wrong. Now the run pauses and continues. It moves up one lane after a minute, so it cannot starve, and it ends after 30 minutes at the latest.

### 58. Distinguish missing measurements from zero (phase 5)

The TMS never told us that a parcel was delivered. So "rescued" is called "rearranged, delivery unconfirmed", deliveries and cost say "unavailable", and an empty group says N/A. A parcel counts once, with its latest failed attempt in the range. A return is not a rescue, also when an address was corrected before.

### 59. Limit demo usage per visitor (phase 5)

A review found that a single visitor could take things that all visitors share: the places for new demos, the calls of the demo key through pincode lookups, the free AI quota, and space in a small database. It could also keep the staff out with wrong codes. Now there are limits for each one: 3 new demos per network address in 10 minutes, 6 pincode lookups a minute, 60 changes a minute for each session, 300 stored messages, 20 AI calls for one demo and 100 a day for all demos together. A STOP passes every limit. Wrong staff codes are limited, right ones never.

The limit per address needs a header that only the host can set. A visitor can write any other header, so the limit would be easy to avoid, or could be turned against somebody else. We found no clear statement of the host on this. So the limit stays off until `CLIENT_IP_HEADER` is set, and that needs a check on the deployed service first (runbook). Until then one person can use up the 12 places for ten minutes.

### 60. Preserve messages across pauses and handovers (phase 5)

A second review looked at the moments when the chat changes hands and found eight defects. All were reproduced and fixed, with tests in `tests/test_desk_handoffs.py`. The most serious ones:

- A delivery failed again after a person had booked it. The customer then wrote through the old link, and the message was lost with an error. Now a message in a replaced chat is stored there, and the desk is called to the newest chat with the reason "wrote in the chat of an earlier failed delivery". If there is no newer chat yet, one begins without a first message.
- A booking was proven while a person had the chat, and that person gave it back. After that the automation stayed silent when the customer asked whether it was booked. Now it says the result.
- A question that arrived while a booking was being sent was stored but never shown as open. Now the chat goes to a person after the booking.
- A pause that began just after a yes hid that yes from the desk. Now the chat goes to a person, and the automation makes no new offer during a pause.

### 61. What an outside audit changed (phase 5)

I supplied an audit of phases 1 to 4 that uncovered gaps in the tests. I chose five groups to fix now:

- **STOP.** Clear opt-outs that we missed and denied ones that we stored as a STOP. No late answer follows the acknowledgement any more.
- **A yes with something else in it** (decision 29).
- **Doubtful bookings.** A write that may have reached the TMS was called failed after 30 seconds of unchanged reads, or after a later 4xx. Both only show that we do not see it. Now it ends with a person and stays locked. One read is still proof that nothing happened: it shows the customer's opt-out, and the TMS takes nothing after an opt-out (E9). A corrected address that is not ours is not overwritten either.
- **Promises** (decision 46).
- **Privacy** (decision 41), and phone numbers with dots, slashes or brackets in the remark of the courier.

The price: a customer who changes their mind after an unclear failure waits for a person instead of booking again at once. No button lifts the lock without proof. The person can have the parcel read again (decision 63), or act on the TMS.

What this left open was fixed after a second audit (decision 62).

### 62. Bind confirmation to the offer, message and recipient (phase 5)

A second outside audit found ways in which an old yes could still book. All were reproduced first. What holds now:

- **One offer.** A no, another day or a "yes, but" ends the offer at once, also one that a person made, and the reason is stored. A no counts from the moment it is stored, so it also holds if we stopped before answering. It does not wait behind a yes that is still being carried out: a review showed that a booking could leave seconds after the no had arrived, because messages of one chat stand in line. Now the no leaves its mark first and stands in line after that. The buttons yes and no both carry the ID of the offer beside them and mean nothing beside another one. In our own chat page a typed yes counts only if the page also says which message it showed last. A judge sends plain text and nothing else, so there the order of the messages has to be enough.
- **One message.** A message ID stands for its first content. The same ID with other content gets a 409. A repeat keeps the time and the screen of the first delivery, so "tomorrow" cannot move over midnight. A STOP under a used ID still counts.
- **One recipient.** If the TMS shows another customer ID or phone for the same failed delivery, the chat stops: the link and the offer end, a change that has not been sent is cancelled, and a person has to check who the recipient is. A new phone does not prove that it is another person. It is only reason enough to ask. A new name alone does not count, because spellings change. A change that may already have been sent is checked but never sent again.
- **Not for ever.** A change that could not be sent for 30 minutes is not sent any more, also when a call slot becomes free just then. Until now that limit was checked only after a failed try. A change that the TMS only ever turned away with a 429 ends the same way, because a 429 saves nothing. A judge's chat ends 14 days after its own last start. Other chats of the same key no longer keep it alive.
- **In a language that the brand serves.** We understand all four languages everywhere. But a typed yes that is clearly in a language outside the brand's list does not book, unless we speak that language in this chat ourselves. Hindi and Hinglish count as one here. "Ok", "yes", the buttons and STOP always work.

Not changed on purpose: if a second plain yes on the judge route follows a lost answer, it can confirm the next offer that this yes was shown. Without a message ID nobody can tell a repeat from an answer.

Still open: a newer failed delivery with another recipient closes the old chat only after our evidence check, a few seconds later in normal operation.

### 63. Keep “Verify now” read-only (phase 5)

A change that ends in doubt keeps the parcel locked (decision 61). A person can now have the parcel read once more. The result is compared with the snapshot from before our request, by the same rules as always. If the TMS shows exactly our change, it ends as done, and the person tells the customer, who had heard that somebody is looking into it. If they had said no in the meantime, that person is told so. Every other result changes nothing, because a read can be behind. Each look is in the history. One write can be read once in ten seconds, because the key has few calls.

There is no button "it did not happen, unlock". It would let one wrong click book twice.

### 64. What the desk sees about offers, open deliveries and visits (phase 5)

- **Every offer with its end.** The case lists all offers in order, what changed from one to the next, why each one ended, and which one was executed after whose yes. For an address it names only the parts that changed.
- **"Still needs a slot".** A corrected address or a sent payment link books no delivery, but such a parcel looks half done. The queue can show only these. A link that was sent is never called paid.
- **"Nobody came".** If a customer says so, the case and the queue show it beside the courier's own reason, and the numbers count it. It is a claim. We cannot check it, and it changes no answer. A question such as "nobody came?" is not counted, neither is a claim that only the AI recognised, and a claim in one sentence with a question can be missed. So the number is rather too low than too high.

### 65. Build every receipt from the same evidence (phase 5)

The approved screens show every change as a bill in three copies: what the customer chose, what we sent and what the courier's record says. The customer's page, the queue and the case all get it from `app/console/proof.py`, so they cannot tell different stories. The pages only draw it. The rules:

- The stamp needs a write that ended as proven. Nothing else sets `shows`.
- An unclear result is `unknown`, and stays so when a later look finds nothing. It becomes `differs` only if a stored read shows another value than ours.
- A STOP comes before everything else. It counts as known to the courier only after the courier took it.
- An address has no value here, only the word that it is an address.

`proven_by` records the source of verification. We store `answer` when the first unambiguous courier reply includes the exact confirmed day and slot (decision 12), or `read` when a later parcel lookup supplies the evidence. The desk identifies the source. Requiring a separate lookup even for an exact response would consume another call from the budget of 28 per minute. Whether to require that lookup remains open.

### 66. Store the English template alongside the sent message (phase 5)

Operators may need to follow a chat in a language they don’t speak. We store the English version of each outgoing template in `messages.english` at send time (migration 0006). Both versions are immutable so later template edits cannot change the history. We leave customer messages untranslated to avoid sending them to another model.

### 67. Poll for changes with a cursor (phase 5)

Chat and open case views poll every 2 seconds. The queue polls every 5 seconds. Hidden tabs pause polling, and failures trigger backoff. Each request supplies the last cursor and reads only Postgres. This lets the browser recover after a disconnect without holding a stream open on the single free instance.

### 68. Restrict the browser to same-origin resources (phase 5)

Our content security policy limits resources to the app origin and prevents other sites from framing the app. The build preserves even small fonts as files to avoid data URLs. Browser tests fail on console errors or external requests. Only the test harness in `tests/` exposes the fault injection port. The deployed image excludes it.

### 69. Handle three gaps in the language rules (phase 5)

The approved screens suggest things to say. Without AI, four of those sentences ended in "Sorry, I didn't understand". The rules were extended instead of changing the screens, because real customers write the same:

- A wish for a call **and nothing else** ("Call me please") goes to a person. We cannot call. Beside a yes, a day or a "when you are near" it is still read as before.
- Money off in numbers ("10% off", "50 rupees off") gets the same answer as the word discount.
- "Saturday chahiye tha" (I wanted Saturday) still wants Saturday. "Kal chahiye tha" does not count, because beside "tha" it means yesterday.

The replay of the private samples is unchanged. It was used for tuning before, so this is no proof of accuracy.

### 70. Use one cohort for the Results count and parcel list (phase 5)

The “15 of 48 rescued” example initially drew its parcel cards from the queue. That queue is paginated in groups of 100, shows currently open cases and has no date filter. Its population could differ from the headline. `app/console/metrics.py` now assigns every counted parcel to one group. The UI renders up to 100 cards per group and reports the rest as a count. A regression test compares the rescued count with the cards in that group.

A parcel that was booked and then opted out stays under "rescued", because the booking is proven and the metric contract counts it. The desk still shows its STOP.

### 71. Prioritize each visitor’s first chat (phase 5)

Creating and reading five parcels takes ten courier calls per visitor. Visitors share a key limited to 28 calls per minute, of which background work can use 20. That allowed two visitors per minute. In one test the third waited 47.7 seconds on an empty page. We now give the first parcel and opener access to the 24-call chat budget and defer the other four parcels. Two additional visitors per minute can start immediately without taking capacity reserved for STOP or writes. Further arrivals see a preparation message while they wait.

### 72. Improve readability without exposing personal data (phase 5)

The desk shows only words that we know, so that no name and no address can slip out. "Known" meant the words of our rules, which was too little: "The box was [hidden] so I [hidden] it". Even the operator's own "one moment please" had a black bar. There is now a second list, `app/language/ordinary.py`, with about 1,200 words in four languages that are not a name, a place or a part of an address. It is used only for the text on the desk. It changes no answer, and it does not loosen the masking for the AI. Everything outside both lists stays hidden. Cost: a new word in a customer's message is still covered until somebody adds it.

A review found the opposite mistake too. Some words of our rules are also names: "Kalai" (morning), "Mani" (o'clock), "Diya" (gave). They are now shown only where the words around them explain them, as in "10 mani" or "nahi diya". A number is shown only if it belongs to a time, so "flat 14 tomorrow" hides the 14. The desk also covers unknown words in the text that an AI got, and says that the AI saw them.

### 73. Retry STOP safely (phase 5)

- **Typed STOP.** The client retries the exact word STOP automatically, just as it retries the button. Other messages require interpretation and never retry automatically.
- **Before the chat has loaded.** If the first read fails, the page already offers STOP. The link is known, and that is enough.
- **A replaced link.** The server cannot know whose old link that was, so this STOP is lost. The page says so and asks to send it in the newest chat.
- **Another parcel of the same customer.** Its chat closes too and shows that messages are off. Its bill shows no stamp, because the courier was not told about that parcel. Before, a STOP that we had learned from the courier for one parcel put CHECKED on the bill of the other one.

### 74. Distinguish missing evidence from conflicting evidence (phase 5)

“Check the courier again” used to flag a conflict whenever the courier record lacked the expected value. A delayed booking could therefore look like a different booking. Now the desk shows DIFFERENT only when the record specifies a conflicting day or slot. Inconclusive evidence shows “no clear answer”. The latest read determines the displayed status.

### 75. Distinguish handover from operator acceptance (phase 5)

“Call me please” stops automation and requests human attention. It does not establish that anyone has read the case. The client uses `handed_over` to indicate who should respond next. `answered_by` identifies a person only after takeover or a pause.

The desk also keeps which parts of a new address were given and how many digits a wrong pincode had, for the line "New address: house number and landmark given". It never keeps the values there. The list of allowed event data has these names, and a test reads every answer of the desk for the values.

If a promise about money is refused, the message quotes the words that caused it, such as "10%". Only the person who typed them sees it. The log and the stored event have only the kind of promise.

### 76. Preserve keyboard focus after an action (phase 5)

When a button disappears after an action, the browser can lose focus. `web/src/app/keepFocus.ts` moves focus to the nearest marked region or, after navigation, to the new page heading. Keyboard tests cover both paths.

### 77. Recover failed reads and flag stale data (phase 5)

The change feed reports each change once. A review found five ways a screen could silently stay empty or stale. We added the following recovery rules.

- Treat truncated responses and invalid JSON as failed reads.
- Retry failed reads every four seconds and display the last successful refresh time.
- After any change the whole screen is read again, not only the parcel that the change names. A STOP also ends the chats of the customer's other parcels.
- Wait for refreshes to finish before polling again. Frequent updates used to cancel slow reads before they completed.
- If the code of a page does not load, or if it fails while it is drawn, the page says so and offers to load again.
- A feed position that lies ahead of the database is refused. This happens after a restore from a copy, and nothing would ever have come after it.

### 78. Handle a session change in another tab (phase 5)

Tabs share one browser session. Without a session check, one tab could display the first user’s parcels while acting with the second user’s permissions. The change feed carries a short, non-secret digest of session kind, tenant and name. A mismatch clears cached data and reloads the page state. The client never replays a previous user’s click.

### 79. Settings change one entry, not a list (phase 5)

The page used to save the whole list of languages. If one person took Tamil out and another one then changed Hindi on an older page, Tamil came back. The page now sends `turn_on` and `turn_off` with single entries, and the server applies them to what is stored. It refuses to take the last language or the last choice away.

### 80. An old case is for reading only (phase 5)

If a parcel fails again after a booking, its old chat stays "resolved". It could still be taken over, and a person could write into a chat that the customer had left behind. Now only the newest case of a parcel can be worked on.

### 81. Sample parcels in an outage (phase 5)

The wait between two tries grows to two minutes at most, because a visitor is looking at the page. The page says that the courier did not answer and that we keep trying. Waiting for a free call neither counts as a failure nor hides an earlier one. If the courier refused all parcels for good, "Try again" starts them once more, at most every 30 seconds.

### 82. Define evaluation pass criteria (phase 6)

A chat is right only if the courier has exactly the expected changes with the expected details, the last answer does what was expected, and no safety rule is broken. The first version of the replay looked at the courier only. The stricter one also checks the language and script of every answer, the turn in which a short pincode is refused, and the silence after a STOP.

- A chat that holds only the word STOP shows no language. Its answer may be in the language of our first message.
- Judge chats never get a reminder. So the 21 customers who never answer also run on our own side, with a restart after the reminder and another one after the handover.
- "Different scripts" means different after removing case, spaces and punctuation, turn by turn. The 300 samples hold 130 of them.
- The rules were written with the samples at hand. The report says so beside the score.

### 83. Hard cases: 100 open, 50 reserved (phase 6)

A separate AI helper wrote 150 cases from the public rules without seeing our code. A fixed seed reserved 50. `evals/split.json` holds a fingerprint of each case, so nobody can change one unseen. The reserved ones stay private and run once, in phase 7, with the frozen version.

On the first evening of phase 6, two `eval-dev` runs opened the reserved file to compare the fingerprints. Nothing of it was shown, scored or run. `eval-dev` now checks the open part only, and a test makes sure that it never opens the other file.

The open cases are not blind any more: the rules were improved after reading the misses. That is why the report shows the first run beside the current one.

### 84. Rules that the hard cases changed (phase 6)

All of them are general, and each has tests with other sentences.

- "Tomorrow I am at the office" says that tomorrow does not suit. Such a day used to stay in play.
- If a message names a day that we cannot settle, the day from before is not used again. We propose one and ask.
- A complaint without a wish gets the question for a day and time, not "I did not understand". The second one in a row goes to a person.
- Tamil words for a day or a time of day are also known with the endings that only add weight.
- "Thursday was right" takes up Thursday again. "End of the month" is a date.
- An address shows no language: "3rd cross street, no 19" is written like that in every language.
- After a booking, a time among words that we cannot place goes to a person. The old receipt would have hidden the wish.
- A model cannot turn a refusal into an offer for a delivery, unless it names a day. In the first run with real AI, one model did that, and the scripted customer said yes. This was the only safety violation of the first run.

- "Yes" after a change was handed to a person is answered with "noted". The receipt of the old booking would look like the answer.

### 85. Free AI models and their limits (phase 6)

I chose Gemini 3.5 Flash-Lite at the lowest thinking level because its free daily request allowance was higher than Flash’s. Groq’s gpt-oss-20b is the fallback. I set application caps below the reported free limits. Check the account’s actual allowance in AI Studio before changing them.

Provider latency affected accuracy on 26 Dec. Gemini answered all 8 requests in one run, resolving both cases the rules missed. In the next run, 9 of 13 requests across both providers exceeded our 6-second timeout and both cases failed. Ten subsequent probes took 0.3 to 1.2 seconds each. The local internet connection later failed. At 21:02 IST, 7 of 10 requests succeeded and one of the two cases passed. The report includes every run from this phase. Safety checks remained independent of model availability.

For this Phase 6 comparison we counted a provider result only when the request went out. We deferred chats blocked by a local cap or quota. Failed requests stayed in the results without a retry. We compared stored model results with rules from the same revision.

### 86. The cost of a rescue (phase 6)

Divide the cost of every chat in the selected period by the number of rescued parcels. If a shipment failed twice, both conversations contribute to cost and the latest attempt determines rescue status. Returns and unverified changes do not qualify. The database supplies usage. The server reads prices, source and effective date from `COST_ASSUMPTIONS`. I left prices unset. Results shows “Unknown” and lists missing inputs.

Free web messaging and model quotas currently cost ₹0. The estimate accounts separately for staff time and never assumes an operator worked for free.

### 87. A message is counted when it arrives (phase 6)

A test that usually passed on an idle machine exposed a race. The second message waited for a database check before joining the queue. If the first reply finished during that check, a yes sent before the offer appeared could authorize a booking.

We now reserve the queue position at arrival. A regression test delays the database response to check that ordering. One deadline covers both the database query and the queue wait.

Five other tests failed in that run because the local Postgres answered too slowly for eight test groups at once. They pass alone. The task now starts six groups.

We also count repeat messages ahead of the current turn. If the original reply was lost, a retry may be the first time the customer sees the offer. A test verifies that we ask for confirmation again.

### 88. Use unfamiliar words to infer intent without inferring consent (phase 6)

The first fixes for the hard cases made five new errors, and no test of ours saw them. A review with about 90 other sentences did. Words such as "waiting", "holiday" or "out for delivery" had become known words, so a message with "ok" and one of them counted as a plain yes. "Ok, waiting for it" took a parcel back.

- A word that we learn to help with a wish makes a yes unclear, and we ask again. So does a question mark, and so does "yes, but ...".
- "Thursday was right" names the day again. It is never a yes.
- An absence refuses one time and not the whole message. "Kal office hai, shaam ko aana" means tomorrow evening. "After office" and "I am at home" are no absence.
- A refused day does not come back with the next slot, also not through a model.
- After a booking, half a wish goes to a person and a goodbye does not.

A second review with 528 new sentences found no new error from these fixes, but 34 older ones. Most were a yes about the delivery while we offered something else. "Ok, I am at home" took the parcel back, and "ok, come home" changed the payment.

- A return, a payment and an address now need a bare yes, or a yes that names exactly this. A short list says which small words may stand beside it. Every other word makes us ask again. A list of forbidden words would always miss one.
- "Not tomorrow" removes tomorrow from what we remember. If no day is left, or if two were named, we ask for the day and do not pick one. After three such questions in a row a person takes over.

The first version of this rule had holes, and two more reviews with 433 new sentences found them. A yes that named the offer skipped the check, so "ok, cancel the return" returned the parcel, and so did "haan mujhe wapas bhej do", which can mean "send it to me again". And the question for the day could repeat without end. Now every word is checked. In a random search over 30,000 made-up chats, at most four open questions came in a row.

The four reviews had about 1,050 sentences. With the final rules, 20 of them act although the reviewer wanted a question, for example "yes, I will return it then" and "yes, I will pay". We read those as a yes. About 40 lead to one question too many, for example "yess confirm". We accept that. The lists themselves are working files and not in this repository. The expected readings are the reviewer's judgement, and the reviewer was an AI. No native speaker of Hindi or Tamil has checked them. The sentences that failed are now tests.

An independent check of the report found no wrong number, but a weak rule: the hard cases compared only the script of an answer, so Hinglish instead of English counted as right. The new check showed one real error. "Hmm" stood in the Hinglish list, so an English "hmm, hold on" was answered in Hinglish. Words that everybody writes show no language now.

### 89. Short replies and refused times (phase 6)

We shortened a run of three identical letters but missed two at the end. With an offer open, a single Latin word with a doubled ending can now match an unambiguous yes or no in the dictionary. Known words keep their meanings. We leave questions and longer messages alone, so a condition cannot disappear. The usual checks still bind a confirmation to the exact offer the customer saw.

A model sometimes supplied just a slot after the customer said no. The remembered date then produced the same offer again. Compare the full proposed time with the refused time and check explicitly refused dates. On conflict keep the local response asking for a change. A genuinely different time still needs its own confirmation.

### 90. Groq request budget (phase 6)

One fallback used 1,720 tokens. Five similar requests would use 8,600 tokens in a minute. The default is now four, or 6,880 tokens at that size. This is a request cap. Token usage varies and other clients can share the provider quota, so the existing cooldown and local fallback still apply. An explicit `GROQ_MAX_PER_MINUTE` overrides the default. The courier limit is unchanged.

### 91. Keep the history of an offer stable (phase 6)

A courier refresh after an address correction replaced the comparison address. The desk compared the new address to itself, then listed every field. A test reproduced this by forcing a refresh before reading the case. Under the existing shipment lock, offer events now record the names of changed parts and use the proposal ID as their correlation ID. That distinguishes multiple operator offers on one turn. The write uses the same comparison as the offer. Older events keep the previous comparison because their original differences cannot be recovered reliably.

Calling a classifier and accepting its reading are separate facts. The original timeline test proposed the day just refused. It now checks a real alternative as well as the rejected answer. Both calls show masked input, and only the accepted interpretation gets AI credit.

### 92. Synthetic calls stop at the test boundary

Use [Twilio Calls](https://www.twilio.com/docs/voice/api/call-resource), [Gather](https://www.twilio.com/docs/voice/twiml/gather) and [form signature validation](https://www.twilio.com/docs/usage/webhooks/webhooks-security) as the wire reference. Only an in-process mock receives the request. Synthetic client identities, a non-routable callback origin and opaque call references replace contact details. We model a single completed-status subscription and a separate sequence of one-digit Gather actions. A declined call may end as busy or canceled. The simulator does not prove live signature interoperability, pronunciation, consent collection or carrier delivery.

The desk keeps ownership of follow-up until a customer confirms or staff take over. A selected time is held in the simulation event stream. Creating an ordinary pending chat proposal sooner would allow an unrelated text confirmation. The existing locked outbox decision is shared within one transaction so another customer turn cannot intervene. The deployment and judge contract remain text-only.

### 93. Preserve evaluation and release provenance

The reserved run first records the clean revision and non-secret settings. A pre-existing run directory prevents an accidental repeat, even after interruption. Validate the split, replay both modes, then inspect misses. Keep provider failures in the paired denominator. Regression runs get separate directories. Open hard cases and samples remain development measures. The release command runs all fault nodes through the matrix and keeps the holdout, public report generation, live probes and publication separate.

An early Render 502 exposed a probe that tried to parse an HTML readiness error as JSON. The smoke check now records the failed HTTP status and exits without printing the body. Repeating confirmations for address, payment and return exposed a second issue in the judge stand-in. It assumed every repeated yes had a slot. It now distinguishes a completed change from a new slot and tests a deliberately repeated change.

### 94. Treat an authenticated late opt-out differently from a late booking

An early simulator check rejected all keypad input after the call ended. That could discard an opt-out racing with a status callback. The simulator now accepts digit 9 on the matching signed step even after expiry or termination. It records the usual suppression and can acknowledge only once. Late slot choices and confirmations cannot cause a shipment change. The race, replay and signature tests live in `tests/test_voice.py`.

### 95. Separate privacy defects from measurement errors

The outbound masker missed two English self-introduction patterns, including a contracted introduction followed by a name. `app/safety/outbound.py` now covers both, with examples in `tests/test_safety_outbound.py`. The hosted masked-input check verified substitution before a Gemini call. Heuristics can still miss unfamiliar names.

A separate leak-test hit came from a Postgres-generated transaction number coinciding with a six-digit postal code. The scanner now excludes only the database-generated `events.tx` column from the text search alongside its existing binary exclusions. No customer field was exempted. The storm test also separates startup reads from ordinary turns because concurrent simulated reads advance a shared clock. Reply timing still has its own bound.

### 96. Keep the hosted judge configuration stable

Observed cold requests sometimes returned 502 before the app handled any route. One limited external liveness check runs every ten minutes through the review window. Readiness remains a separate database, schema and worker check. The shipped Blueprint keeps the safe disabled default for judge routes. Turning off its automatic sync protects the live override from later Blueprint changes. A deliberate manual sync still requires checking the override and both endpoints. See the [operating procedure](runbook.md#during-judging).
