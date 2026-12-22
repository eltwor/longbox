import { useEffect, useRef, useState } from "react";

import { KIND_MAX_LENGTH, kindChoices } from "../../lib/editions";
import { buttonSecondary, input } from "./kit";

/**
 * D69: the edition kind is a `<select>`, not a text input with a datalist.
 *
 * A datalist only suggests while you type — it presents no list until a keystroke,
 * which is why the owner reported the control as "still a type only, not a select".
 * This draws the server's words as options (the eight in use first, then whatever
 * custom words the library holds; `kindChoices` keeps D38's order), and a final
 * `Custom…` that reveals the free-text field for a word nobody enumerated.
 *
 * The server contract is unchanged: any 1–40 lowercase word, `null` clears. The
 * component never validates — it stops the 41st keystroke (`maxLength`) and lets the
 * route be the authority.
 */

/** A value no kind word can be, so `Custom…` cannot collide with a real option. */
const CUSTOM = "\u0000custom";

export function EditionKindField({
  words,
  value,
  ariaLabel,
  placeholder = "Your own word",
  emptyLabel,
  disabled = false,
  withSubmit = false,
  submitLabel = "Set",
  onChange,
  onSubmit,
  id,
  dataAttr = "kind",
}: {
  /** The words `/editions/kinds` returned, in the order the server gave them. */
  words: string[];
  /** The current word. Empty means "no kind"; a word outside `words` means custom. */
  value: string;
  ariaLabel: string;
  placeholder?: string;
  /** When set, the select offers an empty option with this label (the create form). */
  emptyLabel?: string;
  disabled?: boolean;
  /** Draw a Set button beside the custom field (the picker writes on commit). */
  withSubmit?: boolean;
  submitLabel?: string;
  /** Fired whenever the word changes: a list pick, or each keystroke when custom. */
  onChange: (word: string) => void;
  /** Fired on Enter / Set with the custom text. Defaults to `onChange`. */
  onSubmit?: (word: string) => void;
  id?: string;
  /** `data-kind-*` attribute stem, so a caller can find its own controls. */
  dataAttr?: string;
}) {
  // A word the list does not hold is already a custom word: the field opens on it
  // rather than pretending the word is empty or inventing an option for it.
  const [custom, setCustom] = useState(() => value !== "" && !words.includes(value));
  // The custom field owns its text. The caller's `value` falls back to the word the
  // book already has, so it cannot say "Custom… was chosen and nothing is typed
  // yet" — taking it as the field's text would prepend the old word to the new one.
  const [draft, setDraft] = useState(() => (custom ? value : ""));
  const field = useRef<HTMLInputElement>(null);
  const submit = onSubmit ?? onChange;
  const options = kindChoices(words);

  // `Custom…` is a mode, and a mode that reveals a field has to move the caret into
  // it — otherwise the owner clicks a select and types into nothing.
  useEffect(() => {
    if (custom) field.current?.focus();
  }, [custom]);

  return (
    <span className="inline-flex items-center gap-1">
      <select
        id={id}
        aria-label={ariaLabel}
        data-kind-options="true"
        data-kind-select={dataAttr}
        value={custom ? CUSTOM : value}
        disabled={disabled}
        onChange={(event) => {
          const next = event.target.value;
          if (next === CUSTOM) {
            setCustom(true);
            // A word the list does not hold is the new field's starting text; a
            // listed one is not, so the field opens empty for a fresh word.
            setDraft(value !== "" && !words.includes(value) ? value : "");
            onChange("");
            return;
          }
          setCustom(false);
          setDraft("");
          onChange(next);
          // A list pick commits where a caller asked to commit: the picker writes a
          // word the moment it is picked (a chip click did), while a form only holds
          // it until its own submit button.
          if (onSubmit) onSubmit(next);
        }}
        className={`${input} w-40`}
      >
        {emptyLabel !== undefined ? <option value="">{emptyLabel}</option> : null}
        {options.map((choice) => (
          <option key={choice.word} value={choice.word} data-kind-choice={choice.word}>
            {choice.label}
          </option>
        ))}
        <option value={CUSTOM}>Custom…</option>
      </select>
      {custom ? (
        <>
          <input
            ref={field}
            aria-label={`${ariaLabel} (custom)`}
            data-kind-custom="true"
            value={draft}
            maxLength={KIND_MAX_LENGTH}
            onChange={(event) => {
              setDraft(event.target.value);
              onChange(event.target.value);
            }}
            onKeyDown={(event) => {
              if (event.key !== "Enter") return;
              event.preventDefault();
              submit(draft);
            }}
            placeholder={placeholder}
            className={`${input} w-40`}
          />
          {withSubmit ? (
            <button
              type="button"
              data-kind-set="true"
              disabled={disabled || draft.trim().length === 0}
              onClick={() => submit(draft)}
              className={buttonSecondary}
            >
              {submitLabel}
            </button>
          ) : null}
        </>
      ) : null}
    </span>
  );
}
