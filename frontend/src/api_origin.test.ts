import { afterEach, describe, expect, it, vi } from "vitest";

/**
 * D194: the API origin is a build-time input, not a runtime guess.
 *
 * Pages serves static files, so a hosted build has no Vite proxy to lean on: the origin
 * has to be in the bundle, which is what `VITE_API_ORIGIN` is for. In dev the variable is
 * unset and the client must stay *same-origin* — the proxy in `vite.config.ts` forwards
 * every API path to the local uvicorn, and an absolute origin would break that (and drag
 * CORS in where none belongs).
 *
 * `baseUrl` is read once, when `api.ts` is first imported, so each case re-imports the
 * module after stubbing the env — that is the only way to observe an initializer.
 */

const ORIGIN = "https://api.example.test";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

describe("D194: apiUrl follows VITE_API_ORIGIN", () => {
  it("stays same-origin when the variable is not set", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_ORIGIN", "");
    const api = await import("./api");
    // a relative path, which is what the dev proxy needs
    expect(api.apiUrl("/library")).toBe("/library");
    expect(api.apiUrl("/characters/33044654")).toBe("/characters/33044654");
  });

  it("bakes in the origin when the variable is set", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_ORIGIN", ORIGIN);
    const api = await import("./api");
    expect(api.apiUrl("/library")).toBe(`${ORIGIN}/library`);
    expect(api.apiUrl("/history/months")).toBe(`${ORIGIN}/history/months`);
  });

  it("drops a trailing slash so a path never doubles one", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_ORIGIN", `${ORIGIN}/`);
    const api = await import("./api");
    expect(api.apiUrl("/library")).toBe(`${ORIGIN}/library`);
  });

  it("still lets setApiBaseUrl override the build's origin", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_API_ORIGIN", ORIGIN);
    const api = await import("./api");
    api.setApiBaseUrl("http://127.0.0.1:8000/");
    // the jsdom suites rely on this: point the client at a live server, trailing slash and all
    expect(api.apiUrl("/library")).toBe("http://127.0.0.1:8000/library");
  });
});
