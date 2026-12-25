/* Draws the opening scene. React makes the paper once. After that every picture only moves it,
   because sixty renders in a second would be too many. */

import { useLayoutEffect, useRef, type ReactNode, type Ref } from "react";
import { Stamp } from "../shared/bill/Bill";
import paper from "../shared/bill/Bill.module.css";
import { printed } from "../shared/bill/proof";
import { calm, cx } from "../shared/ui";
import { choiceLines, clockText } from "../shared/words";
import { createPlayer, type Player } from "./player";
import { AWB, PROVEN } from "./samples";
import { mix, part, sceneAt, soft, type Look, type Place } from "./timing";
import css from "./Scene.module.css";

/* “haan”, written by hand: one stroke for each letter group. */
const HAAN =
  "M4 47C13 40 25 20 25 9C25 2 17 3 16 14C14 28 12 44 10 57C12 45 20 34 27 34C34 34 30 47 30 53C30 60 37 57 42 49C45 39 54 32 61 35C52 31 43 42 44 51C45 61 57 57 61 36C60 47 59 55 63 57C67 59 72 54 76 48C79 39 88 32 95 35C86 31 77 42 78 51C79 61 91 57 95 36C94 47 93 55 97 57C101 59 106 52 109 45C111 41 112 37 113 35C114 42 111 51 110 57C113 46 120 34 127 34C134 34 130 47 130 53C130 61 140 57 150 46";
const HAAN_WIDTH = 154;
const SIGN_WIDTH = 118;
const COPY_WIDTH = 372;

type Party = "c" | "u" | "t";

function Sheet(props: { party: Party; title: string; children: ReactNode; foot: ReactNode }) {
  const { party, title, children, foot } = props;
  return (
    <div className={cx(css.sheet, css[party])} data-part={party}>
      <i className={css.shade} data-part="shade" />
      <section className={cx(paper.copy, paper[party], css.copy)} data-part="copy" data-copy={party}>
        <header>
          <h3>{title}</h3>
          <span className={paper.no}>{AWB.slice(-4)}</span>
        </header>
        <div className={cx(paper.val, css.val)}>{children}</div>
        <footer>{foot}</footer>
      </section>
    </div>
  );
}

const Main = ({ lines: [day, slot] }: { lines: [string, string] }) => (
  <p className={cx(paper.main, css.main)}>
    <b data-part="date">{day}</b> <span data-part="slot">{slot}</span>
  </p>
);

function Pen() {
  return (
    <div className={css.penspot} data-part="penspot">
      <i className={css.penshade} />
      <div className={css.pen} data-part="pen">
        <svg viewBox="0 0 34 330" preserveAspectRatio="none">
          <defs>
            <linearGradient id="pen-barrel" x2="1">
              <stop stopColor="#c9cede" />
              <stop offset=".3" stopColor="#fff" />
              <stop offset=".72" stopColor="#eef0f8" />
              <stop offset="1" stopColor="#aab2cc" />
            </linearGradient>
            <linearGradient id="pen-grip" x2="1">
              <stop stopColor="#10207e" />
              <stop offset=".35" stopColor="#3a56ef" />
              <stop offset="1" stopColor="#0d1a66" />
            </linearGradient>
            <linearGradient id="pen-steel" x2="1">
              <stop stopColor="#7d86a4" />
              <stop offset=".4" stopColor="#f3f5fb" />
              <stop offset="1" stopColor="#6d7694" />
            </linearGradient>
          </defs>
          <path d="M7 4q0-4 4-4h12q4 0 4 4v216H7z" fill="url(#pen-barrel)" />
          <path d="M7 0h20v16H7z" fill="url(#pen-grip)" />
          <path d="M5 220h24l-1 26-6 40H12l-6-40z" fill="url(#pen-grip)" />
          <path d="M12 286h10l-4 42h-2z" fill="url(#pen-steel)" />
        </svg>
      </div>
    </div>
  );
}

/** The paper, as it lies there at the end. */
export function Paper({ ref }: { ref?: Ref<HTMLDivElement> }) {
  const { customer, booking, courier } = PROVEN;
  if (!customer.value || !customer.before || !booking.value || !courier.value) return null;
  return (
    <div className={css.scene} ref={ref} style={{ viewTransitionName: "bill" }} aria-hidden="true">
      <div className={css.table} data-part="table">
        <Sheet
          party="t"
          title="Courier’s record"
          foot={<Stamp word="CHECKED" small={clockText(courier.at)} />}
        >
          <p className={cx(paper.form, css.form)} data-part="form">
            <i />
            <i />
          </p>
          <Main lines={choiceLines(courier.value)} />
        </Sheet>
        <Sheet
          party="u"
          title="Our booking"
          foot={<small data-part="printed">{printed(PROVEN)}</small>}
        >
          <Main lines={choiceLines(booking.value)} />
        </Sheet>
        <Sheet
          party="c"
          title="Customer’s choice"
          foot={
            <>
              <span className={cx(paper.line, css.line)} data-part="line">
                <svg className={css.hand} viewBox={`0 0 ${HAAN_WIDTH} 64`}>
                  <path d={HAAN} pathLength="1" data-part="ink" />
                </svg>
              </span>
              <small data-part="words">Their words, {clockText(customer.at)}</small>
            </>
          }
        >
          <p className={cx(paper.was, css.was)}>
            <s data-part="old">{choiceLines(customer.before).join(", ")}</s>
          </p>
          <Main lines={choiceLines(customer.value)} />
        </Sheet>
        <Pen />
      </div>
      <div className={css.said} data-part="said">
        <p lang="hi-Latn">kal nahi, Monday subah</p>
        <small>Not tomorrow. Monday morning.</small>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- the moving part */

type Point = [number, number];
/** Shows the first part of a line, as if it were being written. */
const reveal = (node: HTMLElement, x: number): void => {
  node.style.clipPath = x >= 1 ? "none" : `inset(-10% ${100 - x * 100}% -10% 0)`;
};

/** Finds the parts once and returns what moves them. */
function stageOf(root: HTMLElement) {
  const find = <T extends Element = HTMLElement>(name: string, within: Element = root): T => {
    const node = within.querySelector<T>(name.startsWith("svg") ? name : `[data-part="${name}"]`);
    if (node === null) throw new Error(`missing part ${name}`);
    return node;
  };
  const sheet = (party: Party) => {
    const box = find(party);
    return {
      box,
      shade: find("shade", box),
      copy: find("copy", box),
      date: find("date", box),
      slot: find("slot", box),
    };
  };
  const white = sheet("c");
  const yellow = sheet("u");
  const pink = sheet("t");
  const table = find("table");
  const old = find("old");
  const line = find("line");
  const words = find("words");
  const sentOnce = find("printed");
  const form = find("form");
  const stamp = find<SVGElement>("svg", pink.box);
  const ink = find<SVGPathElement>("ink");
  const pen = find("pen");
  const penspot = find("penspot");
  const said = find("said");
  const inkLength = ink.getTotalLength();

  let tall = false;
  let height = 286;
  let size = 1;
  let spots: Record<"old0" | "old1" | "date0" | "date1" | "slot0" | "slot1" | "sign", Point>;
  measure();

  /** Where a point of the white copy lies on the table. The pen needs it. */
  function spot(node: HTMLElement, fromLeft: number, fromTop: number): Point {
    let x = node.offsetWidth * fromLeft;
    let y = node.offsetHeight * fromTop;
    for (let each: Element | null = node; each instanceof HTMLElement && each !== white.box; ) {
      x += each.offsetLeft;
      y += each.offsetTop;
      each = each.offsetParent;
    }
    return [x, y];
  }

  /** On a narrow page the bill is torn downwards, so it stays large enough to read. */
  function measure(): void {
    const { clientWidth, clientHeight } = root;
    tall = clientWidth < 700;
    root.classList.toggle(css.tall ?? "", tall);
    height = tall ? 178 : 286;
    table.style.height = `${height}px`;
    size = tall
      ? Math.min(0.86, clientWidth / 520)
      : Math.min(1.16, clientWidth / 1270, clientHeight / 380);
    const [x, y] = spot(line, 0, 0);
    spots = {
      old0: spot(old, 0, 0.55),
      old1: spot(old, 1, 0.45),
      date0: spot(white.date, 0, 0.8),
      date1: spot(white.date, 1, 0.8),
      slot0: spot(white.slot, 0, 0.8),
      slot1: spot(white.slot, 1, 0.8),
      sign: [x, y + line.offsetHeight + 14 - (SIGN_WIDTH * 64) / HAAN_WIDTH],
    };
  }

  /** The tip of the pen: strike out, write the day, write the time, sign. */
  function penAt(t: number): Point {
    const { old0, old1, date0, date1, slot0, slot1, sign } = spots;
    if (t < 1.6) {
      const x = soft(part(1.15, 1.6, t));
      return [mix(old0[0], old1[0], x), mix(old0[1], old1[1], x)];
    }
    if (t < 2.15) {
      const x = part(1.7, 2.15, t);
      return [mix(date0[0], date1[0], x), date0[1] - 14 - Math.sin(x * 34) * 11];
    }
    if (t < 2.5) {
      const x = part(2.2, 2.5, t);
      return [mix(slot0[0], slot1[0], x), slot0[1] - 10 - Math.sin(x * 26) * 8];
    }
    const point = ink.getPointAtLength(inkLength * soft(part(2.65, 3.45, t)));
    const scale = SIGN_WIDTH / HAAN_WIDTH;
    return [sign[0] + 4 + point.x * scale, sign[1] + point.y * scale];
  }

  function lay(copy: typeof white, place: Place, landed: number, push = 1): void {
    const away = place.aside * (tall ? height : COPY_WIDTH) + place.gap;
    const x = tall ? 0 : away;
    const y = tall ? away : 0;
    const drop = 1 - landed;
    const rise = Math.max(0, place.z - 9) + drop * 220;
    const { box, shade } = copy;
    box.style.transform = `translate3d(${x}px,${y - drop * 90}px,${place.z + drop * 220}px) rotateZ(${place.turn}deg)`;
    box.style.opacity = `${landed}`;
    copy.copy.style.transform = `rotateY(${place.bend}deg) scale(${push})`;
    shade.style.transform = `translate3d(${10 + rise * 0.35}px,${14 + rise * 0.5}px,${-Math.max(1, place.z - 1)}px)`;
    shade.style.opacity = `${0.42 - Math.min(0.2, rise / 700)}`;
    shade.style.filter = `blur(${9 + rise * 0.12}px)`;
  }

  function draw(t: number, tilt: { x: number; y: number }): void {
    const look: Look = sceneAt(t);
    const { camera, message } = look;
    table.style.transform = `translate(-50%,-50%) scale(${size * camera.scale}) translateY(${camera.y + look.shake}px) rotateX(${camera.pitch + tilt.y * 5}deg) rotateZ(${camera.roll + tilt.x * 1.4}deg) rotateY(${tilt.x * 5}deg)`;
    lay(white, look.white, look.landed);
    lay(yellow, look.yellow, look.landed);
    lay(pink, look.pink, look.landed, look.push);

    old.style.setProperty("--struck", `${look.struck}`);
    reveal(white.date, look.date);
    reveal(white.slot, look.slot);
    ink.style.strokeDashoffset = `${1 - look.signed}`;
    ink.style.opacity = look.signed > 0 ? "1" : "0";
    words.style.opacity = `${look.theirWords}`;
    sentOnce.style.opacity = `${look.sentOnce}`;
    form.style.opacity = `${look.emptyLines}`;
    reveal(pink.date, look.recordDate);
    reveal(pink.slot, look.recordSlot);
    stamp.style.opacity = `${look.stamp.ink}`;
    stamp.style.transform = `rotate(-7deg) scale(${look.stamp.scale})`;

    // The pen stands upright, so it undoes the tilt of the table.
    const [x, y] = penAt(t);
    penspot.style.opacity = `${look.pen.shown}`;
    penspot.style.visibility = look.pen.shown > 0 ? "visible" : "hidden";
    penspot.style.transform = `translate3d(${x}px,${y}px,12px)`;
    pen.style.transform = `rotateZ(13deg) rotateX(-48deg) translateY(${-look.pen.lift}px) rotateZ(${44 + look.pen.swing}deg)`;

    said.style.opacity = `${message.shown * (1 - message.gone)}`;
    said.style.transform = `translateY(${(1 - message.shown) * 26 - message.gone * 16}px) scale(${0.94 + message.shown * 0.06})`;
  }
  return { measure, draw };
}

/** Plays once, when it can be seen. `replay` gets the function that plays it again. */
export function Scene({ replay }: { replay: { current: (() => void) | null } }) {
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const node = root.current;
    if (node === null) return;
    const stage = stageOf(node);
    const tilt = { x: 0, y: 0 };
    const aim = { x: 0, y: 0 };
    const player: Player = createPlayer(
      (t) => {
        tilt.x += (aim.x - tilt.x) * 0.08;
        tilt.y += (aim.y - tilt.y) * 0.08;
        stage.draw(t, tilt);
        return Math.abs(aim.x - tilt.x) + Math.abs(aim.y - tilt.y) > 0.002;
      },
      { request: (draw) => requestAnimationFrame(draw), cancel: (id) => cancelAnimationFrame(id) },
    );
    const over = new AbortController();
    const { signal } = over;

    let inView = true;
    const look = (): void => player.seen(inView && !document.hidden);
    const watch = new IntersectionObserver(
      ([entry]) => {
        inView = entry?.isIntersecting ?? true;
        look();
      },
      { threshold: 0.2 },
    );
    watch.observe(node);
    document.addEventListener("visibilitychange", look, { signal });

    const measure = (): void => {
      stage.measure();
      player.redraw();
    };
    const sizes = new ResizeObserver(measure);
    sizes.observe(node);

    // The pen follows the letters, so the scene waits for them, but never for long.
    stage.draw(0, tilt);
    if (calm()) player.play(true);
    else {
      const late = new Promise((resolve) => setTimeout(resolve, 1_500));
      void Promise.race([document.fonts.ready, late]).then(() => {
        if (signal.aborted) return;
        stage.measure();
        player.play(false);
      });
    }
    document.fonts.addEventListener("loadingdone", measure, { signal });

    if (!calm() && matchMedia("(hover: hover)").matches) {
      node.parentElement?.addEventListener(
        "pointermove",
        (event) => {
          aim.x = event.clientX / innerWidth - 0.5;
          aim.y = event.clientY / innerHeight - 0.5;
          player.nudge();
        },
        { signal },
      );
    }
    replay.current = () => player.play(calm());
    return () => {
      over.abort();
      watch.disconnect();
      sizes.disconnect();
      player.end();
      replay.current = null;
    };
  }, [replay]);
  return <Paper ref={root} />;
}
