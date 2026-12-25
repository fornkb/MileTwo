/* The customer's phone. INTERFACE: other areas use exactly Phone and CustomerPhone. Both fill
   the height of their parent. */

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { isStop, type ChatHandle, type Outgoing } from "../api/chat";
import type { Chat, ChatMessage, Language, QuickReply } from "../api/types";
import { NOTHING } from "../shared/bill/proof";
import { cx, Empty, Icon } from "../shared/ui";
import { clockText } from "../shared/words";
import css from "./Phone.module.css";
import { langOf, PHONE } from "./phoneWords";
import { dayParts, places, split } from "./replies";
import { useOwnChat, type OwnChat } from "./useOwnChat";

type Tap = (reply: QuickReply) => void;
type Resend = (clientId: string) => void;

/** Draws one chat. With `still` it is only a picture: no buttons, no box to write in. With
    `alone` it is the whole page, so the brand is the page's headline. */
type PhoneProps = { handle: ChatHandle; still?: boolean; alone?: boolean };
export function Phone({ handle, still = false, alone = false }: PhoneProps) {
  if (handle.state === "gone") {
    return (
      <Empty title="This link no longer works">
        {handle.outgoing.some((each) => isStop(each.body)) && (
          <p className="alert" role="alert">
            <b>Your STOP did not get through.</b> Please send it again in your newest chat.
          </p>
        )}
        <p>A newer link replaced it, or this session has ended.</p>
      </Empty>
    );
  }
  // Nothing has loaded and the connection is bad. A STOP must be possible even then.
  const chat = handle.chat ?? (handle.stale ? unread() : undefined);
  return chat === undefined ? <Loading /> : <Talk {...{ handle, chat, still, alone }} />;
}

const unread = (): Chat => ({
  brand: "Connecting",
  language: (["hi", "ta"] as const).find((each) => navigator.language.startsWith(each)) ?? "en",
  messages: [],
  last_seq: 0,
  status: "open",
  closed: false,
  opted_out: false,
  answered_by: "assistant",
  handed_over: false,
  offer_id: null,
  offer: null,
  proof: NOTHING,
  quick_replies: [],
  more_label: "",
});

/** The phone of one of the visitor's own parcels. It gets the link by itself. */
export function CustomerPhone({ conversationId }: { conversationId: string }) {
  return <OwnTalk key={conversationId} id={conversationId} />;
}
const OwnTalk = ({ id }: { id: string }) => <OwnPhone own={useOwnChat(id)} />;

export function OwnPhone({ own }: { own: OwnChat }) {
  if (own.problem === null) return <Phone handle={own.handle} />;
  if (own.problem === "recipient_changed") {
    return (
      <PhoneNote title="This parcel has another recipient">
        <p>A person at the desk has to confirm them first.</p>
        <button onClick={own.renew}>Try again</button>
      </PhoneNote>
    );
  }
  const lost = own.problem === "failed";
  return (
    <PhoneNote title={lost ? "The chat did not open" : "This link no longer works"}>
      <p>
        {lost
          ? "We could not reach it. Nothing is lost."
          : "A newer link replaced it, or this session has ended."}
      </p>
      <button onClick={own.renew}>{lost ? "Try again" : "Get a new link"}</button>
    </PhoneNote>
  );
}

const PhoneNote = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className={css.phone} aria-label="The customer’s phone">
    <div className={cx("empty", css.note)} role="status">
      <h2>{title}</h2>
      {children}
    </div>
  </section>
);

export const Loading = ({ brand }: { brand?: string }) => (
  <section className={css.phone} aria-label="The customer’s phone" aria-busy="true">
    {brand !== undefined && (
      <header className={css.head}>
        <span className={css.face} />
        <div>
          <h2>{brand}</h2>
          <p>Connecting</p>
        </div>
      </header>
    )}
    <div className={css.chat}>
      <ol className={css.ghost} aria-label="Loading the chat">
        <li className={css.them}>
          <div className={css.msg} />
        </li>
      </ol>
    </div>
  </section>
);

type TalkProps = { handle: ChatHandle; chat: Chat; still: boolean; alone: boolean };
function Talk({ handle, chat, still, alone }: TalkProps) {
  const { outgoing, repeated } = handle;
  const lang = chat.language;
  const said = chat.messages.filter((each) => each.sender === "customer").length + outgoing.length;
  const { box, list } = useFollow(outgoing.at(-1)?.body.client_id);
  const confirming = chat.status === "confirming" && !chat.opted_out;
  const writes = handle.waiting && chat.answered_by === "assistant" && !chat.handed_over && !confirming && !chat.opted_out;
  const open = !still && !handle.waiting && handle.state === "open";
  const { answers, lead, rest } = places(chat);
  const live = chat.offer !== null && chat.messages.some((each) => each.seq === chat.offer?.seq);
  const tap: Tap = (reply) => {
    box.current?.focus({ preventScroll: true }); // the button goes away, the keyboard's place stays
    handle.tap(reply);
  };
  const yesNo = (still || open) && answers.length > 0 && <YesNo {...{ answers, lang, still, tap }} />;
  return (
    <section className={css.phone} aria-label="The customer’s phone" data-keep="[role=log]">
      <Head {...{ handle, chat, still, alone }} />
      {handle.stale && !still && (
        <p className={css.stale} role="status" lang={lang}>
          {PHONE.offline[lang]}
        </p>
      )}
      <div
        className={css.chat}
        ref={box}
        {...(still ? {} : { role: "log", tabIndex: 0, "aria-label": chat.brand })}
      >
        <ol ref={list}>
          {chat.messages.concat(outgoing.map(asMessage)).map((message) => (
            <Message
              key={message.client_id ?? message.seq} // the same line before and after it arrived
              message={message}
              chat={chat}
              below={message.seq === chat.offer?.seq && yesNo}
              trouble={outgoing.find((each) => each.body.client_id === message.client_id)}
              resend={handle.resend}
            />
          ))}
          {repeated.map((text, n) => (
            <li className={css.them} key={`again-${n}`}>
              <div className={css.msg}>
                <p lang={langOf(text, lang)}>{text}</p>
              </div>
            </li>
          ))}
          {writes && (
            <li className={css.them} key="writes">
              <div className={cx(css.msg, css.dots)} role="img" aria-label={PHONE.writing[lang]}>
                <i />
                <i />
                <i />
              </div>
            </li>
          )}
          {confirming && (
            <li className={css.state} key="check" lang={lang}>
              {PHONE.check[lang]}
            </li>
          )}
        </ol>
      </div>
      {chat.opted_out ? (
        <p className={css.ended} lang={lang}>
          {PHONE.over[lang]}
        </p>
      ) : (
        <>
          {!live && yesNo && <div className={css.quick}>{yesNo}</div>}
          {open && lead.length + rest.length > 0 && (
            <Quick
              key={said} // closed again after each message of the customer
              {...{ lead, rest, lang, tap }}
              offered={answers.length > 0}
              more={chat.more_label}
            />
          )}
          <Composer lang={lang} still={still} handle={handle} />
        </>
      )}
    </section>
  );
}

/** Follows new messages while the reader is at the end, and leaves them alone when they read above. */
function useFollow(written: string | undefined) {
  const box = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLOListElement>(null);
  const atEnd = useRef(true);
  useEffect(() => {
    const [outer, inner] = [box.current, list.current];
    if (outer === null || inner === null) return;
    let top = outer.scrollTop;
    const look = () => {
      if (outer.scrollHeight - outer.scrollTop - outer.clientHeight < 60) atEnd.current = true;
      else if (outer.scrollTop < top) atEnd.current = false; // only the reader scrolls up
      top = outer.scrollTop;
    };
    const follow = () => {
      if (atEnd.current) outer.scrollTop = outer.scrollHeight;
    };
    const sizes = new ResizeObserver(follow); // new messages, and the keyboard of a real phone
    sizes.observe(outer);
    sizes.observe(inner);
    outer.addEventListener("scroll", look, { passive: true });
    return () => {
      sizes.disconnect();
      outer.removeEventListener("scroll", look);
    };
  }, []);
  useEffect(() => {
    if (written === undefined) return; // it arrived, or it was written on another device
    atEnd.current = true; // whoever writes here wants to see the answer
    if (box.current !== null) box.current.scrollTop = box.current.scrollHeight;
  }, [written]);
  return { box, list };
}

function Head({ handle, chat, still, alone }: TalkProps) {
  const [sure, setSure] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const lang = chat.language;
  const who = PHONE[chat.answered_by === "person" && !chat.opted_out ? "person" : "auto"][lang];
  const Brand = alone ? "h1" : "h2";
  const close = () => {
    setSure(false);
    opener.current?.focus();
  };
  useEffect(() => {
    if (!sure) return;
    const escape = ({ key }: KeyboardEvent) => key === "Escape" && close();
    document.addEventListener("keydown", escape); // also when the focus is back in the chat
    return () => document.removeEventListener("keydown", escape);
  }, [sure]);
  const stop = () => {
    if (!handle.linked) return; // a new link is being made, the question stays open
    const running = handle.outgoing.some((each) => isStop(each.body) && each.state === "sending");
    if (!running) handle.stop();
    close();
  };
  return (
    <>
      <header className={css.head}>
        <span className={css.face} aria-hidden="true">
          {[...chat.brand][0]}
        </span>
        <div>
          <Brand>{chat.brand}</Brand>
          <p lang={lang}>{who}</p>
        </div>
        {!chat.opted_out &&
          (still ? (
            <span className={cx("btn", css.stop)} lang={lang}>
              {PHONE.stop[lang]}
            </span>
          ) : (
            <button
              className={css.stop}
              lang={lang}
              ref={opener}
              aria-expanded={sure}
              onClick={() => setSure(!sure)}
            >
              {PHONE.stop[lang]}
            </button>
          ))}
      </header>
      {sure && !chat.opted_out && (
        <div className={css.sure} role="group" aria-label={PHONE.sure[lang]}>
          <p lang={lang}>{PHONE.sure[lang]}</p>
          <div>
            <button className="danger" lang={lang} onClick={stop}>
              {PHONE.stop[lang]}
            </button>
            <button lang={lang} onClick={close} autoFocus>
              {PHONE.keep[lang]}
            </button>
          </div>
        </div>
      )}
    </>
  );
}

/** A message on its way looks like all others. */
const asMessage = ({ body, text, at }: Outgoing): ChatMessage => ({
  seq: -1,
  sender: "customer",
  text,
  at: new Date(at).toISOString(),
  client_id: body.client_id,
  proven: null,
  shown: [],
});

type MessageProps = {
  message: ChatMessage;
  chat: Chat;
  below: ReactNode;
  trouble: Outgoing | undefined; // set while it is not stored yet
  resend: Resend;
};
function Message({ message, chat, below, trouble, resend }: MessageProps) {
  const { text, sender, proven } = message;
  const offered = message.seq === chat.offer?.seq ? chat.offer?.shown : undefined;
  const shown = offered ?? (proven === null ? [] : message.shown);
  // An answered offer keeps its parts and only loses their weight. New text would be read again.
  const parts = useRef(shown);
  if (shown.length > 0) parts.current = shown;
  return (
    <li className={cx(sender === "customer" ? css.me : css.them, sender === "person" && css.person)}>
      <div className={css.msg}>
        <p lang={langOf(text, chat.language)}>
          <Exact text={text} shown={parts.current} over={shown.length === 0} />
        </p>
        {proven !== null && (
          <p className={css.has} lang={chat.language}>
            <Icon name="tick" />
            {PHONE.has[chat.language]}
          </p>
        )}
        <time dateTime={message.at}>{clockText(message.at)}</time>
      </div>
      {below}
      {trouble !== undefined && <Trouble each={trouble} lang={chat.language} resend={resend} />}
    </li>
  );
}

/** The exact day and time stand out inside the sentence, so they are not said twice. */
type ExactProps = { text: string; shown: readonly string[]; over?: boolean };
export const Exact = ({ text, shown, over = false }: ExactProps) => (
  <>
    {split(text, shown).map((part, n) =>
      n % 2 === 1 ? (
        <b key={n} className={over ? css.over : undefined}>
          {part}
        </b>
      ) : (
        part
      ),
    )}
  </>
);

function Trouble({ each, lang, resend }: { each: Outgoing; lang: Language; resend: Resend }) {
  if (each.state === "sending" && each.why === null) return null;
  const used = each.why?.code === "demo_limit"; // sending it again would change nothing
  return (
    <p className={cx("alert", css.failed)} role="alert" lang={lang}>
      <b>{PHONE.unsent[lang]}</b> {each.why?.offline && PHONE.offline[lang]}{" "}
      {used ? (
        PHONE.used[lang]
      ) : each.state === "failed" ? (
        <button className="quiet" onClick={() => resend(each.body.client_id)}>
          {PHONE.again[lang]}
        </button>
      ) : (
        PHONE.trying[lang]
      )}
    </p>
  );
}

function YesNo(props: { answers: QuickReply[]; lang: Language; still: boolean; tap: Tap }) {
  const { answers, lang, still, tap } = props;
  return (
    <div className={css.yesno}>
      {answers.map((reply) =>
        still ? (
          <span key={reply.button} lang={lang} className={cx("btn", reply.button === "yes" && css.yes)}>
            {reply.label}
          </span>
        ) : (
          <button
            key={reply.button}
            lang={lang}
            className={cx(reply.button === "yes" && "primary")}
            onClick={() => tap(reply)}
          >
            {reply.label}
          </button>
        ),
      )}
    </div>
  );
}

type QuickProps = {
  lead: QuickReply[];
  rest: QuickReply[];
  offered: boolean; // there is a yes and a no to press first
  more: string;
  lang: Language;
  tap: Tap;
};
function Quick({ lead, rest, offered, more, lang, tap }: QuickProps) {
  const [open, setOpen] = useState(false);
  const days = lead[0]?.kind === "day";
  return (
    <div className={css.quick}>
      {lead.length > 0 && (
        <div className={days ? css.days : css.times} role="group" aria-label={PHONE[days ? "day" : "time"][lang]}>
          {lead.map((reply) => (
            <button key={reply.button} lang={lang} onClick={() => tap(reply)}>
              {days ? <Day label={reply.label} /> : reply.label}
            </button>
          ))}
        </div>
      )}
      {rest.length === 0 ? null : open || !(offered || lead.length > 0) ? (
        <div className={css.extra}>
          {rest.map((reply, n) => (
            <button key={reply.button} lang={lang} autoFocus={open && n === 0} onClick={() => tap(reply)}>
              {reply.label}
            </button>
          ))}
        </div>
      ) : (
        <button className={css.else} lang={lang} onClick={() => setOpen(true)}>
          {more}
        </button>
      )}
    </div>
  );
}

function Day({ label }: { label: string }) {
  const [weekday, number, month] = dayParts(label);
  return (
    <>
      <small>{weekday}</small> <b>{number}</b> <span className="sr">{month}</span>
    </>
  );
}

type ComposerProps = { lang: Language; still: boolean; handle: ChatHandle };
function Composer({ lang, still, handle }: ComposerProps) {
  const [text, setText] = useState("");
  if (still) {
    return (
      <div className={css.say}>
        <span className={css.box} lang={lang}>
          {PHONE.write[lang]}
        </span>
        <span className={cx("btn", css.send)}>
          <Icon name="next" />
        </span>
      </div>
    );
  }
  const send = (event: FormEvent) => {
    event.preventDefault();
    const ready = handle.state === "open" || (handle.linked && isStop({ client_id: "", text }));
    if (!ready || text.trim() === "") return; // it stays in the box
    handle.say(text);
    setText("");
  };
  return (
    <form className={css.say} onSubmit={send}>
      <input
        name="text"
        autoComplete="off"
        enterKeyHint="send"
        maxLength={1000}
        lang={lang}
        aria-label={PHONE.write[lang]}
        placeholder={PHONE.write[lang]}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          // Enter that only finishes a word in Hindi or Tamil must not send it.
          if (event.key === "Enter" && event.nativeEvent.isComposing) event.preventDefault();
        }}
      />
      <button
        className={css.send}
        aria-label={PHONE.send[lang]}
        onMouseDown={(event) => event.preventDefault()} // the box keeps the focus, and a phone its keyboard
      >
        <Icon name="next" />
      </button>
    </form>
  );
}
