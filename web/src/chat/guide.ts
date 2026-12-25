/* One headline says what is going on and what to do. It replaces instructions. */

import type { CaseView, Chat, QueueRow } from "../api/types";
import { choiceText, dayText } from "../shared/words";

export type Asked = "house" | "landmark" | "pincode" | "time";

/** What the visitor's case adds to the chat itself. */
export type Moment = {
  chat: Chat;
  row: QueueRow;
  asked: Asked | null; // what our last message asked for
  day: string | null; // the day they named, while the time is missing
};
export type Guide = { title: string; text: string; next?: { text: string; to: "desk" | "other" } };

export const GETTING_READY: Guide = {
  title: "Getting your parcel ready.",
  text: "We create it in the courier’s test system.",
};
export const KEEP_TRYING: Guide = {
  title: GETTING_READY.title,
  text: "The courier’s test system did not answer. We keep trying.",
};

const ADDRESS: Record<string, Asked> = {
  ask_address: "house",
  ask_address_change: "house",
  address_refused: "house",
  pincode_unserved: "house",
  pincode_unchecked: "pincode",
  ask_house: "house",
  ask_landmark: "landmark",
  ask_pin: "pincode",
  ask_pincode: "pincode",
};

export function momentOf(chat: Chat, row: QueueRow, view: CaseView | undefined): Moment {
  const ours = view?.messages.filter((each) => each.sender !== "customer").at(-1);
  const day = view?.handover.day ?? null;
  const time = chat.quick_replies.some((reply) => reply.kind === "slot");
  const asked = ADDRESS[ours?.template ?? ""] ?? (time && day !== null ? "time" : null);
  return { chat, row, asked, day };
}

/** The automation waits, because a person answers or has to answer next. */
export const withPerson = (chat: Chat): boolean =>
  (chat.answered_by === "person" || chat.handed_over) && chat.status === "open";

/** Something was changed, but no delivery is booked: easy to forget. */
export function needsDay({ chat, row }: Moment): boolean {
  const { courier } = chat.proof;
  if (courier.state !== "shows" || courier.value === null) return false;
  const small = courier.value.action === "address" || courier.value.action === "payment_mode";
  return small && !row.done_so_far.includes("reattempt");
}

export function guide(moment: Moment): Guide {
  const { chat, row, asked, day } = moment;
  const { customer, booking, courier } = chat.proof;
  const desk = { text: "Answer as the operator", to: "desk" } as const;
  if (chat.opted_out) {
    return {
      title: "You will not hear from us again.",
      text:
        courier.state === "shows"
          ? "One goodbye, then silence. The courier knows too."
          : booking.state === "none"
            ? "One goodbye, then silence."
            : "One goodbye, then silence. We are telling the courier.",
      next: { text: "Try another parcel", to: "other" },
    };
  }
  if (chat.status === "confirming") {
    if (courier.state === "unknown") {
      return {
        title: "No clear answer from the courier.",
        text: "So we don’t say it’s booked. We look at their record, then try again.",
      };
    }
    return booking.state === "sent"
      ? {
          title: "Now we check their record.",
          text: "The courier said OK. We read the parcel back to be sure.",
        }
      : {
          title: "Booking it with the courier.",
          text: "We send exactly what you said yes to.",
        };
  }
  if (withPerson(chat)) {
    if (booking.state === "ready") {
      return {
        title: "You said yes. The operator books it.",
        text: "Switch sides to finish it.",
        next: { ...desk, text: "Book it as the operator" },
      };
    }
    if (chat.offer !== null) {
      return { title: "An operator made you an offer.", text: "Say yes, or ask for something else." };
    }
    if (courier.state === "differs") {
      return {
        title: "The courier has a different time.",
        text: "A person sorts it out. You are not told that it’s booked.",
        next: desk,
      };
    }
    if (courier.state === "unknown") {
      return {
        title: "We could not prove it.",
        text: "So a person looks at it. You are not told that it’s booked.",
        next: desk,
      };
    }
    return row.owner === "human"
      ? {
          title: "A person is answering you now.",
          text: "Automatic replies are off. Switch sides to write back.",
          next: desk,
        }
      : {
          title: "A person takes over from here.",
          text: "Switch sides and be that person.",
          next: desk,
        };
  }
  if (chat.offer !== null) return offered(chat.offer.value);
  if (asked !== null && asked !== "time") {
    return {
      title: "Type the missing part of the address.",
      text: "Please make one up, for example “House 14”.",
    };
  }
  if (courier.state === "shows" && (chat.status === "done" || needsDay(moment))) {
    if (needsDay(moment)) {
      return {
        title: "Saved, and the courier has it.",
        text: "There is no new delivery day yet. Pick one in the chat.",
      };
    }
    return {
      title:
        courier.value?.action === "rto"
          ? "It goes back, and the courier knows."
          : "Booked, and the courier has it.",
      text: "We read the courier’s own record. All three copies match.",
      next: { text: "See it as the operator", to: "desk" },
    };
  }
  if (chat.closed) {
    return {
      title: "This chat is over.",
      text: "The courier’s record was not changed.",
      next: { text: "Try another parcel", to: "other" },
    };
  }
  if (asked === "time" && day !== null) {
    return {
      title: `What time on ${dayText(day)}?`,
      text: "Pick one in the chat. Nothing is booked yet.",
    };
  }
  if (customer.state !== "none" || chat.messages.some((each) => each.sender === "customer")) {
    return {
      title: "Go on, answer in the chat.",
      text: "Pick a day, or type what you would really say.",
    };
  }
  return first(row);
}

function offered(value: NonNullable<Chat["offer"]>["value"]): Guide {
  switch (value.action) {
    case "address":
      return {
        title: "Is this address right?",
        text: "Only you see it in full. The operator sees black bars.",
      };
    case "payment_mode":
      return { title: "Say yes to paying online.", text: "Nothing changes until you do." };
    case "rto":
      return { title: "Send it back?", text: "Nothing is cancelled until you say yes." };
    default:
      return {
        title: `Say yes to ${choiceText(value)}.`,
        text: "Nothing is booked until you do. You can still change your mind.",
      };
  }
}

function first({ reason, brand }: QueueRow): Guide {
  const writes = `This is your phone. ${brand} is writing to you.`;
  switch (reason) {
    case "ADDRESS_ISSUE":
      return {
        title: "They could not find your house.",
        text: "This is your phone. Tell them where it is. Please make up an address.",
      };
    case "COD_NOT_READY":
      return {
        title: "You had no cash at the door.",
        text: "This is your phone. Pay online instead, or pick another day.",
      };
    case "FUTURE_DELIVERY_REQUESTED":
      return { title: "You asked them to come later. When?", text: writes };
    case "CUSTOMER_REFUSED":
      return {
        title: "You refused the parcel.",
        text: "This is your phone. Send it back, or give it another chance.",
      };
    default:
      return { title: "You missed a delivery. Pick a new day.", text: writes };
  }
}
