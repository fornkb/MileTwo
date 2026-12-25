/* "How did this happen?", ready to copy for the client. */

import { useEffect, useRef } from "react";
import type { CaseView } from "../api/types";
import { cx, Icon, Masked, toast } from "../shared/ui";
import { clockText, plural } from "../shared/words";
import { asText, explain } from "./chain";
import css from "./Explain.module.css";

export async function copy(text: string, done: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast(done);
  } catch {
    toast("Your browser did not allow copying.");
  }
}

export function Explain({ view, close }: { view: CaseView; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const open = dialog.current;
    open?.showModal();
    return () => open?.close(); // gives the focus back to the button that opened it
  }, []);
  const told = explain(view);
  const others = view.same_failure?.count ?? 0;
  return (
    <dialog
      ref={dialog}
      className={css.explain}
      aria-labelledby="explain"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      onClick={(event) => event.target === event.currentTarget && close()}
    >
      <div className={css.sheet}>
        <header>
          <h2 id="explain">{told.title}</h2>
          <button className="quiet" onClick={close} aria-label="Close">
            <Icon name="close" />
          </button>
        </header>
        <p className={css.short}>
          <Masked text={told.short} />
        </p>
        <ol className={css.chain}>
          {told.links.map((link, n) => (
            <li key={n} className={cx(link.who === "us" && css.us, link.who === "courier" && css.courier, link.strong && css.strong)}>
              <time dateTime={link.at}>{clockText(link.at)}</time>
              <span>
                <Masked text={link.text} />
              </span>
            </li>
          ))}
        </ol>
        <p>
          <b>What we don’t know: </b>
          {told.unknown}
          {others > 0 && ` ${plural(others, "other parcel has", "other parcels have")} the same trouble.`}
        </p>
        <footer>
          <button className="primary" onClick={() => void copy(asText(view, told), "Copied, without private details")}>
            Copy for the client
          </button>
        </footer>
      </div>
    </dialog>
  );
}
