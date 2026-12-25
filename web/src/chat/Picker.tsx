/* The visitor's parcels, and the way to one more. */

import { useRef, useState, type FormEvent } from "react";
import { Link } from "wouter";
import type { QueueRow, Reason } from "../api/types";
import { Mini } from "../shared/bill/Bill";
import { Icon } from "../shared/ui";
import { languageName, reasonName, REASONS } from "../shared/words";
import css from "./CustomerSide.module.css";

export type NewParcel = { reason: Reason; language: "en" | "hi" | "ta" };
const SPOKEN: NewParcel["language"][] = ["en", "hi", "ta"];

type PickerProps = { rows: QueueRow[]; row: QueueRow | undefined; add: (parcel: NewParcel) => void };
export function Picker({ rows, row, add }: PickerProps) {
  const box = useRef<HTMLDetailsElement>(null);
  const [wish, setWish] = useState<NewParcel>({ reason: "CUSTOMER_NOT_REACHABLE", language: "hi" });
  const shut = () => {
    if (box.current !== null) box.current.open = false;
  };
  const create = (event: FormEvent) => {
    event.preventDefault();
    shut();
    add(wish);
  };
  return (
    <details
      className={css.picker}
      ref={box}
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        shut();
        box.current?.querySelector("summary")?.focus();
      }}
    >
      <summary>
        <span className={css.wide}>Parcel: </span>
        {row === undefined ? "getting ready" : about(row)}
        <Icon name="down" />
      </summary>
      <div className="pop">
        <h2>Your parcels</h2>
        <ul>
          {rows.map((each) => (
            <li key={each.case_id}>
              <Link
                href={`/try/${each.case_id}`}
                aria-current={each.case_id === row?.case_id ? "true" : undefined}
                onClick={shut}
              >
                <b>{reasonName(each.reason)}</b>
                <span className={css.which}>
                  {[languageName(each.language), each.brand].filter(Boolean).join(", ")}
                </span>
                <Mini proof={each.proof} />
              </Link>
            </li>
          ))}
        </ul>
        <form onSubmit={create}>
          <h2>Make another</h2>
          <label>
            Why it failed
            <select
              value={wish.reason}
              onChange={(event) => setWish({ ...wish, reason: event.target.value as Reason })}
            >
              {Object.entries(REASONS).map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
            </select>
          </label>
          <label>
            Language
            <select
              value={wish.language}
              onChange={(event) =>
                setWish({ ...wish, language: event.target.value as NewParcel["language"] })
              }
            >
              {SPOKEN.map((key) => (
                <option key={key} value={key}>
                  {languageName(key)}
                </option>
              ))}
            </select>
          </label>
          <button>Create it</button>
        </form>
      </div>
    </details>
  );
}

const about = (row: QueueRow): string =>
  [reasonName(row.reason), languageName(row.language)].filter(Boolean).join(", ");
