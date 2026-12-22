import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import "./index.css";
import { registerPushServiceWorker } from "./lib/push";

// D57: the motion recorder, dev only, and a dynamic import so a production bundle
// never carries the module or its listeners. The kitchen shows what it hears.
if (import.meta.env.DEV) {
  void import("./dev/motionLog").then((module) => module.installMotionLog());
}

// R8: the push service worker, at root scope so it sees the whole app. Run
// always (not only in production): sw.js has no fetch handler, so it cannot
// cache a stale asset in dev, and one code path means dev, preview and the
// phone all exercise the registration the notification claim depends on.
registerPushServiceWorker();

const root = document.getElementById("root");
if (!root) {
  throw new Error("root element missing");
}

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
