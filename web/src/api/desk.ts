/* What the desk reads and does. Reads are cached and refreshed by the change feed. Every
   action names the version of the case on the screen, so nobody acts on something unread. */

import { keepPreviousData, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useSyncExternalStore } from "react";
import { ApiFailure, get, patch, post } from "./client";
import { poll } from "./poll";
import type {
  CaseView,
  ChangeFeed,
  ChatNow,
  DemoStatus,
  Execution,
  MetricsReply,
  NewOffer,
  Queue,
  QueueFacets,
  QueueFilters,
  Reason,
  Session,
  Settings,
  SettingsPatch,
  Source,
  Sync,
  Tab,
  TestReport,
  Verification,
} from "./types";

export const QUEUE_MS = 5_000;
export const CASE_MS = 2_000;
export const PAGE = 100;

/* ---------------------------------------------------------------- reads */

const HEAL_MS = 4_000;
/** The feed names every change once. If the read after it fails, nobody would ask for it again,
    so a failed read repeats itself until it works. */
const heals = {
  refetchInterval: ({ state }: { state: { error: unknown } }): number | false =>
    state.error instanceof ApiFailure && state.error.passing ? HEAL_MS : false,
};

export function useQueue(tab: Tab, filters: QueueFilters = {}, enabled = true) {
  return useQuery({
    queryKey: ["queue", tab, filters],
    queryFn: ({ signal }) =>
      get<Queue>("/api/desk/cases", { tab, limit: PAGE, ...filters }, signal),
    placeholderData: keepPreviousData, // the old rows stay while the new ones load
    enabled,
    ...heals,
  });
}

export function useFacets(source?: Source) {
  return useQuery({
    queryKey: ["facets", source ?? null],
    queryFn: ({ signal }) => get<QueueFacets>("/api/desk/facets", { source }, signal),
    staleTime: 60_000,
    ...heals,
  });
}

export function useCase(id: string | null) {
  return useQuery({
    queryKey: ["case", id],
    queryFn: ({ signal }) => get<CaseView>(`/api/desk/cases/${id}`, undefined, signal),
    enabled: id !== null,
    ...heals,
    retry: (count, error) => !(error instanceof ApiFailure && error.status === 404) && count < 2,
  });
}

/**
 * Keeps the queue and the open case fresh from one ordered feed with a cursor. After a break it
 * goes on where it stopped, so nothing is missed. Mount it once per page.
 */
export function useDeskFeed(everyMs: number, source?: Source): void {
  const client = useQueryClient();
  const speed = useRef(everyMs);
  speed.current = everyMs;
  useEffect(() => {
    let cursor: string | null = null;
    const loop = poll(
      async (signal) => {
        const params = { after: cursor, source };
        const feed = await get<ChangeFeed>("/api/desk/changes", params, signal).catch((error) => {
          // A cursor that the server no longer knows. Start again from now, and read all once.
          if (error instanceof ApiFailure && error.code === "bad_cursor") cursor = null;
          // The session has ended. Every page has to learn it, not only this loop.
          if (error instanceof ApiFailure && error.status === 401) {
            void client.invalidateQueries({ queryKey: ["session"] });
          }
          throw error;
        });
        const session = client.getQueryData<Session | null>(["session"]);
        if (session && session.mark !== feed.mark) {
          // Another tab entered as somebody else. This page must not mix the two.
          await client.invalidateQueries({ queryKey: ["session"] });
          return false;
        }
        const news = cursor === null || feed.changes.length > 0;
        cursor = feed.cursor;
        // Asking again before these answers are here would cancel them. With a slow server
        // and steady news the page would then never see any.
        if (news) await refresh(client);
        return feed.more;
      },
      () => speed.current,
    );
    return loop.stop;
  }, [client, source]);
}

const LIVE = new Set<unknown>(["queue", "case", "facets", "demo", "metrics", "settings"]);
/** Everything on the screen is read again, not only the parcel that a change names. A STOP also
    ends the chats of the customer's other parcels, and a new failure replaces an old case. */
export const refresh = (client: QueryClient): Promise<void> =>
  client.invalidateQueries({ predicate: ({ queryKey }) => LIVE.has(queryKey[0]) });

/* ---------------------------------------------------------------- actions */

export type Done<T> = { ok: true; now: T } | { ok: false; failure: ApiFailure };

async function attempt<T>(client: QueryClient, run: () => Promise<T>): Promise<Done<T>> {
  try {
    return { ok: true, now: await run() };
  } catch (error) {
    if (!(error instanceof ApiFailure)) throw error;
    if (error.code === "other_session") void client.invalidateQueries({ queryKey: ["session"] });
    return { ok: false, failure: error };
  } finally {
    void refresh(client); // after a 409 too, so the screen shows what really happened
  }
}

/** Everything a person can do in one chat. `version` is the one on their screen. */
export function useChatActions(view: CaseView | undefined) {
  const client = useQueryClient();
  const chat = view?.chat ?? null;
  const act = <T>(action: string, body: Record<string, unknown> = {}): Promise<Done<T>> => {
    if (chat === null) throw new Error("this parcel has no chat yet");
    const path = `/api/desk/chats/${chat.conversation_id}/${action}`;
    return attempt(client, () => post<T>(path, { version: chat.version, ...body }));
  };
  return {
    takeOver: () => act<ChatNow>("take-over"),
    giveBack: () => act<ChatNow>("give-back"),
    confirmRecipient: () => act<ChatNow>("confirm-recipient"),
    /** The same `clientId` for every try of the same text, so it is never sent twice. */
    say: (text: string, clientId: string) =>
      act<ChatNow>("messages", { text, client_id: clientId }),
    offer: (change: NewOffer, clientId: string) =>
      act<ChatNow>("offers", { change, client_id: clientId }),
    /** Books exactly the offer the customer said yes to. */
    confirm: (offerId: string) => act<Execution>("confirm", { offer_id: offerId }),
    /** Only reads the courier's record. It never sends the change again. */
    verify: (writeId: string) =>
      attempt(client, () => post<Verification>(`/api/desk/writes/${writeId}/verify`)),
  };
}

/* ---------------------------------------------------------------- sync now */

const RUNNING = new Set<Sync["state"]>(["queued", "running"]);

export function useSync() {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["sync"],
    queryFn: ({ signal }) => get<Sync>("/api/ops/sync", undefined, signal),
    refetchInterval: ({ state }) =>
      state.data !== undefined && RUNNING.has(state.data.state) ? 1_500 : 30_000,
  });
  return {
    sync: query.data,
    running: query.data !== undefined && RUNNING.has(query.data.state),
    start: async (): Promise<Done<Sync>> => {
      const done = await attempt(client, () => post<Sync>("/api/ops/sync"));
      if (done.ok) client.setQueryData(["sync"], done.now);
      else void client.invalidateQueries({ queryKey: ["sync"] });
      return done;
    },
  };
}

/* ---------------------------------------------------------------- results, settings, tests */

export function useMetrics(from: string, to: string) {
  return useQuery({
    queryKey: ["metrics", from, to],
    queryFn: ({ signal }) => get<MetricsReply>("/api/desk/metrics", { from, to }, signal),
    placeholderData: keepPreviousData,
    ...heals,
  });
}

export function useTestReport() {
  return useQuery({
    queryKey: ["tests"],
    queryFn: ({ signal }) => get<TestReport>("/api/desk/tests", undefined, signal),
  });
}

export function useSettings() {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["settings"],
    queryFn: ({ signal }) => get<Settings>("/api/desk/settings", undefined, signal),
    ...heals,
  });
  return {
    query,
    /** Send only what was changed. The answer holds everything as it is stored now. */
    save: async (change: SettingsPatch): Promise<Done<Settings>> => {
      try {
        const now = await patch<Settings>("/api/desk/settings", change);
        client.setQueryData(["settings"], now);
        return { ok: true, now };
      } catch (error) {
        if (!(error instanceof ApiFailure)) throw error;
        if (error.code === "other_session") void client.invalidateQueries({ queryKey: ["session"] });
        return { ok: false, failure: error };
      }
    },
  };
}

/* ---------------------------------------------------------------- a visitor's own parcels */

export function useDemoStatus(enabled = true) {
  return useQuery({
    queryKey: ["demo"],
    queryFn: ({ signal }) => get<DemoStatus>("/api/demo/status", undefined, signal),
    enabled,
    // The first parcels are made while the visitor reads. Then the change feed is enough.
    refetchInterval: ({ state }) => ((state.data?.pending ?? 1) > 0 ? 1_500 : false),
  });
}

export function useDemoTools() {
  const client = useQueryClient();
  return {
    addParcel: (reason: Reason, language: "en" | "hi" | "ta") =>
      attempt(client, () =>
        post<{ preparing: number }>("/api/demo/cases", { reason_code: reason, language }),
      ),
    /** The reminder, or the handover after it, comes now instead of in an hour. */
    skipWait: (conversationId: string) =>
      attempt(client, () =>
        post<{ moved: boolean }>(`/api/demo/chats/${conversationId}/skip-wait`),
      ),
  };
}

/* ---------------------------------------------------------------- is the screen behind? */

/** When the oldest list or case on the screen was read, if reading it again failed since. */
export function useBehind(): number | null {
  const cache = useQueryClient().getQueryCache();
  return useSyncExternalStore(
    (tell) => cache.subscribe(tell),
    () =>
      cache
        .findAll({ type: "active", predicate: ({ queryKey: [kind] }) => kind === "queue" || kind === "case" })
        .filter(({ state }) => state.data !== undefined && state.error instanceof ApiFailure && state.error.passing)
        .reduce<number | null>((oldest, { state }) => Math.min(oldest ?? Infinity, state.dataUpdatedAt), null),
  );
}
