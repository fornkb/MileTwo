import type { Status } from "./status";

export function StatusPage({ status }: { status: Status | null }) {
  return (
    <main>
      <h1>{status?.name ?? "Service"} status</h1>
      {status === null ? (
        <p role="status">Checking…</p>
      ) : (
        <ul>
          <li>Process: {status.process}</li>
          <li>Database and worker: {status.service}</li>
        </ul>
      )}
    </main>
  );
}
