import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { StatusPage } from "./StatusPage";
import { loadStatus, type Status } from "./status";

function App() {
  const [status, setStatus] = useState<Status | null>(null);
  useEffect(() => {
    void loadStatus((path) => fetch(path)).then(setStatus);
  }, []);
  return <StatusPage status={status} />;
}

const root = document.getElementById("root");
if (root === null) throw new Error("missing root element");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
