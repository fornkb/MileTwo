/* What a person needs to know before they answer, and the facts of the parcel. */

import type { CaseView } from "../api/types";
import { CustomerPhone } from "../chat/Phone";
import { Masked } from "../shared/ui";
import { languageName, plural } from "../shared/words";
import css from "./Case.module.css";
import { courierSummary } from "./stream";

/** The courier says "pending" once it has sent the payment link. That is not paid yet. */
const PAID: Record<string, string> = {
  COD: "COD",
  PREPAID: "Paid online",
  PREPAID_PENDING: "COD, payment link sent",
};

function payment(view: CaseView): string {
  const mode = view.shipment.payment_mode;
  const link = view.writes.some((write) => write.action === "payment_mode" && write.state === "SUCCEEDED");
  return `${PAID[mode] ?? mode}${link && mode === "COD" ? ", payment link sent" : ""}`;
}

/** How the newest change stands, as long as it is not proven. */
function tried(view: CaseView): string | null {
  const write = view.writes.findLast((each) => each.action !== "opt_out");
  if (write === undefined || write.state === "SUCCEEDED") return null;
  const entries = view.timeline.filter(
    (entry) => entry.key_fingerprint === write.key_fingerprint && (entry.kind === "tms_attempt" || entry.kind === "verification"),
  );
  return entries.length === 0 ? null : courierSummary(entries, write);
}

export type SideShows = "facts" | "phone";
export function Side(props: { view: CaseView; own: boolean; shows: SideShows; show: (what: SideShows) => void }) {
  const { view, own, shows, show } = props;
  const { handover: card, shipment, chat } = view;
  const open = chat !== null && view.row?.tab !== "resolved";
  const said = view.messages.filter((message) => message.sender === "customer");
  const seen = said.filter((message) => message.ai_saw?.sent).length;
  const wants = card.wants;
  const know = card.have.filter((fact) => !/^(Payment|The customer says)/.test(fact) && !wants.includes(fact.split(": ").pop() ?? fact));
  const so = tried(view);
  const same = view.same_failure?.count ?? 0;
  const facts: [string, string][] = [["Courier says", shipment.remark ?? "No remark"]];
  if (view.attempt_dispute) facts.push(["They say", "Nobody came. We did not verify it."]);
  facts.push(["Payment", payment(view)]);
  if (chat?.language) facts.push(["Language", languageName(chat.language)]);
  if (said.length > 0) facts.push(["Read by AI", `${seen} of ${plural(said.length, "message")}`]);
  return (
    <aside className={css.side} aria-label="Details">
      {own && (
        <div className={css.switch} role="group" aria-label="What to show">
          <button aria-pressed={shows === "facts"} onClick={() => show("facts")}>
            Details
          </button>
          <button aria-pressed={shows === "phone"} onClick={() => show("phone")}>
            Customer’s phone
          </button>
        </div>
      )}
      {own && shows === "phone" && chat !== null ? (
        <div className={css.phonebox}>
          <CustomerPhone conversationId={chat.conversation_id} />
        </div>
      ) : (
        <>
          {open && (
            <section className={css.wants}>
              <h2>They want</h2>
              <p className={css.say}>{wants}</p>
              {card.missing.length > 0 && (
                <>
                  <h2>Still missing</h2>
                  <ul className={css.missing}>
                    {card.missing.map((each) => (
                      <li key={each}>{each}</li>
                    ))}
                  </ul>
                </>
              )}
              {know.length > 0 && (
                <>
                  <h2>We know</h2>
                  <p className={css.have}>{know.join(", ")}</p>
                </>
              )}
              {so !== null && (
                <>
                  <h2>Tried so far</h2>
                  <p className={css.have}>{so}</p>
                </>
              )}
            </section>
          )}
          <section className={css.facts}>
            <h2>Parcel</h2>
            <dl>{facts.map(([name, value]) => [<dt key={name}>{name}</dt>, <dd key={`${name}v`}><Masked text={value} /></dd>])}</dl>
          </section>
          {same > 0 && <p className={css.same}>{plural(same, "other parcel has", "other parcels have")} the same trouble.</p>}
        </>
      )}
    </aside>
  );
}
