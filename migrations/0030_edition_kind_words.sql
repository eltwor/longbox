-- D38: a book's kind is a word the owner writes, not one of eight buckets.
--
-- D12 derived the kind and D21 let the owner argue with it, but the pen was still a
-- list: migration 0024's CHECK admitted exactly omnibus / compendium / trade / single /
-- hardcover / paperback / squarebound / stapled, and the route answered 422 for
-- anything else. The owner then tried to write "Compact" for Batman: The Court of
-- Owls Saga: DC Compact Comics Edition, a word that names the format better than any
-- of the eight. A vocabulary nobody can extend is a wall, not a pen.
--
-- The column keeps what makes it usable — a word, not a sentence, and one spelling of
-- it — and drops only the closed list:
--
--   * trimmed and lowercased, so "Compact" and "compact" are one word on every row;
--   * 1 to 40 characters, which is the route's own 422 and the widest real label
--     ("squarebound" is 11; "DC Compact Comics edition" is 25).
--
-- The eight are not deleted, they move: KIND_WORDS in backend/longbox/api/editions.py
-- stays as the ordered suggestion base, and GET /editions/kinds now answers the eight
-- that are in use first, then every other word the library uses, alphabetically. So
-- once somebody writes "compact" it is offered everywhere, which is how a new word
-- enters the vocabulary without a migration.
--
-- The yaml writer (`python -m longbox.edition_kind`) still checks its entries against
-- the eight. That asymmetry is deliberate and its own milestone: the yaml reloads the
-- whole table, and widening what it accepts belongs with that file, not this one.
--
-- Revert:
--   alter table edition_kind_override
--       drop constraint edition_kind_override_kind_is_a_word;
--   alter table edition_kind_override add constraint edition_kind_override_kind_check
--       check (kind in ('omnibus', 'compendium', 'trade', 'single',
--                       'hardcover', 'paperback', 'squarebound', 'stapled'));
-- The revert fails if any row now holds a word outside the eight; that is the point
-- of the widening, and the rows would have to be cleared first.

alter table edition_kind_override
    drop constraint edition_kind_override_kind_check;

alter table edition_kind_override
    add constraint edition_kind_override_kind_is_a_word check (
        kind = btrim(kind)
        and kind = lower(kind)
        and char_length(kind) between 1 and 40
    );

comment on column edition_kind_override.kind is
    'D38: the book''s kind as the owner writes it — trimmed, lowercased, 1-40 '
    'characters. The eight derived words are the suggestion base, not the limit.';
