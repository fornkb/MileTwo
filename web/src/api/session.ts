/* Who is looking. A visitor enters without a login and gets parcels of their own. */

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { ApiFailure, get, post, setCsrf } from "./client";
import type { Meta, Session } from "./types";

export const NAME = "Failed-delivery recovery"; // until the server's one setting is read

async function readSession(): Promise<Session | null> {
  try {
    const session = await get<Session>("/api/session");
    setCsrf(session.csrf_token, async () => (await get<Session>("/api/session")).csrf_token);
    return session;
  } catch (error) {
    if (error instanceof ApiFailure && error.status === 401) return null;
    throw error;
  }
}

/** `data` is null for somebody who has not entered yet, and undefined while we do not know. */
export function useSession() {
  return useQuery({ queryKey: ["session"], queryFn: readSession, staleTime: 5 * 60_000 });
}

/** A visitor who already has parcels keeps them. Otherwise the server starts to make five. */
export async function enter(client: QueryClient): Promise<Session> {
  const session = await post<Session>("/api/demo/session");
  setCsrf(session.csrf_token, async () => (await get<Session>("/api/session")).csrf_token);
  const before = client.getQueryData<Session | null>(["session"]);
  client.setQueryData(["session"], session);
  if (before?.csrf_token !== session.csrf_token) {
    // Nothing of an earlier visitor may stay. A reset empties what a page is showing and reads it
    // again. Removing it would leave the page tied to something that never changes any more.
    const kept = new Set<unknown>(["meta", "session"]);
    void client.resetQueries({ predicate: ({ queryKey }) => !kept.has(queryKey[0]) });
  }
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
