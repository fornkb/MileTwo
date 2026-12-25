/* Things to say. Three at most, because a long list is an instruction manual. Our fixed rules
   understand every one of them, so each does what its meaning promises, also without AI. */

import { dayText } from "../shared/words";
import type { Moment } from "./guide";

export type Saying = [text: string, meaning: string];
const STOP: Saying = ["STOP", "Stop writing to me"];

const INDIA = new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Kolkata", weekday: "short" });
const TWO_DAYS = 2 * 24 * 60 * 60 * 1000;

export function sayings({ chat, row, asked }: Moment, now = Date.now()): Saying[] {
  if (chat.opted_out || chat.status === "confirming" || chat.status === "ended") return [];
  const { offer, language } = chat;
  if (chat.answered_by === "person" && chat.status === "open") {
    return offer === null ? [] : [["Haan, theek hai", "Yes, that’s fine"]];
  }
  if (chat.status === "done") {
    return chat.proof.courier.value?.action === "reattempt"
      ? [["Saturday chahiye tha", "I wanted Saturday"], STOP]
      : [STOP];
  }
  const sunday = INDIA.format(now + TWO_DAYS) === "Sun" ? ", a Sunday" : "";
  const parso = `The day after tomorrow${sunday}`;
  if (offer !== null) {
    if (offer.value.action !== "reattempt") return [];
    const monday =
      language === "ta" ? "திங்கள் காலை" : language === "hi" ? "नहीं, सोमवार सुबह" : "nahi, Monday subah";
    return [
      offer.value.date !== null && dayText(offer.value.date).startsWith("Mon")
        ? ["nahi, kal shaam", "No, tomorrow evening"]
        : [monday, "No, Monday morning"],
      ["10% off do to le lunga", "I take it for 10% off"],
      ["parso", parso],
    ];
  }
  if (asked === "house" || asked === "landmark") {
    return [
      ["House 14", "A house number"],
      ["near Hanuman Mandir", "A landmark"],
    ];
  }
  if (asked === "pincode") {
    return [
      ["22600", "A digit is missing"],
      ["226001", "All six digits"],
    ];
  }
  switch (row.reason) {
    case "ADDRESS_ISSUE":
      return [
        ["House 14, near Hanuman Mandir", "The pincode is missing"],
        ["kal shaam", "Tomorrow evening"],
      ];
    case "COD_NOT_READY":
      return [
        ["ஆன்லைன் கட்டணம்", "Pay online"],
        ["நாளை மாலை", "Tomorrow evening"],
      ];
    case "FUTURE_DELIVERY_REQUESTED":
      return [
        ["कल शाम को", "Tomorrow evening"],
        ["सोमवार सुबह", "Monday morning"],
      ];
    case "CUSTOMER_REFUSED":
      return [
        ["I never ordered this", "Goes back, after one question"],
        ["Give me 10% off and I take it", "We never offer money"],
      ];
    default:
      return [
        ["kal shaam", "Tomorrow evening"],
        ["parso subah", parso],
        ["Call me please", "Asks for a person"],
      ];
  }
}
