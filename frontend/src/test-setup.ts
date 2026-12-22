import { beforeEach } from "vitest";
import "@testing-library/jest-dom/vitest";

// Every test starts at the root URL, like a fresh browser tab. Since M26 the
// address bar decides which view renders, so a test that inherited the previous
// test's route would mount straight into a volume page.
beforeEach(() => {
  window.history.replaceState(null, "", "/");
  // R4: the header's wide nav starts at 68rem (1088px). jsdom's default 1024px
  // window would put every spec that does not mock a viewport in the mobile
  // header and hide the eight view links; start desktop-shaped like before and
  // let a spec that needs another width set it itself.
  Object.defineProperty(window, "innerWidth", {
    configurable: true,
    writable: true,
    value: 1440,
  });
  // D63: a route change starts at the top, which is a `window.scrollTo` jsdom does not
  // implement — it only reports one. A no-op keeps the output about the app; a suite
  // that cares about the reset stubs it itself.
  Object.defineProperty(window, "scrollTo", {
    configurable: true,
    writable: true,
    value: () => undefined,
  });
});
