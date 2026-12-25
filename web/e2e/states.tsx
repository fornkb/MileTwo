/* Every state of the bill on one page, for looking at it. Only the development server shows
   it. It is not part of the build. */

import "../src/shared/fonts.css";
import "../src/shared/base.css";

import { createRoot } from "react-dom/client";
import { Bill, InkFilter, Mini } from "../src/shared/bill/Bill";
import { verdict } from "../src/shared/bill/proof";
import { PROOFS } from "../src/test/fixtures";

const small = new URLSearchParams(location.search).get("size") === "s";
const root = document.getElementById("root");
if (root === null) throw new Error("missing root element");
createRoot(root).render(
  <main style={{ background: "var(--play)", padding: 24, display: "grid", gap: 28 }}>
    {Object.entries(PROOFS).map(([name, proof]) => (
      <section key={name} style={{ display: "grid", gap: 8, maxWidth: small ? 640 : 900 }}>
        <h2 style={{ fontSize: 15 }}>
          {name}: {verdict(proof)} <Mini proof={proof} />
        </h2>
        <Bill proof={proof} awb="AWB7788910462" size={small ? "s" : "l"} live={false} />
      </section>
    ))}
    <InkFilter />
  </main>,
);
