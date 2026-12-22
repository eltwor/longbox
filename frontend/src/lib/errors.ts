import { ApiError } from "../api";

/**
 * One way to write what a request failed with.
 *
 * Every page that can fail has a banner, a toast or an inline line to put the reason
 * in, and D8's rule is that the server's own words are the reason when there are any:
 * the API's 409 says which list name is taken, its 404 names the volume, and
 * "Request failed" is the sentence left for a network error that has no words at all.
 *
 * It was copied into every view that reads a payload; the copy is the thing that made
 * two pages able to say the same failure differently.
 */
export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : "Request failed";
}
