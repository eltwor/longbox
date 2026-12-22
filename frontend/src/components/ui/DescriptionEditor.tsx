/**
 * D44: the pencil that lets the owner write a volume's description line.
 *
 * The volume page prints the catalogue's first paragraph, or the deck when there is
 * none. Both are facts about a source that is sometimes wrong, empty, or describing a
 * different run than the one on the shelf — so the line carries one control, in the
 * same icon-circle form the cover's editor uses (DESIGN.md's allowance for the one
 * button on a thing), opening the same modal-with-Save-and-Clear shape.
 *
 * It is a **sibling** of the line, never inside it, and it is never hidden: a volume
 * with no copy at all is exactly the case it exists for.
 *
 * D50: the pencil is `IoPencilOutline`, from the Ionic set the rest of the app uses.
 * D44 reached for Font Awesome's `FaRegEdit` and that made this the second family in
 * the codebase; DESIGN.md's Source paragraph allows exactly one, with no exceptions.
 */
import { useState } from "react";
import { IoPencilOutline } from "react-icons/io5";

import { fetchSeriesDescription, setSeriesDescription } from "../../api";
import { Modal } from "../../Modal";
import { buttonIconRound, buttonPrimary, buttonSecondary, label as labelClass } from "./kit";
import { errorMessage } from "../../lib/errors";

export function DescriptionEditor({
  id,
  label,
  onSaved,
}: {
  /** The series the line belongs to; `null` renders nothing. */
  id: number | null | undefined;
  /** The volume's name, for the modal's title. */
  label: string;
  /** Called after a write, so the page refetches rather than patching the line. */
  onSaved?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [opening, setOpening] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (id === null || id === undefined) return null;

  /**
   * Open on the owner's own words, not on the line the page is printing: the field
   * prefilled with the catalogue's paragraph would turn "edit" into "copy the source
   * into an override". One GET, which spends no ComicVine call.
   *
   * D56: the read lands **before** the field exists, not after. Seeding a controlled
   * field from a promise that resolves while the reader is typing lets the seed
   * overwrite the first keystrokes — which is exactly what it did once D52's cache made
   * reads and writes race inside one turn. Nothing can arrive late if the field is not
   * on screen until the seed is in hand.
   */
  async function openEditor() {
    setError(null);
    setOpening(true);
    try {
      const state = await fetchSeriesDescription(id as number);
      setDraft(state.text ?? "");
      setOpen(true);
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setOpening(false);
    }
  }

  async function save(value: string | null) {
    setSaving(true);
    setError(null);
    try {
      await setSeriesDescription(id as number, value);
      setOpen(false);
      setDraft("");
      onSaved?.();
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <button
        type="button"
        data-description-edit={id}
        aria-label={`Change the description for ${label}`}
        title="Change the description"
        onClick={() => void openEditor()}
        disabled={opening}
        aria-busy={opening || undefined}
        className={buttonIconRound}
      >
        <IoPencilOutline aria-hidden="true" className="h-4 w-4" />
      </button>

      <Modal
        open={open}
        title={`Description for ${label}`}
        onCancel={() => setOpen(false)}
        footer={
          <>
            <button
              type="button"
              data-description-clear="true"
              disabled={saving}
              onClick={() => void save(null)}
              className={buttonSecondary}
            >
              Clear
            </button>
            <button
              type="button"
              data-description-save="true"
              disabled={saving || !draft.trim()}
              onClick={() => void save(draft)}
              className={buttonPrimary}
            >
              Save
            </button>
          </>
        }
      >
        <p className="mt-2 text-sm text-muted">
          One or two sentences about this run. They replace the description the
          catalogue gives the volume; Clear hands it back.
        </p>
        <label className={`${labelClass} mt-3 block`} htmlFor="description-text">
          Description
        </label>
        <textarea
          id="description-text"
          data-description-field="true"
          value={draft}
          autoFocus
          rows={4}
          onChange={(event) => setDraft(event.target.value)}
          className="mt-1 w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-body outline-none focus:border-muted"
        />
        {error ? (
          <p role="alert" data-description-error className="mt-2 text-sm text-rose-400">
            {error}
          </p>
        ) : null}
      </Modal>
    </>
  );
}
