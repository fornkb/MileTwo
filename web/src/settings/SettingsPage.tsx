/* Settings: pause, AI, reminders and what each brand allows. Each change is saved at once. */

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { ApiFailure } from "../api/client";
import { useSettings } from "../api/desk";
import { useSession } from "../api/session";
import type { BrandRules, Language, Settings } from "../api/types";
import { Failed, Loading } from "../desk/Browse";
import { Shell } from "../desk/Shell";
import { Icon, toast, useTitle } from "../shared/ui";
import { LANGS } from "../shared/words";
import { flipped, notSaved, quietText, readMinutes, withChange, type BrandChange, type Change } from "./changes";
import css from "./Settings.module.css";

const SAVED = "Saved";

/** Shows a change at once and saves one after the other, so quick clicks keep their order. */
function useChanges() {
  const { query, save } = useSettings();
  const client = useQueryClient();
  const [open, setOpen] = useState<Change[]>([]);
  const [problem, setProblem] = useState("");
  const [cue, setCue] = useState("");
  const line = useRef(Promise.resolve());
  useEffect(() => {
    if (cue !== SAVED) return;
    const timer = setTimeout(() => setCue(""), 4_000); // it lies over the page while that is scrolled
    return () => clearTimeout(timer);
  }, [cue]);
  const change = (what: Change, news?: string): void => {
    setProblem("");
    setCue("");
    setOpen((all) => [...all, what]);
    line.current = line.current.then(async () => {
      let failure: ApiFailure | null = null;
      let ok = false;
      try {
        const reply = await save(what);
        ok = reply.ok;
        if (!reply.ok) failure = reply.failure;
      } catch {
        // Not an answer of our server. The sentence below says that nothing was saved.
      }
      setOpen((all) => all.filter((each) => each !== what));
      if (ok) {
        setCue(SAVED);
        if (news !== undefined) toast(news);
        return;
      }
      setProblem(notSaved(failure));
      void client.invalidateQueries({ queryKey: ["settings"] }); // what is really stored
    });
  };
  const shown = query.data && open.reduce(withChange, query.data);
  // An alert says more than the cue, so the two never stand there together.
  const said = open.length > 0 ? "Saving…" : problem ? "" : cue;
  return { query, shown, change, problem, setProblem, said, setCue };
}

/** Stays in view while the page scrolls, because the brands stand far below the heading. */
const SaveCue = ({ said }: { said: string }) => (
  <div className={css.cue}>
    <p role="status">
      {said === SAVED && <Icon name="tick" />}
      {said}
    </p>
  </div>
);

function Toggle(props: { title: string; text: string; on: boolean; disabled?: boolean; flip: () => void }) {
  const { title, text, on, disabled, flip } = props;
  const id = useId();
  return (
    <label className={css.toggle}>
      <input type="checkbox" role="switch" checked={on} disabled={disabled} onChange={flip} aria-labelledby={id} aria-describedby={`${id}-text`} />
      <span>
        <b id={id}>{title}</b>
        <small id={`${id}-text`}>{text}</small>
      </span>
    </label>
  );
}

/** Saved when the person leaves the box or presses Enter. What they typed stays until then. */
function Minutes(props: { title: string; after: string; value: number; save: (minutes: number) => void; say: (cue: string) => void }) {
  const { title, after, value, save, say } = props;
  const [typed, setTyped] = useState<string | null>(null);
  const id = useId();
  const bad = typed !== null && readMinutes(typed) === null;
  const leave = (): void => {
    if (typed === null || bad) return;
    const minutes = readMinutes(typed);
    if (minutes !== null && minutes !== value) save(minutes);
    else say("");
    setTyped(null);
  };
  return (
    <label className={css.num}>
      <b>{title}</b>
      <span>
        <input
          type="number"
          inputMode="numeric"
          min={1}
          max={1440}
          value={typed ?? value}
          aria-invalid={bad}
          aria-describedby={bad ? id : undefined}
          onChange={(event) => {
            setTyped(event.target.value);
            say(readMinutes(event.target.value) === null ? "" : "Press Enter to save");
          }}
          onBlur={leave}
          onKeyDown={(event) => event.key === "Enter" && leave()}
        />{" "}
        {after}
      </span>
      {bad && (
        <small className="alert" id={id}>
          Not saved. Write a whole number from 1 to 1440.
        </small>
      )}
    </label>
  );
}

const ACTIONS: Record<BrandRules["actions"][number], string> = {
  reattempt: "New time",
  address: "Address",
  payment_mode: "Online payment",
  rto: "Return",
};

const LANGUAGE_ORDER = Object.keys(LANGS) as Language[]; // as everywhere at the desk

type Flip = Omit<BrandChange, "brand">;
function Tick<T extends Language | BrandRules["actions"][number]>(props: { list: T[]; entry: T; name: string; save: (flip: Flip) => void; refuse: () => void }) {
  const { list, entry, name, save, refuse } = props;
  const flip = (): void => {
    const next = flipped(list, entry);
    if (next === null) refuse();
    else save(next);
  };
  return (
    <td>
      <label>
        <span className="sr">{name}</span>
        <input type="checkbox" checked={list.includes(entry)} onChange={flip} />
      </label>
    </td>
  );
}

function Brands({ settings, change, refuse }: { settings: Settings; change: (what: Change) => void; refuse: (why: string) => void }) {
  const { brands, all_actions } = settings;
  const languagesHere = LANGUAGE_ORDER.filter((each) => settings.all_languages.includes(each));
  if (brands.length === 0) {
    return (
      <section className={css.none}>
        <h2>What each brand allows</h2>
        <p>A brand appears here with its first parcel.</p>
      </section>
    );
  }
  return (
    <div className={css.scrollx}>
      <table className={css.policy}>
        <caption>What each brand allows</caption>
        <thead>
          <tr>
            {["Brand", "Tone", ...languagesHere.map((each) => LANGS[each]), ...all_actions.map((each) => ACTIONS[each])].map((head) => (
              <th scope="col" key={head}>
                {head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {brands.map(({ brand, tone, languages, actions }) => {
            const set = (what: Flip): void => change({ brands: [{ brand, ...what }] });
            return (
              <tr key={brand}>
                <th scope="row">{brand}</th>
                <td>
                  <select aria-label={`Tone, ${brand}`} value={tone} onChange={(event) => set({ tone: event.target.value as BrandRules["tone"] })}>
                    <option value="friendly">Friendly</option>
                    <option value="formal">Formal</option>
                  </select>
                </td>
                {languagesHere.map((each) => (
                  <Tick key={each} list={languages} entry={each} name={`${LANGS[each]}, ${brand}`} save={set} refuse={() => refuse(`Not changed. ${brand} needs at least one language.`)} />
                ))}
                {all_actions.map((each) => (
                  <Tick key={each} list={actions} entry={each} name={`${ACTIONS[each]}, ${brand}`} save={set} refuse={() => refuse(`Not changed. ${brand} needs at least one thing that customers can choose.`)} />
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function SettingsForm({ visitor }: { visitor: boolean }) {
  const { query, shown, change, problem, setProblem, said, setCue } = useChanges();
  if (shown === undefined) {
    return query.isError ? (
      <Failed title="The settings did not load" error={query.error} again={() => void query.refetch()} />
    ) : (
      <Loading what="the settings" />
    );
  }
  const { ai, remind_after_minutes: remind, hand_over_after_minutes: handOver } = shown;
  const automatic = shown.mode === "autonomous";
  const quiet = quietText(shown.quiet_hours);
  return (
    <>
      <SaveCue said={said} />
      <div className={css.head}>
        <h1>Settings</h1>
        <p>{visitor ? "They change only your own parcels." : "They change all live parcels, for everybody at this desk."}</p>
      </div>
      <p role="alert" className={css.problem}>
        {problem || (query.failureCount > 0 && "The settings could not be read again. These are the last ones we got.")}
      </p>
      <section className={css.switches} aria-label="Automatic work">
        <Toggle
          title="Automatic replies"
          text="Off stops new messages and bookings. STOP still works, and so do people."
          on={automatic}
          flip={() => change({ mode: automatic ? "paused" : "autonomous" }, automatic ? "Paused. No automatic messages or bookings." : "Automatic replies are on")}
        />
        <Toggle
          title="AI for unclear messages"
          text={ai.allowed_here ? "It sees the text without private details. It never writes to a customer and never decides." : "Off for the whole server. Fixed rules read every message."}
          on={ai.in_use}
          disabled={!ai.allowed_here}
          flip={() => change({ ai_enabled: !ai.enabled }, ai.enabled ? "AI off. Fixed rules read every message." : "AI on")}
        />
        <Minutes title="Remind after" after="minutes of silence" value={remind.value ?? remind.default} save={(minutes) => change({ remind_after_minutes: minutes })} say={setCue} />
        <Minutes title="Ask a person after" after="more minutes" value={handOver.value ?? handOver.default} save={(minutes) => change({ hand_over_after_minutes: minutes })} say={setCue} />
        {quiet && <p className={css.quiet}>{quiet}</p>}
      </section>
      <Brands settings={shown} change={change} refuse={setProblem} />
    </>
  );
}

function WithSession() {
  const { data: session } = useSession();
  return session ? <SettingsForm visitor={session.kind === "demo"} /> : null;
}

export default function SettingsPage() {
  useTitle("Settings");
  return (
    <Shell>
      <main className={css.page}>
        <WithSession />
      </main>
    </Shell>
  );
}
