/* The browser's own change of page. The bill moves from one page to the next, because both
   give it the same name. A browser without it, or a reader who wants calm, just switches. */

import { flushSync } from "react-dom";
import type { AroundNavHandler } from "wouter";
import { calm } from "../shared/ui";

export const withMotion: AroundNavHandler = (navigate, to, options) => {
  const wanted = (options as { transition?: boolean } | undefined)?.transition === true;
  if (!wanted || typeof document.startViewTransition !== "function" || calm()) {
    navigate(to, options);
    return;
  }
  const change = document.startViewTransition(() => flushSync(() => navigate(to, options)));
  // The browser may skip the picture, for example in a hidden tab. The page has changed anyway.
  change.ready.catch(() => undefined);
};
