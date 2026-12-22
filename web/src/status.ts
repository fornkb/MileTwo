export type Status = {
  name: string;
  process: "responding" | "not responding";
  service: "ready" | "not ready";
};

type Fetch = (path: string) => Promise<Response>;

async function succeeds(request: Fetch, path: string): Promise<boolean> {
  try {
    return (await request(path)).ok;
  } catch {
    return false;
  }
}

async function readName(request: Fetch): Promise<string> {
  try {
    const body: unknown = await (await request("/api/meta")).json();
    if (typeof body === "object" && body !== null && "display_name" in body) {
      return String(body.display_name);
    }
  } catch {
    // The page still reports health when the name is unavailable.
  }
  return "Service";
}

/** Reads each endpoint once. Live updates are decided with the approved design. */
export async function loadStatus(request: Fetch): Promise<Status> {
  const [name, alive, ready] = await Promise.all([
    readName(request),
    succeeds(request, "/healthz"),
    succeeds(request, "/readyz"),
  ]);
  return {
    name,
    process: alive ? "responding" : "not responding",
    service: ready ? "ready" : "not ready",
  };
}
