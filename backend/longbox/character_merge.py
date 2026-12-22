"""Merge GCD character rows into one entry per person (C1b).

Writes `character_member` and `character_person` only, and is dry-run by default."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV = ROOT / "reports" / "C1-candidates.csv"
DEFAULT_OVERRIDES = ROOT / "db" / "character_overrides.yaml"
#: D67: where `--review` writes. The owner reads it and answers in the overrides file.
DEFAULT_REVIEW = ROOT / "reports" / "character-review.csv"
#: How many persons `--review` covers unless told otherwise.
DEFAULT_REVIEW_LIMIT = 200

#: What a disambiguation token means when it names nobody. GCD uses English,
#: French and Portuguese spellings, and leaves the column empty more often than it
#: fills it.
UNSPECIFIED = {
    "",
    "unspecified",
    "unknown",
    "unidentified",
    "unnamed",
    "none",
    "n/a",
    "não especificado",
    "non spécifié",
    "non identifié",
    "non specifie",
    "non identifie",
}

#: Words that make a string a description rather than a person's name. An article
#: in front ("the simpsons"), a provenance ("from batman"), a qualifier ("clone",
#: "alternate", "earth 2") — none of these is somebody's name.
NOT_A_PERSON = {
    "a",
    "an",
    "and",
    "the",
    "of",
    "from",
    "by",
    "de",
    "du",
    "la",
    "le",
    "les",
    "el",
    "il",
    "von",
    "der",
    "di",
    "da",
    "dos",
    "das",
    "van",
    "den",
    "und",
    "et",
    "alternate",
    "alternative",
    "clone",
    "clones",
    "duplicate",
    "earth",
    "earths",
    "future",
    "generic",
    "none",
    "past",
    "second",
    "third",
    "unknown",
    "unnamed",
    "unspecified",
    "various",
}

#: A word inside a person's name: letters, optionally joined by a hyphen or a full
#: stop (no apostrophes — "dr. strange's ally" is a description).
PERSON_WORD = re.compile(r"^[a-z][a-z.\-]*[a-z.]$")

#: How many rows may be *named* a token before it stops being one person's name.
#: Ten Robins are ten people; seventeen "Wonder Woman" rows are a persona.
MAX_ROWS_NAMED = 12

#: A token that is also a GCD series name is a cast rather than a person unless its
#: rows repeat names: one name per member reads as a cast, repeated names read as
#: one person filed several times. Measured — see person_keys().
SERIES_REPEAT = 0.6

#: A name is only inherited by an unnamed row when at least this many keyed rows
#: answer to it. One mate is a coincidence, not a majority.
MIN_FOLD_MATES = 2

#: The person's own row. Nothing is more certain than the person's name.
CONFIDENCE_PERSON = 1.000
#: Exact identity match, the same number the M14b crosswalk uses for an exact name.
CONFIDENCE_EXACT = 0.950
#: The candidate names only identities the survivor also names ("Robin, Nightwing"
#: inside "Robin, Nightwing, Batman"), a set inclusion rather than an equality.
CONFIDENCE_SUBSET = 0.900
CONFIDENCE_FUZZY = 0.850
CONFIDENCE_MANUAL = 1.000
#: D75: GCD's own relation between two rows says they are one person. Below `exact`
#: and `person` because the relation is a judgement about a character, not about a
#: name, and it is sometimes wrong (6557 "republished as" 44072 points at a Jon Kent
#: row). It proposes; `db/character_overrides.yaml` still disposes.
CONFIDENCE_RELATION = 0.880

#: D75: the relation types that say two rows are one person — `alias of` (whose
#: reverse label is `secret identity of`, the same rows read the other way) and
#: `republished as`, the same character published in another language. The second is
#: read as a chain: a row that no longer exists in the dump resolves to the live row
#: its chain ends at.
RELATION_SAME_PERSON = frozenset({1, 2})
#: ... and these say they are not: another universe, another version, a younger or
#: older self, and `identity also held by` — the *mantle*, not the man. Iron Man
#: (Tony Stark) "identity also held by" Iron Man (Jim Rhodes) is the same armour worn
#: by two people, and Robin (Dick Grayson) by five, so folding on it merges strangers.
RELATION_DIFFERENT_PERSON = frozenset({3, 4, 5, 6})
#: What a proposing relation is called in a proposal's reason.
RELATION_LABELS = {1: "republished as", 2: "alias of"}

# One row per canonical character, with the counts **of that row alone**: this is
# the "before" in the report, so it must not already be merged.
CHARACTERS_SQL = """
with catalog as (
    select ci.canonical_character_id as cid, count(distinct ci.gcd_issue_id) as n
    from character_issue ci
    group by 1
), shelf as (
    select ci.canonical_character_id as cid, count(distinct ci.gcd_issue_id) as n
    from character_issue ci
    join (select distinct gcd_issue_id from issue_crosswalk where orphaned_at is null) live
      on live.gcd_issue_id = ci.gcd_issue_id
    group by 1
), reads as (
    select ci.canonical_character_id as cid, count(distinct ci.gcd_issue_id) as n
    from character_issue ci
    join (select distinct gcd_issue_id from issue_crosswalk where orphaned_at is null) live
      on live.gcd_issue_id = ci.gcd_issue_id
    join canonical_issue can on can.gcd_issue_id = ci.gcd_issue_id
    join user_issue_read r on r.canonical_issue_id = can.id
    group by 1
)
select cc.id,
       cc.gcd_character_id,
       cc.cv_character_id,
       cc.name,
       cc.disambiguation,
       coalesce(catalog.n, 0) as catalog_issues,
       coalesce(shelf.n, 0) as shelf_issues,
       coalesce(reads.n, 0) as read_issues
from canonical_character cc
left join catalog on catalog.cid = cc.id
left join shelf on shelf.cid = cc.id
left join reads on reads.cid = cc.id
"""

#: Series names are what a cast is filed under. A token that is also a series is
#: not a person ("G.I. Joe", "Astro City", "Usagi Yojimbo").
SERIES_SQL = """
select distinct lower(btrim(name)) from gcd.gcd_series where name is not null
"""

#: D75: GCD's own links between two character rows. Read as evidence, never as a
#: verdict — see `RELATION_SAME_PERSON`.
RELATIONS_SQL = """
select r.relation_type_id, r.from_character_id, r.to_character_id
from gcd.gcd_character_relation r
where r.relation_type_id = any(%s)
order by r.relation_type_id, r.from_character_id, r.to_character_id
"""

# The merged view of one character, after membership: the "after" in the report.
MERGED_SQL = """
select canonical_id,
       count(*) as catalog_issues,
       count(*) filter (where on_shelf) as shelf_issues,
       count(*) filter (where read) as read_issues
from v_character_issue
group by 1
"""


@dataclass(frozen=True)
class Character:
    """One canonical character with the counts of its own row."""

    id: int
    gcd_id: int | None
    cv_id: int | None
    name: str
    disambiguation: str | None
    catalog: int
    shelf: int
    read: int

    @property
    def identity(self) -> frozenset[str]:
        return identity_of(self.disambiguation)

    @property
    def identity_label(self) -> str:
        return identity_label(self.identity)


@dataclass(frozen=True)
class Person:
    """One person's entry: what it is called and which row holds it."""

    person_key: str
    display_name: str
    canonical_id: int


@dataclass(frozen=True)
class Link:
    """One row of `gcd.gcd_character_relation`, as the merge reads it.

    `relation_type` is GCD's own id (1 republished as, 2 alias of, 3 alternate
    universe, 4 identity also held by, 5 younger version, 6 generalization), and the
    two ids are GCD character ids: `source` is the row the relation starts from.
    """

    relation_type: int
    source: int
    target: int


@dataclass(frozen=True)
class RelationFold:
    """A fold the relations propose: this entry joins that one."""

    member: int
    keep: int
    person: str
    reason: str


@dataclass(frozen=True)
class Proposal:
    """One row's verdict: fold `member` into `keep`, keep it, or send it to review."""

    member: Character
    keep: Character
    decision: str
    method: str | None
    confidence: float | None
    reason: str
    override: str = ""
    person: str = ""

    @property
    def person_name(self) -> str:
        return display_name(self.person) if self.person else ""


@dataclass(frozen=True)
class Removal:
    """A verdict that a membership row must go (D100).

    The writer used to treat "this character got no proposal this run" as "delete its
    row". That is not a verdict — it is the plan saying nothing — and on 2026-11-27 it
    cost Marc Slayton (GCD 61437) his row, and with it his 48 catalog appearances in
    `v_character_issue`, because he is in no family and no proposal named him. So a
    removal is now something a plan has to *state*, once, per row, with a reason. An
    absence removes nothing.
    """

    gcd_id: int | None
    reason: str


@dataclass(frozen=True)
class Plan:
    """Everything one run decides: the verdicts and the persons behind them."""

    proposals: list[Proposal]
    persons: list[Person]
    #: D100: the only thing that may delete a `character_member` row.
    removals: list[Removal] = field(default_factory=list)

    def survivor_of(self, person_key: str) -> int | None:
        for person in self.persons:
            if person.person_key == person_key:
                return person.canonical_id
        return None


@dataclass(frozen=True)
class OverrideFile:
    """What db/character_overrides.yaml says, before ids are resolved."""

    merge: list[tuple[tuple[str, int], int, str]] = field(default_factory=list)
    never: list[tuple[tuple[str, int], int, str]] = field(default_factory=list)
    #: D119: the GCD rows that are their own persona, and the owner's note for each.
    stand_alone: list[tuple[tuple[str, int], str]] = field(default_factory=list)
    #: D122: `(gcd id, cv id, note)` — the ComicVine row a GCD row opens, pinned.
    cv_link: list[tuple[int, int, str]] = field(default_factory=list)
    #: D138: `(gcd id, name, disambiguation or None, note)` — what a row is *called*.
    #: The other sections say who a row is; this one is the printed name the rebuild
    #: would otherwise take from the dump again.
    rename: list[tuple[int, str, str | None, str]] = field(default_factory=list)
    #: D173: `(gcd id, name, note)` — a name the dump files under that row and the
    #: owner says is somebody else's. `rename` can give a row the right name; this is
    #: the other half, and the only way to take one away, because
    #: `canonical_character_name` is derived from `gcd_character_name_detail` and the
    #: next rebuild would print the name again.
    drop_name: list[tuple[int, str, str]] = field(default_factory=list)
    #: D143: `(normalised story-text name, gcd id, note)` — which row a *name* in a
    #: story's `characters` field means. Every other section decides who a row is;
    #: this one decides who a spelling is, and it is the only place the resolver's
    #: lowest-id tie-break can be overruled.
    text: list[tuple[str, int, str]] = field(default_factory=list)
    #: D177: `(gcd ref, note)` — a row the dump's credits use as a bucket, not a person.
    #: Its membership row goes, so `v_character_issue` carries none of its appearances.
    never_index: list[tuple[tuple[str, int], str]] = field(default_factory=list)
    #: D184: `(gcd ref, note)` — a row that *is* a real character but whose structured
    #: credits the dump has over-tagged into a bucket. Its page stays, its ComicVine id
    #: stays, its membership rows stay; a structured credit of it counts only where the
    #: story's own text names the row or the series it sits in carries the row's name.
    #: `never_index` is the stronger verdict: that row is not a character at all.
    text_only_credits: list[tuple[tuple[str, int], str]] = field(default_factory=list)
    #: D226e: `(normalised story-text name, note)` — a word in a story's `characters`
    #: field the owner rules is not a character. `text` says which row a spelling
    #: means; this says the spelling means nobody, so no cast row is written for it.
    suppress_text: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Overrides:
    """Resolved: member GCD id -> (canonical id to keep, why)."""

    merge: dict[int, tuple[int, str]] = field(default_factory=dict)
    never: dict[int, tuple[int, str]] = field(default_factory=dict)
    #: D119: GCD id -> the owner's note. An entry here means "this row is a persona".
    stand_alone: dict[int, str] = field(default_factory=dict)
    #: D177: GCD ids the index must not carry at all. See `OverrideFile.never_index`.
    never_index: frozenset[int] = frozenset()
    #: D184: GCD ids whose structured credits only count where the story text or the
    #: series names them. See `OverrideFile.text_only_credits`.
    text_only_credits: frozenset[int] = frozenset()


def normalise_name(value: str | None) -> str:
    """Case and whitespace are noise; punctuation between words is not."""
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def identity_of(disambiguation: str | None) -> frozenset[str]:
    """The identities a disambiguation names, as a set of tokens.

    GCD writes several identities into one string — "DC, Robin, Nightwing" is
    "this is Robin, and Nightwing" — so the disambiguation is split on commas,
    semicolons and slashes and a bare "DC" is dropped, because a publisher label
    is not a person. "unspecified" and its translations name nobody and become the
    empty set.
    """
    text = (disambiguation or "").strip().lower()
    if not text:
        return frozenset()
    tokens = {
        re.sub(r"\s+", " ", part.strip())
        for part in re.split(r"[,;/]", text)
        if part.strip()
    }
    tokens.discard("dc")
    return frozenset(token for token in tokens if token not in UNSPECIFIED)


def identity_label(tokens: frozenset[str]) -> str:
    """What to print for a set of identities, stable across runs."""
    return " / ".join(sorted(tokens)) if tokens else "unspecified"


def looks_like_person_name(token: str) -> bool:
    """Whether a string could be somebody's name rather than a description.

    Two or three words, each a plain lowercased word, no digits, no apostrophes,
    and no article or qualifier anywhere in it. This is deliberately narrow: a
    false negative costs a merge nobody needed (the rows stay as they are), while a
    false positive relabels somebody's whole family.
    """
    if not token or any(character.isdigit() for character in token):
        return False
    words = token.split()
    if not 2 <= len(words) <= 3:
        return False
    if any(word in NOT_A_PERSON for word in words):
        return False
    if any("'" in word or "’" in word or word.endswith(".") or len(word) < 2 for word in words):
        return False
    return all(PERSON_WORD.match(word) for word in words)


def display_name(person_key: str) -> str:
    """The person's name as the app prints it: "dick grayson" -> "Dick Grayson"."""
    return re.sub(
        r"(^|[\s\-])([a-z])",
        lambda match: match.group(1) + match.group(2).upper(),
        person_key.strip(),
    )


def load_characters(conn: psycopg.Connection) -> list[Character]:
    with conn.cursor() as cur:
        cur.execute(CHARACTERS_SQL)
        return [
            Character(
                id=row[0],
                gcd_id=row[1],
                cv_id=row[2],
                name=row[3] or "",
                disambiguation=row[4],
                catalog=row[5],
                shelf=row[6],
                read=row[7],
            )
            for row in cur.fetchall()
        ]


def load_series_names(conn: psycopg.Connection) -> frozenset[str]:
    """Every GCD series name, lowercased: the tokens that name a cast, not a man."""
    with conn.cursor() as cur:
        cur.execute(SERIES_SQL)
        return frozenset(row[0] for row in cur.fetchall() if row[0])


def load_relations(conn: psycopg.Connection) -> list[Link]:
    """Every relation GCD files between two characters, both kinds.

    The refusing types are loaded as well as the proposing ones because the answer to
    "are these one person?" is only as good as both halves: `RELATION_DIFFERENT_PERSON`
    is what tells a mantle from a man, and `relation_folds` drops those links rather
    than reading silence into them.
    """
    with conn.cursor() as cur:
        cur.execute(
            RELATIONS_SQL,
            (sorted(RELATION_SAME_PERSON | RELATION_DIFFERENT_PERSON),),
        )
        return [
            Link(relation_type=row[0], source=row[1], target=row[2])
            for row in cur.fetchall()
        ]


def load_manual(conn: psycopg.Connection) -> dict[int, tuple[int, str]]:
    """The decisions a human made: GCD row -> (the entry it belongs to, why).

    A `manual` row is not this module's opinion, it is somebody's verdict — C1d's
    reviewed folds, and the owner's corrections since (D107: GCD 531 is the 1941
    Diana, GCD 6004 is Artemis). `propose` reads them so it cannot quietly re-decide
    one, and `apply_members` refuses to overwrite one with anything but a fresh
    `manual` proposal (which is what the override file produces).
    """
    with conn.cursor() as cur:
        cur.execute(
            "select gcd_character_id, canonical_id, coalesce(notes, '') from character_member "
            "where method = 'manual' and gcd_character_id is not null"
        )
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def person_keys(rows: list[Character], series: frozenset[str]) -> frozenset[str]:
    """The identity tokens that are a person's name, by the four rules in the module.

    The series test is the one that needs a measurement rather than a rule of thumb.
    "G.I. Joe" and "Astro City" disambiguate a whole cast, one name per member, so
    the rows filed under them almost never repeat a name. A person's rows repeat
    constantly — "Robin", "Nightwing", "Batman" come back in English, French and
    Portuguese — while a series that happens to be named after its hero ("Peter
    Parker", "Tex Willer") sits in between. So a series name is still treated as a
    person when its rows repeat enough names to look like one: distinct names must
    not exceed `SERIES_REPEAT` of the group.
    """
    named = Counter(normalise_name(row.name) for row in rows if normalise_name(row.name))
    by_name: dict[str, list[Character]] = defaultdict(list)
    for row in rows:
        name = normalise_name(row.name)
        if name:
            by_name[name].append(row)

    attested: dict[str, list[Character]] = defaultdict(list)
    for row in rows:
        if len(row.identity) == 1:
            attested[next(iter(row.identity))].append(row)

    candidates: set[str] = set()
    for token, group in attested.items():
        if not looks_like_person_name(token):
            continue
        if not 1 <= named.get(token, 0) <= MAX_ROWS_NAMED:
            continue
        if token in series:
            seen = {row.id for row in group}
            members = group + [row for row in by_name.get(token, []) if row.id not in seen]
            distinct = len({normalise_name(row.name) for row in members})
            if distinct > SERIES_REPEAT * len(members):
                continue
        candidates.add(token)

    # A persona is a name its own rows are filed under somebody else's name: the six
    # rows called "Red Hood" are disambiguated "Jason Todd", while the two rows called
    # "Jason Todd" merely mention Red Hood among their personas. When one direction of
    # that count beats the other, the weaker token is a persona and the stronger one
    # is the person.
    filed_under: Counter[tuple[str, str]] = Counter()
    for row in rows:
        name = normalise_name(row.name)
        if name not in candidates:
            continue
        for token in row.identity:
            if token in candidates and token != name:
                filed_under[(name, token)] += 1
    personas = {
        (name, token)[0]
        for (name, token), count in filed_under.items()
        if count > filed_under.get((token, name), 0)
    }
    return frozenset(candidates - personas)


def person_of(
    row: Character, keys: frozenset[str]
) -> tuple[str | None, str]:
    """The person a row belongs to, and how it was read.

    A row named after a person is that person, whatever personas it also lists:
    "Jason Todd" disambiguated "Robin, Red Hood" is Jason Todd, not Red Hood. Only
    when the row's own name is nobody's does the disambiguation decide, which is
    the usual case — "Robin", "Nightwing" and "Batman" are one word and never a
    key, so the disambiguation is the only thing that says who they are.
    """
    name = normalise_name(row.name)
    if name in keys:
        return name, "name"
    valid = sorted(token for token in row.identity if token in keys)
    if len(valid) == 1:
        return valid[0], "identity"
    if len(valid) > 1:
        return None, "ambiguous"
    return None, "none"


def demoted_personas(
    rows: list[Character], keys: frozenset[str]
) -> dict[str, str]:
    """persona names that are an alias of somebody's entry, not an entry.

    GCD files a masked hero twice: five rows are named "Red Hood" and some of them
    say "Jason Todd" in the disambiguation, while the rows named "Jason Todd" list
    their personas instead. When most of the rows *named* a token are disambiguated
    as one other person, the token is a persona — and it is demoted to an alias of
    that person rather than keeping a small entry of its own.

    Two people who name each other ("Harley Quinn" / "Harleen Quinzel") are left
    exactly as they are: nothing says which of them is the man, and the milestone
    that found them said so. The tie-break that makes the rule antisymmetric is the
    number of rows filed *with* the token as a disambiguation, so a pair can never
    demote in both directions and no chain can form. `resolve_person` follows a
    chain anyway, in case a future rule change makes one.
    """
    attested: Counter[str] = Counter()
    by_name: dict[str, list[Character]] = defaultdict(list)
    for row in rows:
        name = normalise_name(row.name)
        if name:
            by_name[name].append(row)
        if len(row.identity) == 1:
            attested[next(iter(row.identity))] += 1

    demoted: dict[str, str] = {}
    for token in keys:
        named = by_name.get(token, [])
        if not named:
            continue
        targets: Counter[str] = Counter()
        for row in named:
            others = [other for other in row.identity if other in keys and other != token]
            if len(others) == 1:
                targets[others[0]] += 1
        if not targets:
            continue
        top, count = targets.most_common(1)[0]
        if count * 2 <= len(named):
            continue
        if attested.get(top, 0) > attested.get(token, 0):
            demoted[token] = top
    return demoted


def resolve_person(token: str, demoted: dict[str, str]) -> str:
    """Follow demotions to the entry a token belongs to."""
    seen: set[str] = set()
    while token in demoted and token not in seen:
        seen.add(token)
        token = demoted[token]
    return token


def families(
    rows: list[Character],
    keys: frozenset[str],
    demoted: dict[str, str] | None = None,
) -> dict[str, list[Character]]:
    """entry key -> the rows that are that person, in name order."""
    demoted = demoted if demoted is not None else demoted_personas(rows, keys)
    grouped: dict[str, list[Character]] = defaultdict(list)
    for row in rows:
        key, _ = person_of(row, keys)
        if key:
            grouped[resolve_person(key, demoted)].append(row)
    for group in grouped.values():
        group.sort(key=lambda row: (normalise_name(row.name), row.id))
    return dict(grouped)


def choose_survivor(group: list[Character], person_key: str) -> Character:
    """The row that carries the person's name and id.

    The row named after the person wins, so `/characters/{id}` points at something
    that is called what the entry is called, and then the ComicVine-linked row,
    which is the one with the crosswalk. Appearances come last: the view derives
    the person's counts from every member row, so the survivor's own counts do not
    decide anything.
    """
    return max(
        group,
        key=lambda row: (
            normalise_name(row.name) == person_key,
            row.cv_id is not None,
            row.catalog,
            row.shelf,
            row.read,
            -row.id,
        ),
    )


def relation_folds(
    rows: list[Character],
    links: Sequence[Link],
    entry_of: dict[int, int],
    people: dict[int, str],
) -> list[RelationFold]:
    """The folds GCD's own relations propose, and nothing more.

    The links are evidence, and they chain: "Green Lantern | Hal Jordan" is an alias
    of "Hal Jordan", "Green Lantern | John Stewart" of "John Stewart", and the French
    and Portuguese rows of the mantle point at both — so a plain union over the links
    puts seven Green Lanterns in one entry, and Doctor Doom next to Kang, Immortus and
    Boris. Two rules stop that, and both read the *rows* rather than the links:

    - the two entries' identities must be **nested**: `{clark kent, kal-el}` inside
      `{clark kent, kal-el, kal-l}` is one man filed twice, while `{hal jordan}` and
      `{john stewart of earth, sector 2814}` are two men wearing one ring;
    - an entry with **no identity at all** is a member, never a bridge: it joins a
      component only when every relation it has points into that single component. A
      row filed as "Green Lantern" with nothing else says nothing about who it is, and
      letting it hold the door open is how the blob forms.

    `RELATION_DIFFERENT_PERSON` is never read as evidence *for* a fold — `identity
    also held by` is the mantle (Iron Man held by Tony Stark and by Jim Rhodes, Robin
    by five people), so it is the one relation that means "not the same person" and is
    left to the crosswalk, which uses it to demote a candidate.
    """
    by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
    entry_rows: dict[int, list[Character]] = defaultdict(list)
    for row in rows:
        entry_rows[entry_of.get(row.id, row.id)].append(row)

    identities: dict[int, frozenset[str]] = {}
    for entry, members in entry_rows.items():
        merged: set[str] = set()
        for row in members:
            merged |= row.identity
        identities[entry] = frozenset(merged)

    edges: list[tuple[int, int, str]] = []
    attach: list[tuple[int, int, str]] = []
    for link in links:
        if link.relation_type not in RELATION_SAME_PERSON:
            continue
        source = by_gcd.get(link.source)
        target = by_gcd.get(link.target)
        if source is None or target is None:
            continue
        left, right = entry_of.get(source.id, source.id), entry_of.get(target.id, target.id)
        if left == right:
            continue
        label = RELATION_LABELS[link.relation_type]
        # The test is on the two *rows* the relation names, not on everything their
        # entries have collected: a family that happens to hold a row filed "ma hunkel"
        # would otherwise swallow every other Ma Hunkel row in the dump.
        one, other = source.identity, target.identity
        if one and other:
            if one <= other or other <= one:
                edges.append((left, right, label))
            continue
        # One side says nothing about who it is: it may follow the other, but it never
        # carries a fold across to a third entry.
        attach.append((left, right, label) if not one else (right, left, label))

    parent: dict[int, int] = {}

    def find(entry: int) -> int:
        parent.setdefault(entry, entry)
        while parent[entry] != entry:
            parent[entry] = parent[parent[entry]]
            entry = parent[entry]
        return entry

    def union(left: int, right: int) -> None:
        a, b = find(left), find(right)
        if a != b:
            parent[a] = b

    first_edge: dict[int, tuple[int, str]] = {}
    for left, right, label in edges:
        first_edge.setdefault(left, (right, label))
        first_edge.setdefault(right, (left, label))
        union(left, right)

    open_here: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for blank, named, label in attach:
        open_here[blank].append((named, label))
    for entry, named in open_here.items():
        roots = {find(other) for other, _ in named}
        if len(roots) != 1:
            # The row is filed under a name that sits in two families: it says who it
            # is not, not who it is.
            continue
        first_edge.setdefault(entry, named[0])
        union(entry, next(iter(roots)))

    components: dict[int, list[int]] = defaultdict(list)
    for entry in parent:
        components[find(entry)].append(entry)

    def weight(entry: int) -> tuple[bool, int, int, int, int]:
        members = entry_rows.get(entry, [])
        return (
            entry in people,
            sum(row.shelf for row in members),
            sum(row.catalog for row in members),
            sum(row.read for row in members),
            -entry,
        )

    def name_of(entry: int) -> str:
        person = people.get(entry)
        if person:
            return display_name(person)
        members = entry_rows.get(entry, [])
        return members[0].name if members else str(entry)

    folds: list[RelationFold] = []
    for members in components.values():
        if len(members) < 2:
            continue
        keep = max(members, key=weight)
        for entry in sorted(members):
            if entry == keep:
                continue
            _, label = first_edge.get(entry, (keep, "republished as"))
            folds.append(
                RelationFold(
                    member=entry,
                    keep=keep,
                    person=people.get(keep, ""),
                    reason=(
                        f"relation: {label} of {name_of(entry)!r} "
                        f"with {name_of(keep)!r}"
                    ),
                )
            )
    return sorted(folds, key=lambda fold: fold.member)


def _parse_ref(value: object) -> tuple[str, int]:
    """`cv:1699` or `gcd:7414`, or a bare integer read as a GCD character id."""
    text = str(value).strip()
    if ":" in text:
        kind, _, number = text.partition(":")
        kind = kind.strip().lower()
        if kind not in {"cv", "gcd"}:
            raise ValueError(f"{value!r} is not a cv: or gcd: reference")
        return kind, int(number)
    return "gcd", int(text)


def load_overrides(path: Path) -> OverrideFile:
    """Read db/character_overrides.yaml.

    A missing file is not an error: the heuristics stand on their own, and the
    file is the owner's pen, not a dependency. A malformed file is an error, and
    names the entry it cannot read.
    """
    if not path.exists():
        return OverrideFile(merge=[], never=[])

    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unknown = set(raw) - {
        "merge",
        "never_merge",
        "stand_alone",
        "cv_link",
        "rename",
        "drop_name",
        "text",
        "never_index",
        "text_only_credits",
        "suppress_text",
    }
    if unknown:
        raise ValueError(f"{path.name}: unknown sections {sorted(unknown)}")

    def collect(section: str) -> list[tuple[tuple[str, int], int, str]]:
        entries: list[tuple[tuple[str, int], int, str]] = []
        for entry in raw.get(section) or []:
            if not isinstance(entry, dict) or "keep" not in entry or "member" not in entry:
                raise ValueError(f"{path.name}: every {section} entry needs keep and member")
            kind, member_gcd = _parse_ref(entry["member"])
            if kind != "gcd":
                raise ValueError(f"{path.name}: member must be gcd:<id>, got {entry['member']!r}")
            entries.append((_parse_ref(entry["keep"]), member_gcd, str(entry.get("note", ""))))
        return entries

    def collect_stand_alone() -> list[tuple[tuple[str, int], str]]:
        """D119: `- id: gcd:<id>` and a note, or a bare `gcd:<id>` string."""
        entries: list[tuple[tuple[str, int], str]] = []
        for entry in raw.get("stand_alone") or []:
            if isinstance(entry, str):
                ref, note = _parse_ref(entry), ""
            elif isinstance(entry, dict) and "id" in entry:
                ref, note = _parse_ref(entry["id"]), str(entry.get("note", ""))
            else:
                raise ValueError(
                    f"{path.name}: every stand_alone entry needs an id, got {entry!r}"
                )
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: stand_alone must name a gcd:<id>, got {entry!r}"
                )
            entries.append((ref, note))
        return entries

    def collect_never_index() -> list[tuple[tuple[str, int], str]]:
        """D177: `- id: gcd:<id>` and a note, or a bare `gcd:<id>` string.

        `stand_alone`'s discipline: a `cv:` ref is an error, because the verdict is
        about a GCD row in the dump's credits, and a ComicVine-only canonical has no
        membership row to take away in the first place.
        """
        entries: list[tuple[tuple[str, int], str]] = []
        for entry in raw.get("never_index") or []:
            if isinstance(entry, str):
                ref, note = _parse_ref(entry), ""
            elif isinstance(entry, dict) and "id" in entry:
                ref, note = _parse_ref(entry["id"]), str(entry.get("note", ""))
            else:
                raise ValueError(
                    f"{path.name}: every never_index entry needs an id, got {entry!r}"
                )
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: never_index must name a gcd:<id>, got {entry!r}"
                )
            entries.append((ref, note))
        return entries

    def collect_text_only_credits() -> list[tuple[tuple[str, int], str]]:
        """D184: `- id: gcd:<id>` and a note, or a bare `gcd:<id>` string.

        `never_index`'s shape and its discipline — a `cv:` ref is an error, because the
        verdict is about a row in the dump's structured credits — but a weaker verdict:
        the row stays a character, and only its over-tagged credits are held to the text.
        """
        entries: list[tuple[tuple[str, int], str]] = []
        for entry in raw.get("text_only_credits") or []:
            if isinstance(entry, str):
                ref, note = _parse_ref(entry), ""
            elif isinstance(entry, dict) and "id" in entry:
                ref, note = _parse_ref(entry["id"]), str(entry.get("note", ""))
            else:
                raise ValueError(
                    f"{path.name}: every text_only_credits entry needs an id, got {entry!r}"
                )
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: text_only_credits must name a gcd:<id>, got {entry!r}"
                )
            entries.append((ref, note))
        return entries

    def collect_rename() -> list[tuple[int, str, str | None, str]]:
        """D138: `- id: gcd:<id>` with `name:`, an optional `disambiguation:`, a note.

        The same discipline as `stand_alone`: a `cv:` ref is an error, because the
        printed name belongs to a `canonical_character` row and only a GCD key finds
        that row before the merge has run.
        """
        entries: list[tuple[int, str, str | None, str]] = []
        for entry in raw.get("rename") or []:
            if not isinstance(entry, dict) or "id" not in entry or "name" not in entry:
                raise ValueError(
                    f"{path.name}: every rename entry needs an id and a name, got {entry!r}"
                )
            ref = _parse_ref(entry["id"])
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: rename must name a gcd:<id>, got {entry['id']!r}"
                )
            name = str(entry["name"]).strip()
            if not name:
                raise ValueError(f"{path.name}: rename {entry['id']!r} has an empty name")
            disambiguation = entry.get("disambiguation")
            entries.append(
                (
                    int(ref[1]),
                    name,
                    None if disambiguation is None else str(disambiguation),
                    str(entry.get("note", "")),
                )
            )
        return entries

    def collect_drop_name() -> list[tuple[int, str, str]]:
        """D173: `- id: gcd:<id>` / `name: <as the dump spells it>`, plus a note.

        `rename`'s other half, and read the same way: a `cv:` ref is an error, because
        the printed name belongs to a `canonical_character` row and only a GCD key
        finds that row. The name is compared to `canonical_character_name.name` as the
        dump writes it, so it is trimmed and otherwise kept verbatim.
        """
        entries: list[tuple[int, str, str]] = []
        for entry in raw.get("drop_name") or []:
            if not isinstance(entry, dict) or "id" not in entry or "name" not in entry:
                raise ValueError(
                    f"{path.name}: every drop_name entry needs an id and a name, got {entry!r}"
                )
            ref = _parse_ref(entry["id"])
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: drop_name must name a gcd:<id>, got {entry['id']!r}"
                )
            name = str(entry["name"]).strip()
            if not name:
                raise ValueError(f"{path.name}: drop_name {entry['id']!r} has an empty name")
            entries.append((int(ref[1]), name, str(entry.get("note", ""))))
        return entries

    def collect_cv_link() -> list[tuple[int, int, str]]:
        """D122: `- gcd: <id>` / `cv: <id>`, and the owner's note for each."""
        entries: list[tuple[int, int, str]] = []
        for entry in raw.get("cv_link") or []:
            if not isinstance(entry, dict) or "gcd" not in entry or "cv" not in entry:
                raise ValueError(f"{path.name}: every cv_link entry needs gcd and cv")
            entries.append(
                (
                    int(_parse_ref(entry["gcd"])[1]),
                    int(_parse_ref(entry["cv"])[1]),
                    str(entry.get("note", "")),
                )
            )
        return entries

    def collect_text() -> list[tuple[str, int, str]]:
        """D143: `- name: artemis` / `id: gcd:6004`, plus a note.

        The name is normalised here, through `story_characters.normalise`, so the file
        can be written the way a reader would write it ("Artemis", "artemis.") and the
        resolver compares one form only. A `cv:` ref is an error for `stand_alone`'s
        reason: the resolver keys on a GCD row, and a canonical id would move on the
        next rebuild.
        """
        from longbox.story_characters import normalise

        entries: list[tuple[str, int, str]] = []
        for entry in raw.get("text") or []:
            if not isinstance(entry, dict) or "name" not in entry or "id" not in entry:
                raise ValueError(
                    f"{path.name}: every text entry needs a name and an id, got {entry!r}"
                )
            name = normalise(str(entry["name"]))
            if not name:
                raise ValueError(
                    f"{path.name}: text entry {entry['name']!r} normalises to nothing"
                )
            ref = _parse_ref(entry["id"])
            if ref[0] != "gcd":
                raise ValueError(
                    f"{path.name}: text must name a gcd:<id>, got {entry['id']!r}"
                )
            entries.append((name, int(ref[1]), str(entry.get("note", ""))))
        return entries

    def collect_suppress_text() -> list[tuple[str, str]]:
        """D226e: `- name: Captain John Smith` and a note.

        `collect_text`'s shape without its id: the name is normalised through
        `story_characters.normalise`, so the file can be written the way a reader would
        write it, and the sync compares one form only. There is no id to parse and none
        to validate — the entry says the word is nobody, which is the one verdict this
        file has that names no row. An entry that normalises to nothing is an error,
        because it would match nothing and quietly do nothing.
        """
        from longbox.story_characters import normalise

        entries: list[tuple[str, str]] = []
        for entry in raw.get("suppress_text") or []:
            if not isinstance(entry, dict) or "name" not in entry:
                raise ValueError(
                    f"{path.name}: every suppress_text entry needs a name, got {entry!r}"
                )
            name = normalise(str(entry["name"]))
            if not name:
                raise ValueError(
                    f"{path.name}: suppress_text entry {entry['name']!r}"
                    " normalises to nothing"
                )
            entries.append((name, str(entry.get("note", ""))))
        return entries

    return OverrideFile(
        merge=collect("merge"),
        never=collect("never_merge"),
        stand_alone=collect_stand_alone(),
        cv_link=collect_cv_link(),
        rename=collect_rename(),
        drop_name=collect_drop_name(),
        text=collect_text(),
        never_index=collect_never_index(),
        text_only_credits=collect_text_only_credits(),
        suppress_text=collect_suppress_text(),
    )


#: D122: the section `record_cv_link` writes into, and how it opens it on a new file.
CV_LINK_SECTION = "cv_link:"
CV_LINK_PREAMBLE = (
    "#",
    "# D122: `cv_link` pins the ComicVine row a GCD row opens. The crosswalk cannot",
    "# hold the answer — a pair there also decides whose credits those are — so a",
    "# `min(cv)` pick would revert the pin on the next credits run. This section is",
    "# read by `longbox.comicvine.characters.merge_character_credits`, which applies",
    "# the entry, refuses to null it and refuses to re-pick over it.",
)


def record_cv_link(
    path: Path, gcd: int, cv: int, note: str = "", *, eol: str | None = None
) -> bool:
    """Write (or refresh) the `cv_link` entry for one GCD row; say whether it changed.

    Text rather than a YAML round trip: this file is mostly the owner's prose and
    `safe_dump` would throw every comment away. The write is idempotent — the entry
    is rebuilt and compared before anything is written — and the file is re-read
    through `load_overrides` afterwards, so a malformed section is an error here and
    not on the next merge run.
    """
    raw = ""
    if path.exists():
        with open(path, encoding="utf-8", newline="") as handle:
            raw = handle.read()
    line_ending = eol or ("\r\n" if "\r\n" in raw else "\n")
    lines = raw.split(line_ending) if raw else []
    # A trailing empty element is the file's final newline, not a line.
    trailing = bool(lines) and lines[-1] == ""
    if trailing:
        lines = lines[:-1]

    entry = [f"  - gcd: {gcd}", f"    cv: {cv}"]
    if note:
        entry.append(f"    note: {note}")

    start, end = _cv_link_section(lines)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(CV_LINK_PREAMBLE)
        lines.append(CV_LINK_SECTION)
        lines.extend(entry)
    else:
        # Where the entry for this GCD row starts and ends, if the file has one.
        bounds = _cv_link_entry(lines, start, end, gcd)
        if bounds is None:
            lines[end:end] = entry
        elif not _refresh_cv_link(lines, bounds, cv, note):
            return False

    text = line_ending.join(lines) + line_ending
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    load_overrides(path)
    return True


def _cv_link_section(lines: list[str]) -> tuple[int | None, int]:
    """`(index of the cv_link header, index one past its last line)`."""
    for index, line in enumerate(lines):
        if line.strip() == CV_LINK_SECTION:
            stop = index + 1
            while stop < len(lines):
                following = lines[stop]
                if following.strip() and not following.startswith((" ", "\t")):
                    break
                stop += 1
            # Blank lines between the section and the next one belong to neither.
            while stop > index + 1 and not lines[stop - 1].strip():
                stop -= 1
            return index, stop
    return None, 0


def _cv_link_entry(
    lines: list[str], start: int, end: int, gcd: int
) -> tuple[int, int] | None:
    """`(first line, one past the last)` of the entry for `gcd` in that section."""
    markers = {}
    for index in range(start + 1, end):
        text = lines[index].strip()
        if not text.startswith("-"):
            continue
        # A trailing comment is prose for the reader, not part of the value.
        marker = re.sub(r"\s+#.*$", "", text[1:].strip())
        if marker.startswith("gcd:"):
            markers[index] = int(marker.partition(":")[2].strip())
    for index, found in markers.items():
        if found != gcd:
            continue
        stop = end
        for following in markers:
            if following > index:
                stop = min(stop, following)
                break
        return index, stop
    return None


def _refresh_cv_link(
    lines: list[str], bounds: tuple[int, int], cv: int, note: str
) -> bool:
    """Rewrite one entry's `cv` (and `note`) in place, keeping whatever else it holds.

    The value is compared, not the line: an entry may carry a trailing comment
    ("cv: 9052  # Batwoman"), and that is the owner's prose, not drift. Only the
    number is replaced, so the comment survives a real change too.
    """
    begin, stop = bounds
    cv_index = note_index = None
    for index in range(begin, stop):
        text = lines[index].strip()
        if text.startswith("cv:") and cv_index is None:
            cv_index = index
        elif text.startswith("note:") and note_index is None:
            note_index = index
    if cv_index is None:
        raise ValueError(f"the cv_link entry at line {begin + 1} has no cv: line")

    changed = False
    current = re.sub(r"\s+#.*$", "", lines[cv_index].strip().partition(":")[2]).strip()
    if current != str(cv):
        lines[cv_index] = re.sub(r"(^\s*cv:\s*)\S+", rf"\g<1>{cv}", lines[cv_index])
        changed = True
    if note_index is not None:
        current_note = re.sub(
            r"\s+#.*$", "", lines[note_index].strip().partition(":")[2]
        ).strip()
        if note and current_note != note:
            lines[note_index] = re.sub(
                r"(^\s*note:\s*).*$",
                lambda match: f"{match.group(1)}{note}",
                lines[note_index],
            )
            changed = True
    elif note:
        # No note to keep: the new one goes under the entry's own `cv`.
        lines.insert(cv_index + 1, f"    note: {note}")
        changed = True
    return changed


def resolve_overrides(
    overrides: OverrideFile,
    by_cv: dict[int, Character],
    by_gcd: dict[int, Character],
) -> Overrides:
    """Turn `keep` references into canonical ids, once the characters are loaded."""

    def canonical(ref: tuple[str, int]) -> int:
        kind, value = ref
        found = by_cv.get(value) if kind == "cv" else by_gcd.get(value)
        return found.id if found else 0

    merge: dict[int, tuple[int, str]] = {}
    never: dict[int, tuple[int, str]] = {}
    for ref, member, note in overrides.merge:
        target = canonical(ref)
        # D134: a member need not be a row the index holds. A GCD row with no story credit
        # has no `canonical_character` entry at all — gcd 6005, the dedicated DC Artemis
        # row, is that case — and it is exactly the row no rule can place, so the pen is
        # the only thing that can. `propose` writes the membership row for it; the cost is
        # that an entry left behind by a dump that dropped its row is written too.
        if target:
            merge[member] = (target, note)
    for ref, member, note in overrides.never:
        target = canonical(ref)
        if target and member in by_gcd:
            never[member] = (target, note)
    # D119: a stand-alone row needs nothing resolved — its persona *is* its own
    # canonical row — so the entry survives only when the dump still holds the row.
    alone = {
        gcd: note for (_kind, gcd), note in overrides.stand_alone if gcd in by_gcd
    }
    # D177: same rule, same reason — the verdict is about a row, and a row the dump no
    # longer holds has no membership to take away.
    excluded = frozenset(
        gcd for (_kind, gcd), _note in overrides.never_index if gcd in by_gcd
    )
    # D184: a `text_only_credits` row is still a character, so the entry survives on the
    # same condition — the dump must still hold the row it is about.
    text_only = frozenset(
        gcd for (_kind, gcd), _note in overrides.text_only_credits if gcd in by_gcd
    )
    return Overrides(
        merge=merge,
        never=never,
        stand_alone=alone,
        never_index=excluded,
        text_only_credits=text_only,
    )


def _unnamed_fold(
    row: Character,
    by_name: dict[str, list[Character]],
    keys: frozenset[str],
) -> tuple[str, int, int] | None:
    """Which person an unnamed row inherits its name from, if the answer is clear.

    The row that holds Batman's 17 reads is filed as "Batman" with no
    disambiguation at all. The people called Batman are Bruce Wayne (10 rows), Dick
    Grayson, Jason Todd, Jean-Paul Valley, Jace Fox, Terry McGinnis and more, so the
    biggest one takes it — but only when it is alone at the top and at least two of
    the rows answering that name belong to somebody. "Robin" is five people and
    four rows named after him: that is a coin flip, and a coin flip is not a merge.
    """
    name = normalise_name(row.name)
    if not name:
        return None
    people = Counter(
        person_of(other, keys)[0] for other in by_name.get(name, [])
    )
    people.pop(None, None)
    if not people:
        return None
    ranked = people.most_common()
    top, count = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == count:
        return None
    if count < MIN_FOLD_MATES:
        return None
    return top, count, sum(people.values())


def propose(
    rows: list[Character],
    series: frozenset[str],
    overrides: Overrides,
    links: Sequence[Link] = (),
    manual: Mapping[int, tuple[int, str]] | None = None,
) -> Plan:
    """Every row's verdict, for review. Nothing is written here.

    `links` is what `load_relations` reads from GCD: the pass that folds on them runs
    after the name-and-identity pass and before the owner's file, so a fold the
    relations propose can still be taken back by a `never_merge` entry.

    `manual` is what `load_manual` reads from `character_member`: the folds a human
    already decided (D107). A proposal that would move such a row elsewhere is not
    applied and not dropped either — it becomes a `needs review` verdict that names
    the human's decision, so the CSV records the keep instead of the pass silently
    overturning it.
    """
    # D119: a stand-alone row is its own persona, so it takes no part in the name
    # pass — not as a member (nothing folds it) and not as an entry (nothing folds
    # into it). Leaving it in could make it a family's survivor, and then its mantle's
    # rows would be folded into it again: the mantle fold this kind exists to stop.
    # D134: the owner's file may fold a member into a stand-alone row's persona, and a
    # stand-alone row is not in `rows` below — so every row is kept aside for the lookups
    # the pen needs.
    all_rows = list(rows)
    stand_alone = dict(overrides.stand_alone)
    standing = [row for row in rows if (row.gcd_id or 0) in stand_alone]
    if standing:
        rows = [row for row in rows if (row.gcd_id or 0) not in stand_alone]

    # D177: a `never_index` row is not a character, so it takes no part in any pass —
    # not as a member, not as an entry, not as a name — and the plan states that its
    # membership row goes. The verdict has to be a removal rather than an absence
    # (D100): `v_character_issue` joins membership, so deleting the row is the only way
    # to take a bucket's appearances off a page, and stating it once is what makes the
    # second run report `removed 0` instead of leaving the row behind.
    never_index = set(overrides.never_index)
    removals = [
        Removal(row.gcd_id, "never_index")
        for row in all_rows
        if (row.gcd_id or 0) in never_index
    ]
    if never_index:
        rows = [row for row in rows if (row.gcd_id or 0) not in never_index]

    keys = person_keys(rows, series)
    demoted = demoted_personas(rows, keys)
    grouped = families(rows, keys, demoted)
    survivors = {key: choose_survivor(group, key) for key, group in grouped.items()}
    persons = [
        Person(key, display_name(key), survivors[key].id) for key in sorted(survivors)
    ]
    by_id = {row.id: row for row in all_rows}
    entry_of = {row.id: survivors[key].id for key, family in grouped.items() for row in family}
    people = {person.canonical_id: person.person_key for person in persons}
    folds = relation_folds(rows, links, entry_of, people) if links else []
    by_name: dict[str, list[Character]] = defaultdict(list)
    for row in rows:
        name = normalise_name(row.name)
        if name:
            by_name[name].append(row)

    proposals: list[Proposal] = []

    # Every row of a person's family: the survivor keeps the entry, the rest fold.
    for key, group in grouped.items():
        survivor = survivors[key]
        for row in group:
            if row.id == survivor.id:
                proposals.append(
                    Proposal(row, row, "keep", "person", CONFIDENCE_PERSON, f"person: {key}", person=key)
                )
                continue
            raw, _ = person_of(row, keys)
            names_somebody = any(
                other in keys or looks_like_person_name(other) for other in row.identity
            )
            if raw != key and names_somebody and key not in row.identity:
                # The row carries a demoted persona's name but says it is somebody
                # else ("Night Thrasher | Donyell Taylor" is Dwayne Taylor's brother).
                # The persona does not get an entry back, but this row does not
                # become the person either: a human decides.
                proposals.append(
                    Proposal(
                        row,
                        survivor,
                        "needs review",
                        None,
                        None,
                        f"named {row.name!r}, disambiguated {row.identity_label}: "
                        f"not {display_name(key)}",
                        person=key,
                    )
                )
                continue
            proposals.append(
                Proposal(
                    row,
                    survivor,
                    "auto",
                    "person",
                    CONFIDENCE_PERSON,
                    f"person: {key} ({display_name(key)})",
                    person=key,
                )
            )

    # Rows that belong to nobody: either the name of a person carries them, or they
    # stand alone. Anything a reviewer could reasonably want to look at is listed.
    for row in rows:
        key, why = person_of(row, keys)
        if key:
            continue
        name = normalise_name(row.name)
        if why == "ambiguous":
            proposals.append(
                Proposal(
                    row,
                    row,
                    "needs review",
                    None,
                    None,
                    f"names two people: {row.identity_label}",
                )
            )
            continue
        if not row.identity:
            fold = _unnamed_fold(row, by_name, keys)
            if fold is not None:
                person_key, count, total = fold
                person_key = resolve_person(person_key, demoted)
                proposals.append(
                    Proposal(
                        row,
                        survivors[person_key],
                        "auto",
                        "fuzzy",
                        CONFIDENCE_FUZZY,
                        f"unnamed; {count} of the {total} rows named "
                        f"{row.name!r} are {display_name(person_key)}",
                        person=person_key,
                    )
                )
            elif name and any(person_of(other, keys)[0] for other in by_name.get(name, [])):
                proposals.append(
                    Proposal(
                        row,
                        row,
                        "needs review",
                        None,
                        None,
                        f"unnamed, and {row.name!r} is several people",
                    )
                )
            continue
        # A single identity token that looks like a name but was refused as a key:
        # either it is a series, or too many rows answer to it.
        for token in sorted(row.identity):
            if not looks_like_person_name(token):
                continue
            if token in series:
                reason = f"{token!r} is a series name, not a person"
            else:
                reason = f"{token!r} is the name of many rows"
            if row.shelf or row.read:
                proposals.append(Proposal(row, row, "needs review", None, None, reason))
            break

    # D75: the relations' turn. A fold is a judgement about two *entries*, so every
    # row the name pass kept on its own now follows the entry the relations chose —
    # including the row that was the folded entry's survivor, which becomes a member
    # like the rest. The absorbed entry's name goes away with it: one entry, one name.
    if folds:
        absorbed = {fold.member: fold for fold in folds}
        rows_of: dict[int, list[Character]] = defaultdict(list)
        for row in rows:
            rows_of[entry_of.get(row.id, row.id)].append(row)

        # One verdict per row, keyed by the row: the name pass wrote most of them, and
        # the relations now overwrite the ones whose entry they absorb. Overwriting
        # rather than appending matters for a row that had nothing to say for itself —
        # its filing is a `backfill` row, and it has no proposal to replace.
        by_member: dict[int, Proposal] = {p.member.id: p for p in proposals}
        for fold in folds:
            keep_row = by_id[fold.keep]
            for row in rows_of.get(fold.member, []):
                current = by_member.get(row.id)
                if (
                    current is not None
                    and current.decision == "auto"
                    and current.keep.id == keep_row.id
                ):
                    continue
                reason = fold.reason
                if current is not None and current.member.id != current.keep.id:
                    reason = f"{reason} ({current.reason})"
                by_member[row.id] = Proposal(
                    member=row,
                    keep=keep_row,
                    decision="auto",
                    method="relation",
                    confidence=CONFIDENCE_RELATION,
                    reason=reason,
                    person=fold.person or (current.person if current else ""),
                )
        proposals = list(by_member.values())
        persons = [person for person in persons if person.canonical_id not in absorbed]

    # The owner's file has the last word, in both directions. A `keep` reference is
    # remapped through the plan: if the row it names was itself folded into its
    # person, the override folds into that person's entry, so a family never ends up
    # pointing at two rows.
    folded_into = {
        row.id: survivors[key].id for key, family in grouped.items() for row in family
    }
    if folds:
        absorbed_at = {fold.member: fold.keep for fold in folds}
        for row in rows:
            entry = entry_of.get(row.id, row.id)
            if entry in absorbed_at:
                folded_into[row.id] = absorbed_at[entry]

    def entry_for(row_id: int) -> int:
        return folded_into.get(row_id, row_id)

    for member_gcd, (target, note) in overrides.merge.items():
        member = next((row for row in rows if row.gcd_id == member_gcd), None)
        keep = by_id.get(entry_for(target))
        if keep is None:
            continue
        if member is None:
            # D134: the pen may fold a GCD row the index has no `canonical_character` row
            # for at all — a row with no story credit is precisely the one no rule can
            # place, and gcd 6005 (the dedicated DC Artemis row: a same-person relation to
            # 6004, zero credits in the 2026-11-15 dump) is that case. The membership row
            # is the whole point of the entry, so the placeholder carries the id and
            # nothing else; it is never added to `rows`, where it would join a family.
            member = Character(0, member_gcd, None, "", None, 0, 0, 0)
        # D175: the placeholder above carries id 0, and every placeholder carries it, so
        # filtering on the id dropped *every* earlier placeholder's proposal: two merge
        # entries for rows the index has no `canonical_character` entry for wrote one
        # membership row between them, and the third (D134's gcd 6005) lost its own once
        # D175's 9515 and 36818 joined the file — which moved ComicVine's Artemis credits
        # onto gcd 32586 and `tests/test_characters.py`'s from-empty rebuild caught it.
        # The GCD id is what the pen names, so that is what the filter matches.
        proposals = [p for p in proposals if p.member.gcd_id != member_gcd]
        # D169: the pen may name the row a family kept. The rows that fold into it
        # follow the same keep — left where they were they would point at a member,
        # which is a page that no longer exists — and the person goes with them: a
        # person whose entry is somebody's member is not a persona of its own.
        if any(p.keep.id == member.id and p.decision in {"auto", "keep"} for p in proposals):
            proposals = [
                p
                if p.keep.id != member.id or p.decision not in {"auto", "keep"}
                else Proposal(
                    p.member,
                    keep,
                    p.decision,
                    p.method,
                    p.confidence,
                    p.reason,
                    p.override,
                    p.person,
                )
                for p in proposals
            ]
        persons = [person for person in persons if person.canonical_id != member.id]
        person_key = next(
            (person.person_key for person in persons if person.canonical_id == keep.id), ""
        )
        proposals.append(
            Proposal(
                member,
                keep,
                "auto",
                "manual",
                CONFIDENCE_MANUAL,
                f"override: {note}" if note else "override",
                override="merge",
                person=person_key,
            )
        )

    if overrides.never:
        # D134: a relation fold can land the member on a *persona* of the person the
        # entry names instead of on the person's own row — GCD files gcd 6021's unnamed
        # Batman archive copy as "republished as" gcd 72297's, whose membership is
        # Bruce's, so the fold's keep is 33068455 and not Bruce's 33054378. Comparing
        # row ids let that fold through a `never_merge`; the entry is a statement about
        # two people, so the person is what it is matched against.
        person_key_of = {row.id: key for key, family in grouped.items() for row in family}
        refreshed: list[Proposal] = []
        for proposal in proposals:
            entry = overrides.never.get(proposal.member.gcd_id or 0)
            target = entry_for(entry[0]) if entry else None
            same_person = (
                target is not None
                and proposal.person
                and person_key_of.get(target) == proposal.person
            )
            if (
                entry
                and (target == proposal.keep.id or same_person)
                and proposal.decision == "auto"
            ):
                refreshed.append(
                    Proposal(
                        proposal.member,
                        proposal.keep,
                        "needs review",
                        None,
                        None,
                        f"never_merge: {entry[1]}" if entry[1] else "never_merge override",
                        override="never_merge",
                        person=proposal.person,
                    )
                )
            else:
                refreshed.append(proposal)
        proposals = refreshed

    # D107: a human's decision has the last word over the rules, and over nothing else.
    # GCD 6004 is Artemis of Bana-Mighdall — the 1995 Wonder Woman — and the name pass
    # folded her row into Diana's entry because that is the mantle they share. The row
    # that says otherwise is `manual`, so the proposal is not applied: it becomes a
    # review verdict naming the human's decision, which is the keep, recorded. A
    # `manual` proposal from the owner's file is the one thing that may revise such a
    # row, so it is left alone here.
    if manual:
        reconciled: list[Proposal] = []
        for proposal in proposals:
            entry = manual.get(proposal.member.gcd_id or 0)
            if (
                entry
                and proposal.decision == "auto"
                and proposal.method != "manual"
                and entry[0] != proposal.keep.id
            ):
                reconciled.append(
                    Proposal(
                        proposal.member,
                        by_id.get(entry[0], proposal.keep),
                        "needs review",
                        None,
                        None,
                        f"manual: {entry[1]}" if entry[1] else "manual: the row is a verdict",
                        override="manual_keep",
                        person=proposal.person,
                    )
                )
            else:
                reconciled.append(proposal)
        proposals = reconciled

    # D119: the owner's stand-alone rows, last so nothing above can revise them. The
    # verdict is a self member row — method `manual`, because a person's membership is
    # somebody's decision and not this pass's opinion — which is what D107's correction
    # wrote by hand and what a rebuild has to reproduce.
    for row in standing:
        note = stand_alone[row.gcd_id or 0]
        proposals.append(
            Proposal(
                row,
                row,
                "stand alone",
                "manual",
                CONFIDENCE_MANUAL,
                f"stand_alone: {note}" if note else "stand_alone override",
                override="stand_alone",
            )
        )

    return Plan(proposals=proposals, persons=persons, removals=removals)


def _sync_persons(conn: psycopg.Connection, plan: Plan) -> dict[str, int]:
    """Write character_person to match the plan. Idempotent."""
    with conn.cursor() as cur:
        cur.execute("select person_key, display_name, canonical_id from character_person")
        existing = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        wanted = {p.person_key: (p.display_name, p.canonical_id) for p in plan.persons}
        inserted = sum(1 for key in wanted if key not in existing)
        changed = sum(
            1 for key, value in wanted.items() if key in existing and existing[key] != value
        )
        stale = [key for key in existing if key not in wanted]
        if stale:
            cur.execute("delete from character_person where person_key = any(%s)", (stale,))
        for key, (name, canonical_id) in wanted.items():
            cur.execute(
                """
                insert into character_person (person_key, display_name, canonical_id)
                values (%s, %s, %s)
                on conflict (person_key) do update
                   set display_name = excluded.display_name,
                       canonical_id = excluded.canonical_id,
                       updated_at = now()
                 where (character_person.display_name, character_person.canonical_id)
                       is distinct from (excluded.display_name, excluded.canonical_id)
                """,
                (key, name, canonical_id),
            )
    return {"persons_inserted": inserted, "persons_changed": changed, "persons_removed": len(stale)}


def apply_members(conn: psycopg.Connection, plan: Plan) -> dict[str, int]:
    """Write the auto decisions into character_member and the persons behind them.

    D100: a row is removed only when the plan carries an explicit `Removal` for it.
    Treating "absent from the plan" as "remove" is not a verdict — it is the plan
    saying nothing — and it is what deleted Marc Slayton's row (GCD 61437) on
    2026-11-27 when the writer had no proposal for him at all. Absent now means
    untouched, and the rows that rule saved are counted in `absent_kept` so a run can
    be audited without writing anything.

    A removal deletes the membership row and nothing else: `character_issue` is the
    evidence a later plan reads, and `v_character_issue` loses an appearance only
    because the membership is gone, so deleting the evidence too would make the
    verdict unrecoverable.

    D107: a `manual` row is somebody's decision, so the writer does not overturn one
    with a heuristic; only a fresh `manual` proposal (what the override file produces)
    may replace it. Those rows are counted in `manual_kept`.
    """
    # D119: a stand-alone verdict is applied like an auto one — it is the row's
    # membership — and its method is `manual`, so a later heuristic run cannot overturn
    # it any more than it can overturn an owner's merge entry.
    decided = [
        p
        for p in plan.proposals
        if p.decision in {"auto", "stand alone"} and p.method
    ]
    # `character_member` is keyed by the GCD character, so a fold whose member is a
    # ComicVine-only row has no key to write. The deep fetch found 735 characters
    # ComicVine holds and GCD does not, and the person pass now proposes one as a
    # member — a Kate Kane persona filed under "unnamed", among others. They stay
    # unfolded, and are counted rather than crashed on.
    target = [p for p in decided if p.member.gcd_id is not None]
    cv_only = len(decided) - len(target)
    # D100: only an explicit verdict may remove a row, and a verdict wins over a
    # proposal for the same row — a plan that both folds and removes a member is
    # contradicting itself, and the specific verdict must not be silently undone by
    # the generic one later in this same function.
    verdicts = {removal.gcd_id for removal in plan.removals}
    named = [p for p in target if p.member.gcd_id not in verdicts]
    with conn.cursor() as cur:
        cur.execute("select gcd_character_id, canonical_id, method from character_member")
        existing = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    kept_manual = {
        p.member.gcd_id
        for p in named
        if existing.get(p.member.gcd_id, (None, None))[1] == "manual" and p.method != "manual"
    }
    writes = [p for p in named if p.member.gcd_id not in kept_manual]
    with conn.cursor() as cur:
        cur.execute("drop table if exists _target_members")
        cur.execute(
            """
            create temporary table _target_members (
                gcd_character_id bigint primary key,
                canonical_id bigint not null,
                method text not null,
                confidence numeric(4, 3) not null,
                notes text not null
            )
            """
        )
        with cur.copy(
            "copy _target_members (gcd_character_id, canonical_id, method, confidence, notes) from stdin"
        ) as copy:
            for proposal in writes:
                copy.write_row(
                    (
                        proposal.member.gcd_id,
                        proposal.keep.id,
                        proposal.method,
                        proposal.confidence,
                        proposal.reason,
                    )
                )

        # Everything the plan did not name is left exactly as it is; what it named
        # here is what it wants written, which is `writes` and not `target`.
        wanted = {p.member.gcd_id: (p.keep.id, p.method) for p in writes}
        removed = [key for key in existing if key in verdicts]
        if removed:
            cur.execute(
                "delete from character_member where gcd_character_id = any(%s)",
                (removed,),
            )
        surviving = {key: row for key, row in existing.items() if key not in verdicts}
        inserted = sum(1 for key in wanted if key not in surviving)
        changed = sum(
            1 for key, value in wanted.items() if key in surviving and surviving[key] != value
        )
        absent_kept = sum(
            1
            for key, (_, method) in surviving.items()
            if method != "backfill" and key not in wanted and key not in kept_manual
        )

        cur.execute(
            """
            insert into character_member
                (gcd_character_id, canonical_id, method, confidence, notes)
            select gcd_character_id, canonical_id, method, confidence, notes
            from _target_members
            on conflict (gcd_character_id) do update
               set canonical_id = excluded.canonical_id,
                   method = excluded.method,
                   confidence = excluded.confidence,
                   notes = excluded.notes
             where (character_member.canonical_id, character_member.method)
                   is distinct from (excluded.canonical_id, excluded.method)
            """
        )
        written = cur.rowcount
        cur.execute("drop table if exists _target_members")
    persons = _sync_persons(conn, plan)
    return {
        "candidates": len(target),
        "cv_only_skipped": cv_only,
        "inserted": inserted,
        "changed": changed,
        "removed": len(removed),
        "absent_kept": absent_kept,
        "manual_kept": len(kept_manual),
        "written": written,
        **persons,
    }


def merged_counts(conn: psycopg.Connection) -> dict[int, dict[str, int]]:
    """Per canonical character, the counts the view reports *now*."""
    with conn.cursor() as cur:
        cur.execute(MERGED_SQL)
        return {
            row[0]: {"catalog": row[1], "shelf": row[2], "read": row[3]}
            for row in cur.fetchall()
        }


def write_csv(path: Path, plan: Plan) -> int:
    """The candidate list, review queue first: shelf and reads decide what matters."""
    ordered = sorted(
        plan.proposals,
        key=lambda p: (
            p.decision != "needs review",
            p.decision == "keep",
            -p.member.shelf,
            -p.member.read,
            normalise_name(p.member.name),
            p.member.gcd_id or 0,
        ),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "decision",
                "override",
                "person",
                "person_name",
                "canonical",
                "canonical_name",
                "gcd_row",
                "name",
                "disambiguation",
                "catalog",
                "shelf",
                "read",
                "method",
                "confidence",
                "reason",
            ]
        )
        for proposal in ordered:
            reason = proposal.reason
            if (
                proposal.decision == "auto"
                and proposal.method
                and proposal.member.gcd_id is None
            ):
                reason = f"{reason}; not applied: ComicVine-only, no GCD row to fold"
            writer.writerow(
                [
                    proposal.decision,
                    proposal.override,
                    proposal.person,
                    proposal.person_name,
                    proposal.keep.id,
                    proposal.keep.name,
                    proposal.member.gcd_id,
                    proposal.member.name,
                    proposal.member.disambiguation or "",
                    proposal.member.catalog,
                    proposal.member.shelf,
                    proposal.member.read,
                    proposal.method or "",
                    "" if proposal.confidence is None else f"{proposal.confidence:.3f}",
                    reason,
                ]
            )
    return len(ordered)


# ---------------------------------------------------------------------------
# D67: the review report.
#
# The merge folds by the *person*, and a fold is a judgement about names: GCD files
# "Batman | Bruce Wayne" and the app prints one Bruce Wayne. That judgement is
# usually obvious and occasionally wrong — gcd:6557, "Superman | Jon Kent, Lois and
# Clark's son", put a 1987 Groo cameo, and ComicVine's own Superman, under a
# character born in 2015. The owner asked to double-check the grouping for the
# persons he reads most, so this mode prints what the merge decided about the *rows*
# behind each person, most-shelved person first, and says which rows to look at.
#
# The flag is one question a human can answer in a second: **does the name this row
# carries belong to somebody else?** A name is not evidence of one person — "Batman"
# is Bruce Wayne's 33 times over and Jason Todd's once — so a row named after the
# mantle is fine when the mantle is *this* person's, and worth a look when the corpus
# files that name mostly under somebody else. That is the Jon Kent case stated as a
# rule: the row named "Superman" folds into Jon Kent while most of the rows named
# "Superman" that name their person at all name Clark Kent.
#
# Nothing here writes: no membership row, no stats, no request_log. The owner's
# answers go into db/character_overrides.yaml, which the merge then applies.
# ---------------------------------------------------------------------------

REVIEW_COLUMNS = (
    "person_id",
    "person_name",
    "shelf",
    "catalog",
    "read",
    "member_gcd_id",
    "member_name",
    "member_disambiguation",
    "method",
    "confidence",
    "notes",
    "suspicious",
    "suspicion",
)


@dataclass(frozen=True)
class ReviewRow:
    """One folded row, with the question the owner is being asked about it."""

    person_id: int
    person_name: str
    shelf: int
    catalog: int
    read: int
    member: Character
    method: str
    confidence: float | None
    notes: str
    suspicion: str = ""

    @property
    def suspicious(self) -> bool:
        return self.suspicion != ""


def name_owners(
    rows: list[Character], keys: frozenset[str]
) -> dict[str, Counter[str]]:
    """Which person each name belongs to, counted over the rows that name one.

    A row contributes its name to its person. Rows that name nobody (`person_of`
    answers None) are counted nowhere: an unnamed row carries no evidence about who
    a name belongs to, and the merge already refuses to let one decide.
    """
    owners: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        name = normalise_name(row.name)
        if not name:
            continue
        key, _ = person_of(row, keys)
        if key:
            owners[name][key] += 1
    return dict(owners)


def review_of(
    member: Character, person_key: str, owners: dict[str, Counter[str]]
) -> str:
    """Why this row is worth a look, or nothing when its name is the person's own.

    The test is the *name*, not the disambiguation: the disambiguation is what the
    merge already believed, and asking it again would answer itself. "Superman
    | Jon Kent" is suspicious because "Superman" mostly belongs to Clark Kent, not
    because GCD wrote Jon Kent in the second column.
    """
    name = normalise_name(member.name)
    if not name or name == person_key:
        return ""
    counted = owners.get(name)
    if not counted:
        return ""
    top, count = counted.most_common(1)[0]
    if top == person_key:
        return ""
    others = sum(counted.values()) - count
    if count < 2 or count <= others:
        # The name is shared, or only one row names it: a split, not a suspect.
        return ""
    total = count + others
    if display_name(top).casefold() == name:
        # The name is itself a person: the corpus files these rows under an entry
        # called "Red Hood" while this one says Jason Todd. Worth a look, and the
        # sentence has to say so plainly or it reads as a mistake.
        return (
            f"named {member.name!r}, which the index files as a person of its own "
            f"({count} of the {total} rows named {member.name!r}); this row says "
            f"{display_name(person_key)}"
        )
    return (
        f"named {member.name!r}, which belongs to {display_name(top)} "
        f"({count} of the {total} rows named {member.name!r} that name a person) "
        f"rather than to {display_name(person_key)}"
    )


def review_rows(
    plan: Plan,
    counts: dict[int, dict[str, int]],
    owners: dict[str, Counter[str]],
    limit: int = DEFAULT_REVIEW_LIMIT,
) -> list[ReviewRow]:
    """The top `limit` persons by shelf appearances, one row per folded member.

    The person's own row is not listed: it is the entry, not a decision about it.
    Inside a person the suspects come first, then by name, so a reader who stops
    after the first line of each block still sees what to check.
    """
    families: dict[int, list[Proposal]] = defaultdict(list)
    for proposal in plan.proposals:
        if proposal.decision == "auto":
            families[proposal.keep.id].append(proposal)

    ordered = sorted(
        families.items(),
        key=lambda item: (
            -counts.get(item[0], {}).get("shelf", 0),
            -counts.get(item[0], {}).get("catalog", 0),
            item[0],
        ),
    )[: max(limit, 0)]

    records: list[ReviewRow] = []
    for person_id, proposals in ordered:
        counted = counts.get(person_id, {})
        for proposal in sorted(
            proposals,
            key=lambda proposal: (
                not review_of(proposal.member, proposal.person, owners),
                normalise_name(proposal.member.name),
                proposal.member.gcd_id or 0,
            ),
        ):
            records.append(
                ReviewRow(
                    person_id=person_id,
                    person_name=proposal.person_name,
                    shelf=counted.get("shelf", 0),
                    catalog=counted.get("catalog", 0),
                    read=counted.get("read", 0),
                    member=proposal.member,
                    method=proposal.method or "",
                    confidence=proposal.confidence,
                    notes=proposal.reason,
                    suspicion=review_of(proposal.member, proposal.person, owners),
                )
            )
    return records


def write_review(path: Path, records: list[ReviewRow]) -> int:
    """Write the review CSV. Returns the number of rows written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(REVIEW_COLUMNS)
        for record in records:
            writer.writerow(
                [
                    record.person_id,
                    record.person_name,
                    record.shelf,
                    record.catalog,
                    record.read,
                    record.member.gcd_id,
                    record.member.name,
                    record.member.disambiguation or "",
                    record.method,
                    "" if record.confidence is None else f"{record.confidence:.3f}",
                    record.notes,
                    "yes" if record.suspicious else "",
                    record.suspicion,
                ]
            )
    return len(records)


def review_table(records: list[ReviewRow]) -> str:
    """The same rows as one compact table, one block per person."""
    lines: list[str] = []
    person_id: int | None = None
    for record in records:
        if record.person_id != person_id:
            person_id = record.person_id
            lines.append(
                f"{record.person_name or '?'} ({record.person_id}) — "
                f"{record.shelf} shelf, {record.catalog} catalog, {record.read} read"
            )
        mark = "!" if record.suspicious else " "
        gcd_id = record.member.gcd_id
        member = (record.member.name or "")[:24]
        disambiguation = (record.member.disambiguation or "")[:36]
        lines.append(
            f"  {mark} {gcd_id if gcd_id is not None else '-':>7} {member:<24}"
            f" {disambiguation:<36} {record.method:<7} {record.notes}"
        )
        if record.suspicious:
            lines.append(f"      ^ {record.suspicion}")
    return "\n".join(lines)


def summarise(plan: Plan) -> dict[str, object]:
    auto = [p for p in plan.proposals if p.decision == "auto"]
    review = [p for p in plan.proposals if p.decision == "needs review"]
    alone = [p for p in plan.proposals if p.decision == "stand alone"]
    by_method: dict[str, int] = defaultdict(int)
    for proposal in auto:
        by_method[proposal.method or "?"] += 1
    return {
        "candidates": len(plan.proposals),
        "auto": len(auto),
        "auto_cv_only": sum(
            1 for p in auto if p.method and p.member.gcd_id is None
        ),
        "needs_review": len(review),
        "auto_by_method": dict(sorted(by_method.items())),
        # D119: rows the owner's file keeps as their own persona, counted apart from
        # the heuristics' work so a run says who it is leaving alone.
        "stand_alone": len(alone),
        "stand_alone_gcd": sorted(p.member.gcd_id or 0 for p in alone),
        "needs_review_on_shelf": sum(1 for p in review if p.member.shelf > 0),
        "needs_review_read": sum(1 for p in review if p.member.read > 0),
        # D100: a removal is a verdict the plan states, so a run says how many it holds
        # before it writes anything. Zero is the normal number.
        "removals": len(plan.removals),
        "persons": len(plan.persons),
        "persons_with_members": sum(1 for p in plan.persons if p.display_name),
    }


def reference_cases(
    conn: psycopg.Connection,
    rows: list[Character],
    plan: Plan,
) -> list[dict[str, object]]:
    """Old vs new for the three characters the milestone names."""
    merged = merged_counts(conn)
    cases = []
    for name, person_key in (
        ("Batman", "bruce wayne"),
        ("Robin", "dick grayson"),
        ("Robin", "jason todd"),
    ):
        survivor_id = plan.survivor_of(person_key)
        survivor = next((row for row in rows if row.id == survivor_id), None)
        if survivor is None:
            continue
        members = [p for p in plan.proposals if p.decision == "auto" and p.keep.id == survivor_id]
        cases.append(
            {
                "name": name,
                "person": person_key,
                "survivor_gcd": survivor.gcd_id,
                "survivor_id": survivor.id,
                "survivor_name": survivor.name,
                "before": {
                    "catalog": survivor.catalog,
                    "shelf": survivor.shelf,
                    "read": survivor.read,
                },
                "after": merged.get(survivor_id, {"catalog": 0, "shelf": 0, "read": 0}),
                "members": len(members),
                "row_names": sorted({p.member.name for p in members} | {survivor.name}),
            }
        )
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge GCD character rows into one entry per person."
    )
    parser.add_argument("--apply", action="store_true", help="commit; the default rolls back")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument(
        "--review",
        action="store_true",
        help="write the review report for the top persons and change nothing",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_REVIEW_LIMIT,
        help=f"how many persons --review covers (default {DEFAULT_REVIEW_LIMIT})",
    )
    parser.add_argument("--review-csv", type=Path, default=DEFAULT_REVIEW)
    parser.add_argument("--quiet", action="store_true", help="no JSON summary")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2

    with psycopg.connect(url) as conn:
        conn.autocommit = False
        rows = load_characters(conn)
        series = load_series_names(conn)
        by_cv = {row.cv_id: row for row in rows if row.cv_id is not None}
        by_gcd = {row.gcd_id: row for row in rows if row.gcd_id is not None}
        overrides = resolve_overrides(load_overrides(args.overrides), by_cv, by_gcd)

        plan = propose(rows, series, overrides, load_relations(conn), load_manual(conn))

        # D67: the review mode reads and prints, and nothing else. It returns before
        # `write_csv` and before the preview-apply, so not one row moves.
        if args.review:
            owners = name_owners(rows, person_keys(rows, series))
            records = review_rows(plan, merged_counts(conn), owners, args.limit)
            written = write_review(args.review_csv, records)
            flagged = sum(1 for record in records if record.suspicious)
            persons = len({record.person_id for record in records})
            print(review_table(records))
            print(
                f"{persons} persons, {written} folded rows, {flagged} suspicious — "
                f"{args.review_csv}"
            )
            return 0

        written = write_csv(args.csv, plan)
        summary = summarise(plan)

        # The dry run applies inside a transaction it then rolls back, so the
        # "after" numbers are the real post-apply numbers and nothing persists.
        preview = apply_members(conn, plan)
        cases = reference_cases(conn, rows, plan)
        conn.rollback()

        result = preview
        if args.apply:
            result = apply_members(conn, plan)
            conn.commit()

        payload = {
            "mode": "apply" if args.apply else "dry-run",
            "csv": str(args.csv.relative_to(ROOT)) if args.csv.is_relative_to(ROOT) else str(args.csv),
            "csv_rows": written,
            "overrides": {
                "merge": len(overrides.merge),
                "never_merge": len(overrides.never),
                "stand_alone": len(overrides.stand_alone),
            },
            **summary,
            "membership": result,
            "reference_cases": cases,
        }
        if not args.quiet:
            print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
