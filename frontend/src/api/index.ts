// The API client, by domain.
//
// One file per domain holds its types and the calls that answer with them; `client.ts`
// holds the transport they all share, and `types.ts` the shapes more than one domain
// answers with. This barrel re-exports every one of them, so `from "./api"` — the way
// every view, component and spec imports the client — keeps working unchanged.
//
// `client.ts` is listed by name rather than by `export *`: `request` and `send` are
// another module's business, not the public surface.

export {
  ApiError,
  apiUrl,
  clearSessionToken,
  onUnauthorized,
  setApiBaseUrl,
  setSessionToken,
} from "./client";
export * from "./types";
export * from "./session";
export * from "./library";
export * from "./pending";
export * from "./reads";
export * from "./series";
export * from "./covers";
export * from "./lists";
export * from "./editions";
export * from "./userEditions";
export * from "./history";
export * from "./volumes";
export * from "./fetchJobs";
export * from "./discovery";
export * from "./search";
export * from "./creators";
export * from "./characters";
export * from "./issues";
export * from "./notifications";
export * from "./push";
