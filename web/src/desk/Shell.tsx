/* The frame of every operator page. INTERFACE: results, tests and settings use it too. */

import type { ReactNode } from "react";

/**
 * Top bar with Queue, Results, Tests, Settings, the sync line and "Customer's side", and the
 * line that says when the connection is gone. Sends somebody without a session to the start.
 * `feedMs` is the pause between two looks at the change feed.
 */
export function Shell(_: { feedMs?: number; children: ReactNode }) {
  return null;
}
