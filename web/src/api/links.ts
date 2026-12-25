/* The link to a customer's chat. The server makes a new one each time and ends the one before,
   so all tabs of a visitor share it. It only opens a sample parcel of that visitor. */

import { useCallback, useEffect, useState } from "react";
import { ApiFailure, post } from "./client";

const PLACE = "chat-links";
type Links = Record<string, string>;

function stored(): Links {
  try {
    return JSON.parse(localStorage.getItem(PLACE) ?? "{}") as Links;
  } catch {
    return {};
  }
}

function keep(links: Links): void {
  try {
    localStorage.setItem(PLACE, JSON.stringify(links));
  } catch {
    // Without storage the link lives as long as this page.
  }
}

const making = new Map<string, Promise<string>>();

async function make(conversationId: string): Promise<string> {
  const { path } = await post<{ path: string }>(`/api/demo/chats/${conversationId}/link`);
  const token = path.slice(path.lastIndexOf("/") + 1);
  keep({ ...stored(), [conversationId]: token });
  return token;
}

export type LinkState =
  | { state: "loading"; token: null }
  | { state: "ready"; token: string }
  | { state: "recipient_changed" | "gone" | "failed"; token: null };

/** The token for one of the visitor's own chats, and `renew` for when it stopped working. */
export function useChatLink(conversationId: string | null): LinkState & { renew: () => void } {
  const [link, setLink] = useState<LinkState>({ state: "loading", token: null });
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (conversationId === null) return;
    let current = true;
    const known = stored()[conversationId];
    if (known !== undefined) {
      setLink({ state: "ready", token: known });
      return;
    }
    setLink({ state: "loading", token: null });
    const running = making.get(conversationId) ?? make(conversationId);
    making.set(conversationId, running);
    running
      .then(
        (token) => current && setLink({ state: "ready", token }),
        (error: unknown) => {
          if (!current) return;
          const code = error instanceof ApiFailure ? error.code : "";
          const state =
            code === "recipient_changed" ? code : code === "unknown_chat" ? "gone" : "failed";
          setLink({ state, token: null });
        },
      )
      .finally(() => making.delete(conversationId));
    return () => {
      current = false;
    };
  }, [conversationId, round]);
  const token = link.token;
  const renew = useCallback(() => {
    if (conversationId !== null) {
      // Another tab may have made a newer link already. Then we take that one.
      const { [conversationId]: known, ...others } = stored();
      if (known === token) keep(others);
    }
    setRound((count) => count + 1);
  }, [conversationId, token]);
  return { ...link, renew };
}
