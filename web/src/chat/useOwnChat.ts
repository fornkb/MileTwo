/* One of the visitor's own chats: the link to it and the talk itself. A link that was replaced
   is renewed once by itself. If that is not enough, the phone says so. Use it in a part that
   has the conversation as its key, so nothing of one chat can show up in another. */

import { useEffect, useRef, useState } from "react";
import { useChat, type ChatHandle } from "../api/chat";
import { useChatLink } from "../api/links";
import type { Chat } from "../api/types";

export type OwnChat = {
  handle: ChatHandle;
  problem: "gone" | "recipient_changed" | "failed" | null;
  renew: () => void;
};

export function useOwnChat(conversationId: string | null): OwnChat {
  const { renew, ...link } = useChatLink(conversationId);
  const handle = useChat(link.token, conversationId ?? undefined);
  const { chat, outgoing, state, resend } = handle;
  const [renewed, setRenewed] = useState(false);
  const [last, setLast] = useState<Chat>();
  const renewedFor = useRef<string | null>(null); // each STOP may ask for one new link
  const repeated = useRef<string | null>(null);
  const [dead, setDead] = useState<string | null>(null); // a link that ended after the renewal
  const gone = state === "gone" && link.token !== null;
  // A STOP that met the old link must not get lost. A yes is never repeated by itself.
  const lost = outgoing.find((each) => each.body.button === "stop" && each.state === "failed");
  const stopId = lost?.body.client_id ?? null;

  useEffect(() => {
    if (chat !== undefined) setLast(chat);
  }, [chat]);

  useEffect(() => {
    if (!gone) return;
    if (!renewed || (stopId !== null && renewedFor.current !== stopId)) {
      renewedFor.current = stopId;
      setRenewed(true);
      renew();
    } else setDead(link.token);
  }, [gone, renewed, stopId, link.token, renew]);

  useEffect(() => {
    if (state !== "open" || !renewed || stopId === null || repeated.current === stopId) return;
    repeated.current = stopId;
    resend(stopId);
  }, [state, renewed, stopId, resend]);

  const broken = link.state !== "ready" && link.state !== "loading" ? link.state : null;
  return {
    // The talk stays on the screen while a new link is made, and so does a half-written message.
    handle: { ...handle, chat: chat ?? last, state: state === "open" ? "open" : "loading" },
    problem: broken ?? (gone && dead === link.token ? "gone" : null),
    renew,
  };
}
