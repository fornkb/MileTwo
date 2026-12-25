/* The last stored test run: how often the rules, and the rules with AI, read a customer right. */

import { useTestReport } from "../api/desk";
import type { TestReport } from "../api/types";
import { Failed, Loading } from "../desk/Browse";
import { Shell } from "../desk/Shell";
import { Empty, useTitle } from "../shared/ui";
import { linesOf, reportText, type Line } from "./report";
import css from "./Tests.module.css";

const Scores = ({ title, first, lines }: { title: string; first: string; lines: Line[] }) => (
  <table>
    <caption>{title}</caption>
    <thead>
      <tr>
        <th scope="col">
          <span className="sr">{first}</span>
        </th>
        <th scope="col">Chats</th>
        <th scope="col">Rules only</th>
        <th scope="col">Rules and AI</th>
      </tr>
    </thead>
    <tbody>
      {lines.map((line) => (
        <tr key={line.name}>
          <th scope="row">{line.name}</th>
          <td>{line.chats}</td>
          <td>{line.rules}</td>
          <td>{line.ai}</td>
        </tr>
      ))}
    </tbody>
  </table>
);

export function Report({ answer }: { answer: TestReport }) {
  const report = answer.available ? answer.report : null;
  return (
    <>
      <div className={css.head}>
        <h1>How well it reads customers</h1>
        <p>{report === null ? "The last test run, with and without AI." : reportText(report)}</p>
      </div>
      {report === null ? (
        <Empty title={(answer.reason ?? "No test report yet.").replace(/\.$/, "")}>
          <p>The page stays empty until a real run is stored with the release.</p>
        </Empty>
      ) : (
        <div className={css.breaks}>
          <Scores title="By language" first="Language" lines={linesOf(report, "by_language")} />
          <Scores title="By outcome" first="Outcome" lines={linesOf(report, "by_outcome")} />
        </div>
      )}
    </>
  );
}

function Tests() {
  const { data, isError, error, failureCount, refetch } = useTestReport();
  if (data === undefined) {
    return isError ? <Failed title="The test report did not load" error={error} again={() => void refetch()} /> : <Loading what="the test report" />;
  }
  return (
    <>
      <Report answer={data} />
      <p role="status" className={css.state}>{failureCount > 0 && "The report could not be read again. This is the last one we got."}</p>
    </>
  );
}

export default function TestsPage() {
  useTitle("Tests");
  return (
    <Shell>
      <main className={css.page}>
        <Tests />
      </main>
    </Shell>
  );
}
