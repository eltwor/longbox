import { useState } from "react";

import {
  fetchReadViaOptions,
  setGroupReadVia,
  type ReadViaCandidate,
} from "../../api";
import { OverflowMenu } from "./OverflowMenu";
import { errorMessage } from "../../lib/errors";
import {
  buttonSecondary,
  input as inputClass,
  label as uppercaseLabel,
} from "./kit";
import { readViaMessage } from "../../lib/history";
import { pluralise } from "../../lib/text";

/**
 * D23: "which book did I read these in" — one menu per group row.
 *
 * The group is the unit, because that is what the reader is looking at: a month's
 * ten Green Lantern reads belong together, and crediting them one pill at a time
 * would be ten clicks for one fact. DESIGN.md's pattern 9 carries it, the picker
 * is the menu's footer (the shape D15 and D16 already use), and the candidates are
 * read on first open rather than with the page.
 *
 * The book may be one the owner does not own: an omnibus read from a library is
 * still the book the reads went through, and the row then says `Read via` instead
 * of `Owned`.
 */
export function ReadViaMenu({
  month,
  group,
  canClear,
  onChanged,
  show,
  portal = false,
}: {
  month: string;
  /** The group's own key: `volume-42`, `edition-7`, `custom-3`. */
  group: string;
  /** A book group may hand its reads back; a series group is already the fallback. */
  canClear: boolean;
  onChanged: () => Promise<void> | void;
  show: (kind: "success" | "error", message: string) => void;
  /**
   * D162: below md this menu is built inside the group's expanded body, and the
   * body is `overflow-hidden` — the picker under the item was cut off at the
   * group's box. The panel then lives in a body portal instead.
   */
  portal?: boolean;
}) {
  const [picking, setPicking] = useState(false);
  const [options, setOptions] = useState<ReadViaCandidate[] | null>(null);
  const [book, setBook] = useState("");
  const [busy, setBusy] = useState(false);

  async function reveal() {
    if (picking) {
      setPicking(false);
      return;
    }
    setPicking(true);
    if (options !== null) return;
    try {
      const payload = await fetchReadViaOptions(month, group);
      setOptions(payload.candidates);
      setBook(
        payload.candidates.length > 0
          ? `${payload.candidates[0]!.kind}:${payload.candidates[0]!.id}`
          : "",
      );
    } catch (reason) {
      setOptions([]);
      show("error", errorMessage(reason));
    }
  }

  async function apply(next: string | null) {
    setBusy(true);
    try {
      const result = await setGroupReadVia(month, group, next);
      const title = options?.find((c) => `${c.kind}:${c.id}` === next)?.title ?? null;
      show("success", readViaMessage(title, result.moved, result.kept));
      setPicking(false);
      await onChanged();
    } catch (reason) {
      show("error", errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <OverflowMenu
      label="Read via"
      portal={portal}
      items={[
        {
          label: picking ? "Choose a book" : "Read via…",
          keepOpen: true,
          expanded: picking,
          onSelect: () => void reveal(),
        },
      ]}
      footer={
        picking ? (
          <div data-read-via-picker={group} className="px-2 pb-1 pt-1">
            {options === null ? (
              <p className="text-xs text-muted">Looking for the books…</p>
            ) : options.length === 0 ? (
              <p className="text-xs text-muted">
                No book holds these reads, so there is nothing to say.
              </p>
            ) : (
              <>
                <label htmlFor={`read-via-${group}`} className={`${uppercaseLabel} block`}>
                  Read in
                </label>
                <select
                  id={`read-via-${group}`}
                  value={book}
                  onChange={(event) => setBook(event.target.value)}
                  className={`${inputClass} mt-1 w-full`}
                >
                  {options.map((candidate) => (
                    <option key={`${candidate.kind}:${candidate.id}`} value={`${candidate.kind}:${candidate.id}`}>
                      {`${candidate.title}${candidate.owned ? " · owned" : ""} — ${pluralise(candidate.issues, "read")}`}
                    </option>
                  ))}
                </select>
                <div className="mt-2 flex items-center justify-end gap-2">
                  {canClear ? (
                    <button
                      type="button"
                      data-read-via-clear="true"
                      disabled={busy}
                      onClick={() => void apply(null)}
                      className={buttonSecondary}
                    >
                      Clear
                    </button>
                  ) : null}
                  <button
                    type="button"
                    data-read-via-set="true"
                    disabled={busy || !book}
                    onClick={() => void apply(book)}
                    className={buttonSecondary}
                  >
                    Set
                  </button>
                </div>
              </>
            )}
          </div>
        ) : undefined
      }
    />
  );
}
