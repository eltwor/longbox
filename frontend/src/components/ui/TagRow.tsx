import { useState } from "react";

import { IoPricetagOutline } from "react-icons/io5";
import { Chip } from "./Chip";
import { buttonSecondary, input as inputClass } from "./kit";

/** The tag row: chips with a × on each, and one Add input fed by existing tags. */
export function TagRow({
  tags,
  suggestions,
  busy,
  onChange,
}: {
  tags: string[];
  suggestions: string[];
  busy: boolean;
  onChange: (tags: string[]) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  function add() {
    const tag = draft.trim();
    if (!tag) return;
    setDraft("");
    if (tags.includes(tag)) return;
    onChange([...tags, tag]);
  }

  return (
    <div data-tag-row className="mb-6 flex flex-wrap items-center gap-1.5 md:mb-8">
      {tags.map((tag) => (
        <span key={tag} data-tag={tag} className="max-w-full [overflow-wrap:anywhere]">
          <Chip
            onRemove={!editing || busy ? undefined : () => onChange(tags.filter((item) => item !== tag))}
            removeLabel={`Remove ${tag}`}
          >
            {tag}
          </Chip>
        </span>
      ))}
      <button
        type="button"
        aria-expanded={editing}
        onClick={() => setEditing((current) => !current)}
        className="inline-flex min-h-10 items-center gap-1.5 rounded px-2 text-sm text-muted hover:text-body"
      >
        <IoPricetagOutline aria-hidden="true" />
        {editing ? "Done" : tags.length ? "Edit tags" : "Add tags"}
      </button>
      {editing && (
        <>
          <input
            type="text"
            value={draft}
            list="volume-tag-suggestions"
            aria-label="Add tag"
            placeholder="Add tag…"
            disabled={busy}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                add();
              }
            }}
            className={`${inputClass} w-36`}
          />
          <datalist id="volume-tag-suggestions">
            {suggestions.slice(0, 8).map((tag) => (
              <option key={tag} value={tag} />
            ))}
          </datalist>
          <button
            type="button"
            data-add-tag
            disabled={busy || !draft.trim()}
            onClick={add}
            className={buttonSecondary}
          >
            Add
          </button>
        </>
      )}
    </div>
  );
}
