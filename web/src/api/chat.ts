/* One customer chat, for whoever holds its link. Two rules decide everything here:
   - A yes belongs to what the customer had on the screen. So every message carries `after`,
     the last number they saw, and a yes or no button also carries its offer.
   - One message is one `client_id` with one content. Sending again repeats exactly that, so
     nothing is ever said twice. */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiFailure, get, newId, post } from "./client";
import { poll, type Loop } from "./poll";
import type { Chat, ChatAnswer, ChatMessage, QuickReply, SayBody } from "./types";

export const CHAT_MS = 2_000;
const TRIES = 6; // for an answer that says "ask again", such as while the courier is slow

/** A message on its way, or one that did not get through. */
export type Outgoing = {
  body: SayBody;
  text: string; // as the customer sees it
  at: number;
  state: "sending" | "failed";
  why: ApiFailure | null;
  arrived: boolean; // already among the stored messages, only its answer is still open
};

export type ChatHandle = {
  /** Undefined until the first answer. It stays when the connection is lost. */
  chat: Chat | undefined;
  outgoing: Outgoing[];
  /** An earlier result that was told again. It is no stored message, so it has no number. */
  repeated: string[];
  state: "loading" | "open" | "gone";
  /** There is a link that works, so a STOP can be sent, also before the chat has loaded. */
  linked: boolean;
  /** The last try to read failed. What is on the screen may be old. */
  stale: boolean;
  /** We are waiting for the answer to a message. */
  waiting: boolean;
  say: (text: string) => void;
  tap: (reply: QuickReply) => void;
  stop: () => void;
  resend: (clientId: string) => void;
};

/** Our first message asks for the word STOP, so the typed word is as strong as the button. */
export const isStop = ({ button, text = "" }: SayBody): boolean =>
  button === "stop" || /^\s*stop[\s.!]*$/i.test(text);

const pause = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/** Messages are kept by number. The server may send one twice, but never leaves one out. */
export function merge(before: Chat | undefined, next: Chat): Chat {
  if (before === undefined) return next;
  const all = new Map(before.messages.map((message) => [message.seq, message]));
  for (const message of next.messages) all.set(message.seq, message);
  const messages: ChatMessage[] = [...all.values()].sort((a, b) => a.seq - b.seq);
  // An older answer that arrives late may add messages, but it must not turn back the state.
  return next.last_seq < before.last_seq ? { ...before, messages } : { ...next, messages };
}

/** `chatId` says that another token is only a new link to the same chat. */
export function useChat(token: string | null, chatId?: string): ChatHandle {
  const [chat, setChat] = useState<Chat>();
  const [outgoing, setOutgoing] = useState<Outgoing[]>([]);
  const [repeated, setRepeated] = useState<string[]>([]);
  const [gone, setGone] = useState(false);
  const [stale, setStale] = useState(false);
  const loop = useRef<Loop | null>(null);
  const seen = useRef(0); // where the next look starts
  const live = useRef<string | null>(null);
  const owner = useRef<string | undefined>(undefined);

  const show = useCallback((next: Chat) => {
    seen.current = Math.max(seen.current, next.last_seq);
    setChat((before) => merge(before, next));
    const arrived = new Set(next.messages.map((message) => message.client_id));
    setOutgoing((list) =>
      list
        .map((each) => (arrived.has(each.body.client_id) ? { ...each, arrived: true } : each))
        .filter((each) => !each.arrived || each.state === "sending"),
    );
  }, []);

  useEffect(() => {
    live.current = token;
    seen.current = 0;
    setChat(undefined);
    // A new link to the same chat: what did not get through stays, so nobody's words are lost.
    const same = chatId !== undefined && owner.current === chatId;
    owner.current = chatId;
    setOutgoing((list) =>
      same ? list.map((each) => (each.arrived ? each : { ...each, state: "failed" })) : [],
    );
    setRepeated([]);
    setGone(false);
    setStale(false);
    if (token === null) return;
    loop.current = poll(
      async (signal) => {
        try {
          const next = await get<Chat>(`/api/chat/${token}`, { after: seen.current }, signal);
          if (signal.aborted) return false;
          show(next);
          setStale(false);
        } catch (error) {
          if (signal.aborted) throw error;
          if (error instanceof ApiFailure && (error.status === 404 || error.status === 410)) {
            setGone(true);
            loop.current?.stop();
          } else setStale(true);
          throw error;
        }
        return false;
      },
      () => CHAT_MS,
    );
    return () => {
      loop.current?.stop();
      loop.current = null;
      live.current = null;
    };
  }, [token, chatId, show]);

  const mark = (clientId: string, change: Partial<Outgoing>): void =>
    setOutgoing((list) =>
      list
        .map((each) => (each.body.client_id === clientId ? { ...each, ...change } : each))
        .filter((each) => !each.arrived || each.state === "sending"),
    );

  const deliver = useCallback(
    async (body: SayBody) => {
      const mine = live.current;
      if (mine === null) return;
      const stop = isStop(body);
      for (let tries = 1; live.current === mine; tries += 1) {
        try {
          const answer = await post<ChatAnswer>(`/api/chat/${mine}/messages`, body);
          if (live.current !== mine) return;
          show(answer);
          setOutgoing((list) => list.filter((each) => each.body.client_id !== body.client_id));
          setRepeated(answer.repeated);
          loop.current?.again();
          return;
        } catch (error) {
          if (live.current !== mine) return;
          if (!(error instanceof ApiFailure)) throw error;
          if (error.status === 404 || error.status === 410) {
            mark(body.client_id, { state: "failed", why: error });
            setGone(true);
            loop.current?.stop();
            return;
          }
          // A STOP goes on until it got through. Anything else waits for the customer's wish.
          const again = stop ? error.passing : error.status === 503 && tries < TRIES;
          if (!again) {
            mark(body.client_id, { state: "failed", why: error });
            return;
          }
          if (stop) mark(body.client_id, { why: error });
          await pause(Math.min(20, error.retryAfter ?? 2 * tries) * 1000);
        }
      }
    },
    [show],
  );

  const onScreen = chat?.last_seq ?? 0;
  const send = useCallback(
    (text: string, more: Omit<SayBody, "client_id" | "after">) => {
      if (live.current === null) return; // no link yet, so nothing could be sent
      const body: SayBody = { client_id: newId(), after: onScreen, ...more };
      setRepeated([]);
      setOutgoing((list) => [
        ...list,
        { body, text, at: Date.now(), state: "sending", why: null, arrived: false },
      ]);
      void deliver(body);
    },
    [deliver, onScreen],
  );

  const offerId = chat?.offer_id ?? null;
  return useMemo(
    () => ({
      chat,
      outgoing: outgoing.filter((each) => !each.arrived),
      repeated,
      state: gone ? "gone" : chat === undefined ? "loading" : "open",
      linked: token !== null && !gone,
      stale,
      waiting: outgoing.some((each) => each.state === "sending"),
      say(text) {
        const trimmed = text.trim();
        if (trimmed) send(trimmed, { text: trimmed });
      },
      tap(reply) {
        const bound = reply.button === "yes" || reply.button === "no";
        if (bound && offerId === null) return; // the offer is over, so the tap means nothing
        send(reply.label, {
          button: reply.button,
          ...(bound && offerId !== null ? { offer_id: offerId } : {}),
        });
      },
      stop: () => send("STOP", { button: "stop" }),
      resend(clientId) {
        const found = outgoing.find((each) => each.body.client_id === clientId);
        if (found === undefined || found.state !== "failed") return;
        mark(clientId, { state: "sending", why: null });
        void deliver(found.body);
      },
    }),
    [token, chat, outgoing, repeated, gone, stale, offerId, send, deliver],
  );
}
