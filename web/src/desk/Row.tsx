/* One parcel in the queue. INTERFACE: the start page shows a few of them as a picture. */

import type { QueueRow } from "../api/types";

/** `me` is the operator's own name, `readAt` when the row arrived (ms), for the waiting time. */
export function Row(_: {
  row: QueueRow;
  me: string;
  readAt: number;
  compact?: boolean;
  here?: boolean;
}) {
  return null;
}
