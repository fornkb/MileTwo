/* The customer's phone. INTERFACE: other areas use exactly these two parts. */

import type { ChatHandle } from "../api/chat";

/** Draws one chat. With `still` it is only a picture: no buttons, no box to write in. */
export function Phone(_: { handle: ChatHandle; still?: boolean }) {
  return null;
}

/** The phone of one of the visitor's own parcels. It gets the link by itself. */
export function CustomerPhone(_: { conversationId: string }) {
  return null;
}
