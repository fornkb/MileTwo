import { expect, it } from "vitest";
import { chat, HINDI_OFFER } from "../test/fixtures";
import { merge } from "./chat";

const [first, second, third] = HINDI_OFFER.messages;
if (!first || !second || !third) throw new Error("the fixture has three messages");

it("adds new messages in their order and keeps each only once", () => {
  const before = chat({ messages: [first], last_seq: 1 });
  const after = merge(before, chat({ messages: [third, second, first], last_seq: 3 }));
  expect(after.messages.map((message) => message.seq)).toEqual([1, 2, 3]);
});

it("does not let a late answer turn back an opt-out", () => {
  const stopped = chat({ messages: [first, second], last_seq: 2, status: "opted_out" });
  const late = merge(stopped, chat({ messages: [first], last_seq: 1, status: "open" }));
  expect(late.status).toBe("opted_out");
  expect(late.messages).toHaveLength(2);
});

it("takes over the newest state even when no message came", () => {
  const offered = merge(chat({ last_seq: 3 }), { ...HINDI_OFFER, messages: [] });
  expect(offered.offer_id).toBe(HINDI_OFFER.offer_id);
  const over = merge(offered, chat({ messages: [], last_seq: 3 }));
  expect(over.offer_id).toBeNull();
});
