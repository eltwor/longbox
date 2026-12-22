/**
 * D18: the small affordance that puts a cover on a volume.
 *
 * A volume's picture comes from three places — what the owner pasted, the
 * catalogue's record, the first fetched issue's cover — and only the first is
 * theirs to set. This is the control for it: an icon-circle over the cover (the
 * allowance DESIGN.md gives a card's one button), opening the modal with a field
 * and Save/Clear. A volume with no cover is exactly the case it exists for, so it
 * is never hidden behind "there is nothing here yet".
 *
 * It is a **sibling** of the card's link, never inside it: a button inside an
 * anchor is invalid HTML and reads as one thing to a screen reader. The parent
 * decides which corner, so the star keeps the right and this takes the left.
 *
 * D47 adds the third subject: a person's portrait, which is the one an owner is
 * most likely to want a better picture for. Same control, same null-means-clear
 * write — only the noun in the modal and the endpoint change.
 */
import { useState } from "react";
import { IoImageOutline } from "react-icons/io5";

import {
  setCharacterCover,
  setEditionCover,
  setSeriesCover,
} from "../../api";
import { Modal } from "../../Modal";
import {
  buttonPrimary,
  buttonSecondary,
  coverTriggerButton,
  input as inputClass,
  label as labelClass,
} from "./kit";
import { errorMessage } from "../../lib/errors";

export function CoverEditor({
  target = "series",
  id,
  label,
  onSaved,
}: {
  /**
   * D37/D47: what the cover belongs to — a series (D18's volume), a book (an
   * edition) or a person (a portrait). One control, because the write is the same
   * write: a URL and a clear that deletes the row.
   */
  target?: "series" | "edition" | "character";
  /** The series, book or person the cover belongs to; `null` renders nothing. */
  id: number | null | undefined;
  /** The volume's, book's or person's name, for the label and the modal's title. */
  label: string;
  /** Called after a write, so the page refetches rather than patching a card. */
  onSaved?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (id === null || id === undefined) return null;

  /** D47: the modal says "book" or "volume" or "person", never "edition". */
  const noun = target === "edition" ? "book" : target === "character" ? "person" : "volume";
  /**
   * D51: a person's picture is a portrait, and the control says so. The button, its
   * tooltip, the modal's title and the sentence under it are the same sentence about
   * the same thing, so one word decides all four — "cover" everywhere else, because
   * that is what a volume and a book have.
   */
  const picture = target === "character" ? "portrait" : "cover";
  const heading = picture === "portrait" ? "Portrait" : "Cover";

  async function save(value: string | null) {
    setSaving(true);
    setError(null);
    try {
      await (target === "edition"
        ? setEditionCover(id as number, value)
        : target === "character"
          ? setCharacterCover(id as number, value)
          : setSeriesCover(id as number, value));
      setOpen(false);
      setUrl("");
      onSaved?.();
    } catch (reason: unknown) {
      setError(errorMessage(reason));
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      {/* D64: drawn while the cover is being looked at, and always below `48rem`,
          where there is no hover to reveal it. See `coverTrigger` for the rule. */}
      <button
        type="button"
        data-cover-edit={id}
        data-cover-target={target}
        aria-label={`Change the ${picture} for ${label}`}
        title={`Change the ${picture}`}
        onClick={() => {
          setError(null);
          setOpen(true);
        }}
        className={coverTriggerButton}
      >
        <IoImageOutline className="h-4 w-4" />
      </button>

      <Modal
        open={open}
        title={`${heading} for ${label}`}
        onCancel={() => setOpen(false)}
        footer={
          <>
            <button
              type="button"
              data-cover-clear="true"
              disabled={saving}
              onClick={() => void save(null)}
              className={buttonSecondary}
            >
              Clear
            </button>
            <button
              type="button"
              data-cover-save="true"
              disabled={saving || !url.trim()}
              onClick={() => void save(url)}
              className={buttonPrimary}
            >
              Save
            </button>
          </>
        }
      >
        <p className="mt-2 text-sm text-muted">
          Paste the address of an image. It replaces the {picture} the sources
          give this {noun}; Clear hands it back.
        </p>
        <label className={`${labelClass} mt-3 block`} htmlFor="cover-url">
          Image address
        </label>
        <input
          id="cover-url"
          type="url"
          value={url}
          autoFocus
          onChange={(event) => setUrl(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && url.trim() && !saving) void save(url);
          }}
          placeholder="https://…"
          className={`${inputClass} mt-1 w-full`}
        />
        {error ? (
          <p role="alert" data-cover-error className="mt-2 text-sm text-rose-400">
            {error}
          </p>
        ) : null}
      </Modal>
    </>
  );
}
