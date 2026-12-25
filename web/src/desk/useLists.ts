/* The list on the screen, and the one for the headline: who needs a person, under the same filters. */

import { useRef } from "react";
import { useQueue } from "../api/desk";
import { toFilters, type View } from "./filters";

/** When the shown rows were read (ms). Old rows that stay while new ones load keep their time. */
function useReadAt(query: { dataUpdatedAt: number; isPlaceholderData: boolean }): number {
  const last = useRef(Date.now());
  if (!query.isPlaceholderData && query.dataUpdatedAt > 0) last.current = query.dataUpdatedAt;
  return last.current;
}

export function useLists(view: View) {
  const filters = toFilters(view);
  const list = useQueue(view.tab, filters);
  const need = useQueue("needs_human", filters);
  return { list, need, readAt: useReadAt(list), needReadAt: useReadAt(need) };
}
export type Lists = ReturnType<typeof useLists>;
