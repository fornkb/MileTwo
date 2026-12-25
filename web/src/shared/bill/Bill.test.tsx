import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Proof } from "../../api/types";
import { PROOFS } from "../../test/fixtures";
import { Bill, Mini, type BillProps } from "./Bill";
import { inWords, joins, printed, verdict } from "./proof";

const html = (proof: Proof, more: Partial<BillProps> = {}): string =>
  renderToStaticMarkup(<Bill proof={proof} {...more} />);
const text = (markup: string): string =>
  markup
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();

describe("the stamp", () => {
  it("appears only when the courier's record shows the same", () => {
    for (const [name, proof] of Object.entries(PROOFS)) {
      const expected = proof.courier.state === "shows";
      expect(html(proof).includes("CHECKED"), name).toBe(expected);
      expect(joins(proof)[1], name).toBe(expected);
    }
  });

  it("goes away while the record is being read again", () => {
    const again = html(PROOFS.proven, { checking: true });
    expect(again).not.toContain("CHECKED");
    expect(text(again)).toContain("Reading their record");
  });

  it("is another word and never a join when the courier has something else", () => {
    const markup = html(PROOFS.differs);
    expect(markup).toContain("DIFFERENT");
    expect(markup).not.toContain("CHECKED");
    expect(joins(PROOFS.differs)).toEqual([true, false]);
  });
});

describe("the three copies", () => {
  it("shows the agreed time, the one before it and the customer's own word", () => {
    const words = text(html(PROOFS.proven, { you: true, awb: "AWB7788910462" }));
    expect(words).toContain("Your choice 0462 Changed from Sat 26 Dec, evening Mon 28 Dec morning");
    expect(words).toContain("haan Your words, 14:31");
    expect(words).toContain("Accepted on try 2");
  });

  it("covers private words at the desk", () => {
    const hidden = { ...PROOFS.proven.customer, words: "[hidden] haan" };
    const markup = html({ ...PROOFS.proven, customer: hidden });
    expect(markup).not.toContain("[hidden]");
    expect(text(markup)).toContain("hidden haan");
  });

  it("leaves our copy empty until something was sent", () => {
    expect(text(html(PROOFS.ready))).toContain("Our booking Still empty Ready to send");
  });

  it("says what a person has to do when there is no clear answer", () => {
    expect(text(html(PROOFS.doubt, { needsPerson: true }))).toContain(
      "A person has to look at the courier’s record.",
    );
    expect(text(html(PROOFS.delayed))).toContain("We look at their record before we try again.");
  });

  it("names something else that it cannot describe", () => {
    const strange: Proof = { ...PROOFS.differs, courier: { ...PROOFS.differs.courier, value: null } };
    expect(text(html(strange))).toContain("Something else not what was agreed");
  });
});

it("says every state in one sentence", () => {
  const all = Object.entries(PROOFS).map(([name, proof]) => [name, verdict(proof)]);
  expect(Object.fromEntries(all)).toEqual({
    nothing: "Nothing agreed yet.",
    asked: "Offered. Nothing is booked before a yes.",
    changed: "Offered. Nothing is booked before a yes.",
    ready: "The customer said yes. Book it now.",
    sending: "Booking exactly what was agreed.",
    delayed: "Not booked yet. The courier gave no clear answer.",
    doubt: "Not booked yet. The courier gave no clear answer.",
    proven: "All three copies match.",
    differs: "The courier has a different time.",
    stopped: "Opted out. The courier knows too.",
  });
  expect(verdict(PROOFS.doubt, { needsPerson: true })).toMatch(/^Not proven\. Check/);
  expect(verdict(PROOFS.doubt, { checking: true })).toBe("Looking at the courier’s record.");
});

it("prints how often a request was sent", () => {
  expect(printed(PROOFS.sending)).toBe("Sending");
  expect(printed(PROOFS.delayed)).toBe("Try 2, same request");
  expect(printed(PROOFS.doubt)).toBe("Sent 2 times, same request");
  expect(printed(PROOFS.stopped)).toBe("Key ending a91f");
});

it("has words for the small bill in a row", () => {
  expect(inWords(PROOFS.proven)).toBe("Agreed, sent, courier has it");
  expect(renderToStaticMarkup(<Mini proof={PROOFS.nothing} />)).toContain(
    'aria-label="Nothing agreed, nothing sent, not checked"',
  );
});
