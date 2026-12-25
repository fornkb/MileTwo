/* Who is looking. A visitor enters without a login and gets parcels of their own. */

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { ApiFailure, get, post, setCsrf } from "./client";
import type { Meta, Session } from "./types";

export const NAME = "Failed-delivery recovery"; // until the server's one setting is read

const read = () => get<Session>("/api/session");

/** Remembers whose clicks these are. */
function know(session: Session): void {
  setCsrf(session.csrf_token, async () => {
    const now = await read();
    if (now.mark === session.mark) return now.csrf_token;
    throw new ApiFailure(409, "other_session", "Somebody else entered in this browser.");
  });
}

/** Nothing of an earlier person may stay. A reset empties what a page is showing and reads it
    again. Removing it would leave the page tied to something that never changes any more. */
function remember(client: QueryClient, now: Session): void {
  const before = client.getQueryData<Session | null>(["session"]);
  know(now);
  client.setQueryData(["session"], now); // first, so the pages know who asks
  if (before === undefined || before?.mark === now.mark) return;
  const kept = new Set<unknown>(["meta", "session", now.kind === "staff" && "demo"]);
  void client.resetQueries({ predicate: ({ queryKey }) => !kept.has(queryKey[0]) });
}

async function readSession(client: QueryClient): Promise<Session | null> {
  try {
    const session = await read();
    remember(client, session);
    return session;
  } catch (error) {
    if (error instanceof ApiFailure && error.status === 401) return null;
    throw error;
  }
}

/** `data` is null for somebody who has not entered yet, and undefined while we do not know. */
export function useSession() {
  const client = useQueryClient();
  return useQuery({
    queryKey: ["session"],
    queryFn: () => readSession(client),
    staleTime: 5 * 60_000,
  });
}

/** A visitor who already has parcels keeps them. Otherwise the server starts to make five. */
export async function enter(client: QueryClient): Promise<Session> {
  const session = await post<Session>("/api/demo/session");
  remember(client, session);
  void client.invalidateQueries({ queryKey: ["demo"] }); // given-up parcels may start again
  return session;
}

export function useEnter(): () => Promise<Session> {
  const client = useQueryClient();
  return () => enter(client);
}

export function useDisplayName(): string {
  const { data } = useQuery({
    queryKey: ["meta"],
    queryFn: () => get<Meta>("/api/meta"),
    staleTime: Infinity,
  });
  return data?.display_name ?? NAME;
}
