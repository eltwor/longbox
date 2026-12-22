"""Merge ComicVine characters into the index built from GCD story credits.

Two steps, both local: the crosswalk and the alias pass, with no API calls."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import psycopg

from longbox import character_merge, character_stats
from longbox.matching.normalise import normalise_publisher

ROOT = Path(__file__).resolve().parents[3]
#: D75: the owner's pen for this table, beside `db/character_overrides.yaml`.
DEFAULT_OVERRIDES = ROOT / "db" / "character_crosswalk_overrides.yaml"
#: D122: the character index's own overrides file, read through `character_merge`'s
#: loader so this module and the merge pass parse one file one way.
CHARACTER_OVERRIDES = character_merge.DEFAULT_OVERRIDES

#: GCD's relation ids (see `longbox.character_merge`): the two that say two rows are
#: one person, and the one that says a row is an identity other people also hold —
#: the armour, not the man. Only the mantle's own row (no identity in its
#: disambiguation) is demoted by it; the rows that name the people under it are the
#: ones it points at, and demoting them would demote the whole family.
RELATION_SAME_PERSON = frozenset({1, 2})
RELATION_OTHER_PERSON = frozenset({4})

#: What each bonus costs, in confidence. Ranked so disambiguation beats a relation
#: link, and a demotion outweighs both: a candidate GCD itself ties to somebody else
#: is the wrong row however well its name fits.
BONUS_REAL_NAME = 0.10
BONUS_RELATION = 0.06
DEMOTION = -0.15
#: D134: a candidate whose own series are published by somebody else than
#: ComicVine's character appears under is not the row ComicVine means, however
#: exactly the name matches — CV 2359 (DC's Artemis, 46 DC appearances) paired to
#: gcd 5465 ("Artemis | Lindsey Stirling's Artemis", 191 Marvel story credits)
#: because both are filed "Artemis". It costs more than both bonuses together, so a
#: same-publisher row with no other evidence still beats it.
DEMOTION_PUBLISHER = -0.25

# Matching is by name, then by GCD aliases, then by ComicVine's real_name. The
# lookups are built once per run: a correlated search over 66k characters for every
# ComicVine row takes minutes, which a dictionary does in seconds.
#
# D75 changed what happens when a name has several owners. It used to take the
# English row with the lowest id — which is how ComicVine's Superman (4005-1807) came
# to point at gcd 6557, "Superman | Jon Kent, Lois and Clark's son", while comics.org
# answers /character/20/ for the same name. The pick now reads what GCD says about
# the candidates themselves, and the owner's file decides what no rule can.

CANDIDATES_SQL = """
select cc.gcd_character_id, cc.name, coalesce(cc.disambiguation, ''), cc.language_id
from canonical_character cc
where cc.gcd_character_id is not null and cc.name <> ''
"""

ALIASES_SQL = """
select lower(n.name), cc.gcd_character_id
from canonical_character_name n
join canonical_character cc on cc.id = n.canonical_character_id
where cc.gcd_character_id is not null and n.name <> ''
order by lower(n.name), cc.gcd_character_id
"""

CV_CHARACTERS_SQL = """
select cv_character_id, name, coalesce(real_name, '')
from cv.character
where name <> ''
order by cv_character_id
"""

#: D134: the GCD rows a pin may name. A member row counts: D119's stand-alone rows and
#: every `merge` fold are identities whose appearances sit on the persona, and a pin to
#: one of them is a pin to the person. Without this, `resolve_pin` followed gcd 6005's
#: single `republished as` link to 32586 and quietly pinned a French duplicate instead.
LIVE_CHARACTERS_SQL = """
select gcd_character_id from canonical_character where gcd_character_id is not null
union
select gcd_character_id from character_member
"""

#: D134: who publishes a person's GCD credits — `gcd_story_character` through the
#: story's issue and series. It is the raw credit list on purpose: `character_issue` is
#: the *projection*, and for a folded row it answers with the persona's whole bundle.
#: The cost is ~11s per credits run; there is no cheaper honest read.
PUBLISHERS_SQL = """
select sc.character_id, p.name
from gcd.gcd_story_character sc
join gcd.gcd_story s on s.id = sc.story_id
join gcd.gcd_issue gi on gi.id = s.issue_id
join gcd.gcd_series gs on gs.id = gi.series_id
join gcd.gcd_publisher p on p.id = gs.publisher_id
group by 1, 2
"""

#: D134: the other side of the comparison — the publishers of the volumes a ComicVine
#: character appears in. `cv.character.publisher_name` is filled by a detail fetch and
#: almost no row has had one, so the appearances are the honest signal.
CV_PUBLISHERS_SQL = """
select x.cv_character_id, v.publisher_name
from cv.issue_character x
join cv.issue i on i.cv_issue_id = x.cv_issue_id
join cv.volume v on v.cv_volume_id = i.cv_volume_id
where coalesce(v.publisher_name, '') <> ''
union
select vc.cv_character_id, v.publisher_name
from cv.volume_character vc
join cv.volume v on v.cv_volume_id = vc.cv_volume_id
where coalesce(v.publisher_name, '') <> ''
"""

RELATIONS_SQL = """
select relation_type_id, from_character_id, to_character_id
from gcd.gcd_character_relation
where relation_type_id = any(%s)
order by relation_type_id, from_character_id, to_character_id
"""


def normalise(text: str | None) -> str:
    """A comparison key: casefolded, accentless, punctuation-free, single-spaced."""
    stripped = unicodedata.normalize("NFKD", (text or "").strip())
    stripped = "".join(char for char in stripped if not unicodedata.combining(char))
    stripped = re.sub(r"[^a-z0-9]+", " ", stripped.lower())
    return " ".join(stripped.split())


@dataclass(frozen=True)
class Candidate:
    """One GCD character ComicVine may mean: the row and what it says about itself."""

    gcd_id: int
    name: str
    disambiguation: str
    language_id: int | None

    @property
    def identities(self) -> frozenset[str]:
        """The identities the disambiguation names, normalised, minus a bare "dc"."""
        tokens = {
            normalise(part)
            for part in re.split(r"[,;/]", self.disambiguation.lower())
            if normalise(part)
        }
        tokens.discard("dc")
        return frozenset(tokens)


@dataclass(frozen=True)
class Pick:
    """What the crosswalk will record for one ComicVine character."""

    gcd_id: int
    method: str
    confidence: float
    notes: str = ""


@dataclass(frozen=True)
class Pin:
    """One line of the owner's pen: this ComicVine character is that GCD row."""

    cv: int
    gcd: int
    note: str = ""


def publisher_keys(names: Iterable[str] | None) -> frozenset[str]:
    """Publisher names as a comparison key: `DC Comics` and `DC` agree.

    `normalise_publisher` drops the trailing corporate designators, which is the
    difference between ComicVine's `Marvel Comics` and GCD's `Marvel` — the two sides
    never spell a publisher the same way.
    """
    return frozenset(
        normalise_publisher(name) for name in (names or ()) if name and name.strip()
    )


def gcd_publishers(conn: psycopg.Connection) -> dict[int, frozenset[str]]:
    """The publishers each GCD character's story credits come from, keyed by its id."""
    with conn.cursor() as cur:
        cur.execute(PUBLISHERS_SQL)
        rows = cur.fetchall()
    index: dict[int, set[str]] = defaultdict(set)
    for character_id, name in rows:
        if name:
            index[int(character_id)].add(name)
    return {gcd_id: publisher_keys(names) for gcd_id, names in index.items()}


def cv_publishers(conn: psycopg.Connection) -> dict[int, frozenset[str]]:
    """The publishers of the volumes each ComicVine character appears in."""
    with conn.cursor() as cur:
        cur.execute(CV_PUBLISHERS_SQL)
        rows = cur.fetchall()
    index: dict[int, set[str]] = defaultdict(set)
    for cv_character_id, name in rows:
        if name:
            index[int(cv_character_id)].add(name)
    return {cv_id: publisher_keys(names) for cv_id, names in index.items()}


def score_candidate(
    candidate: Candidate,
    real_name: str,
    by_gcd: dict[int, Candidate],
    links: list[tuple[int, int, int]],
    *,
    cv_publishers: frozenset[str] | None = None,
    candidate_publishers: frozenset[str] | None = None,
) -> tuple[float, list[str]]:
    """How well one candidate answers ComicVine's row, and why.

    Three pieces of evidence, and only the first needs ComicVine to know anything:

    - the candidate's disambiguation *names* ComicVine's `real_name` — the row filed
      "Clark Kent / Kal-El" is the one a real_name of "Clark Kent" means;
    - a same-person relation ties the candidate to a row carrying that name, which is
      evidence even when the disambiguation does not repeat it;
    - and a demotion when GCD files the candidate as somebody else's alias, or as an
      identity somebody else also holds. That is the defect this milestone fixes: a
      row that is only ever another man's persona is the wrong row to pick;
    - and a second demotion (D134) when the candidate's own series come from another
      publisher than ComicVine's character appears under. Two people can share a name
      and belong to two publishers, and no name rule settles that. These two arguments
      are only passed when the publisher can tell candidates apart — see `choose`.
    """
    score = 0.0
    why: list[str] = []
    wanted = normalise(real_name)
    if wanted and wanted in candidate.identities:
        score += BONUS_REAL_NAME
        why.append(f"names real_name {real_name!r}")
    mine = candidate.gcd_id
    for relation_type, source, target in links:
        other = target if source == mine else source if target == mine else None
        if other is None:
            continue
        neighbour = by_gcd.get(other)
        if neighbour is None:
            continue
        if (
            wanted
            and relation_type in RELATION_SAME_PERSON
            and normalise(neighbour.name) == wanted
        ):
            score += BONUS_RELATION
            why.append(f"relations tie it to {neighbour.name!r}")
        # `alias of` is *not* a demotion: the neighbour is the same man under the name
        # he answers to ("Superman | Clark Kent / Kal-El" is an alias of "Clark Kent |
        # Superman / Superboy"), so it is evidence for the real-name test above and
        # nothing else. What demotes a candidate is the other kind of link — another
        # person holding the same identity (`identity also held by`, Iron Man worn by
        # Tony Stark and by Jim Rhodes) or another version of one (`younger version
        # of`). There the row is a mantle or an age, not the name ComicVine means.
        if (
            relation_type in RELATION_OTHER_PERSON
            and not candidate.identities
            and neighbour.identities
        ):
            score += DEMOTION
            why.append(f"only a mantle: GCD names {neighbour.name!r} behind this identity")
    ours = cv_publishers or frozenset()
    theirs = candidate_publishers or frozenset()
    if ours and theirs and not (ours & theirs):
        score += DEMOTION_PUBLISHER
        why.append(f"published by {min(theirs)!r}, not by {min(ours)!r}")
    return score, why


def choose(
    name: str,
    real_name: str,
    candidates: list[Candidate],
    by_gcd: dict[int, Candidate],
    links: list[tuple[int, int, int]],
    *,
    cv_publishers: frozenset[str] | None = None,
    candidate_publishers: dict[int, frozenset[str]] | None = None,
) -> Pick:
    """The candidate ComicVine means: best evidence first, then English, then lowest id.

    The last two are the rule D75 replaced, kept as the tie-break so a name with no
    evidence either way still answers the way it always did — deterministically, and
    without inventing a preference the data does not support.

    D134's publisher signal is used only where it can *discriminate*: when at least one
    candidate's own series are published by the same publisher as ComicVine's character
    and at least one's are not. Then the outsiders are demoted and the same-publisher
    row wins. When no candidate matches, the signal says nothing — GCD's structured
    credits are dominated by foreign reprint publishers (`dargaud`, `editora abril`,
    `egmont ehapa`), so the right row often has no matching publisher at all and a rule
    that declined those would drop hundreds of correct pairs. A single candidate is
    never re-ranked or refused for its publisher.
    """
    ours = cv_publishers or frozenset()
    theirs = candidate_publishers or {}
    if len(candidates) == 1:
        return Pick(candidates[0].gcd_id, "exact", 0.95)
    matching = {
        candidate.gcd_id
        for candidate in candidates
        if ours and (theirs.get(candidate.gcd_id) or frozenset()) & ours
    }
    speaks = bool(ours) and 0 < len(matching) < len(candidates)
    ranked: list[tuple[float, bool, int, Candidate, list[str]]] = []
    for candidate in candidates:
        score, why = score_candidate(
            candidate,
            real_name,
            by_gcd,
            links,
            cv_publishers=ours if speaks else None,
            candidate_publishers=theirs.get(candidate.gcd_id) if speaks else None,
        )
        ranked.append(
            (score, candidate.language_id == 25, -candidate.gcd_id, candidate, why)
        )
    ranked.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    score, _, _, winner, why = ranked[0]
    # `exact` is the table's word for "the name is the name", not for "one row was
    # filed it": the confidence carries how good the pick is, and a pick nothing
    # argues about stays exactly as certain as it was before D75, so a rebuild that
    # decides nothing new writes the same rows it always did.
    confidence = round(max(0.5, min(0.95, 0.95 + score)), 3)
    method = "exact" if score >= 0 else "fuzzy"
    notes = "; ".join(why)
    if not notes:
        notes = (
            f"{len(candidates)} rows are filed {name!r}; nothing separates them "
            f"but language and id"
        )
    return Pick(winner.gcd_id, method, confidence, notes)


def load_pins(path: Path) -> list[Pin]:
    """Read db/character_crosswalk_overrides.yaml. A missing file is not an error."""
    if not path.exists():
        return []

    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unknown = set(raw) - {"crosswalk"}
    if unknown:
        raise ValueError(f"{path.name}: unknown sections {sorted(unknown)}")
    pins: list[Pin] = []
    for entry in raw.get("crosswalk") or []:
        if not isinstance(entry, dict) or "cv" not in entry or "gcd" not in entry:
            raise ValueError(f"{path.name}: every crosswalk entry needs cv and gcd")
        pins.append(
            Pin(
                cv=int(entry["cv"]),
                gcd=int(entry["gcd"]),
                note=str(entry.get("note", "")),
            )
        )
    return pins


def resolve_pin(
    pin: Pin, live: set[int], links: list[tuple[int, int, int]]
) -> tuple[int, str]:
    """The row to write, and a note saying so when the pinned row is gone.

    A pin names the row a reader can check — comics.org's own id. If that row has no
    `canonical_character` entry (gcd 20, the 1938 Clark Kent, carries no story credit
    in the 2026-11-15 dump, so it has no row), the pin follows the dump's own
    `republished as` links to the live row the chain ends at. The note records both
    ids, because the stored number is then not the one the reader sees on GCD.
    """
    if pin.gcd in live:
        return pin.gcd, pin.note
    seen: set[int] = {pin.gcd}
    frontier = [pin.gcd]
    while frontier:
        current = frontier.pop(0)
        for relation_type, source, target in links:
            if relation_type != 1:
                continue
            other = target if source == current else source if target == current else None
            if other is None or other in seen:
                continue
            if other in live:
                return other, (
                    f"{pin.note} (gcd {pin.gcd} has no live row in this dump; "
                    f"pinned to its live republished-as row {other})"
                ).strip()
            seen.add(other)
            frontier.append(other)
    return pin.gcd, pin.note


def write_pin(cur: psycopg.Cursor, cv_id: int, target: int, note: str) -> None:
    """One owner's pin, written as `manual` — the shape every writer of this table uses.

    `build_character_crosswalk` applies the file's pins after the derived pass, and the
    correction scripts (D126's, D134's) apply one by hand; both go through this, so a
    file entry and a hand-written row cannot be two dialects of the same claim.
    """
    cur.execute(
        """
        insert into character_crosswalk
            (cv_character_id, gcd_character_id, method, confidence, notes)
        values (%s, %s, 'manual', 1.000, %s)
        on conflict (cv_character_id) do update set
            gcd_character_id = excluded.gcd_character_id,
            method = 'manual',
            confidence = 1.000,
            notes = excluded.notes,
            orphaned_at = null
        """,
        (cv_id, target, note),
    )


def build_character_crosswalk(
    conn: psycopg.Connection, overrides: Path | None = None
) -> dict[str, int]:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("select count(*) from character_crosswalk")
        before = cur.fetchone()[0]

        # A crosswalk row whose GCD target vanished is marked, not deleted.
        cur.execute(
            """
            update character_crosswalk x set orphaned_at = now()
            where x.orphaned_at is null
              and not exists (
                  select 1 from canonical_character cc
                  where cc.gcd_character_id = x.gcd_character_id
              )
            """
        )
        orphaned = cur.rowcount

        # ... and unmarked if a rebuild brings the target back.
        cur.execute(
            """
            update character_crosswalk x set orphaned_at = null
            where x.orphaned_at is not null
              and exists (
                  select 1 from canonical_character cc
                  where cc.gcd_character_id = x.gcd_character_id
              )
            """
        )
        restored = cur.rowcount

        cur.execute(CANDIDATES_SQL)
        by_gcd: dict[int, Candidate] = {}
        by_name: dict[str, list[Candidate]] = defaultdict(list)
        for gcd_id, name, disambiguation, language_id in cur.fetchall():
            candidate = Candidate(gcd_id, name, disambiguation, language_id)
            by_gcd[gcd_id] = candidate
            key = normalise(name)
            if key:
                by_name[key].append(candidate)
        for bucket in by_name.values():
            bucket.sort(key=lambda candidate: candidate.gcd_id)

        cur.execute(ALIASES_SQL)
        by_alias: dict[str, list[int]] = defaultdict(list)
        for alias, gcd_id in cur.fetchall():
            key = normalise(alias)
            if key:
                by_alias[key].append(gcd_id)

        cur.execute(
            RELATIONS_SQL, (sorted(RELATION_SAME_PERSON | RELATION_OTHER_PERSON),)
        )
        links = [(row[0], row[1], row[2]) for row in cur.fetchall()]

        # D134: the publisher signal, both sides. Read once per run, and only used by
        # `choose` where it can tell two same-named candidates apart.
        by_cv_publisher = cv_publishers(conn)
        candidate_publishers = gcd_publishers(conn)

        cur.execute(CV_CHARACTERS_SQL)
        cv_rows = cur.fetchall()

        picks: list[tuple[int, int, str, float, str]] = []
        for cv_id, name, real_name in cv_rows:
            key = normalise(name)
            bucket = by_name.get(key, [])
            if bucket:
                pick = choose(
                    name,
                    real_name,
                    bucket,
                    by_gcd,
                    links,
                    cv_publishers=by_cv_publisher.get(cv_id),
                    candidate_publishers=candidate_publishers,
                )
            else:
                aliased = [
                    by_gcd[gcd_id] for gcd_id in by_alias.get(key, []) if gcd_id in by_gcd
                ]
                if aliased:
                    pick = Pick(
                        aliased[0].gcd_id,
                        "fuzzy",
                        0.85,
                        f"matched a GCD alias of {name!r}",
                    )
                else:
                    named = by_name.get(normalise(real_name), [])
                    if not named:
                        continue
                    pick = Pick(
                        named[0].gcd_id,
                        "fuzzy",
                        0.85,
                        f"matched real_name {real_name!r}",
                    )
            picks.append((cv_id, pick.gcd_id, pick.method, pick.confidence, pick.notes))

        cur.execute("drop table if exists _crosswalk_picks")
        cur.execute(
            """
            create temporary table _crosswalk_picks (
                cv_character_id bigint primary key,
                gcd_character_id bigint not null,
                method text not null,
                confidence numeric(4, 3) not null,
                notes text not null
            )
            """
        )
        with cur.copy(
            "copy _crosswalk_picks (cv_character_id, gcd_character_id, method, "
            "confidence, notes) from stdin"
        ) as copy:
            for row in picks:
                copy.write_row(row)

        cur.execute(
            """
            insert into character_crosswalk
                (cv_character_id, gcd_character_id, method, confidence, notes)
            select cv_character_id, gcd_character_id, method, confidence, notes
            from _crosswalk_picks
            on conflict (cv_character_id) do update set
                gcd_character_id = excluded.gcd_character_id,
                method = excluded.method,
                confidence = excluded.confidence,
                notes = excluded.notes,
                orphaned_at = null
            where character_crosswalk.method <> 'manual'
            """
        )
        cur.execute("drop table _crosswalk_picks")

        # D75: the owner's pen, applied last. The `method <> 'manual'` guard above is
        # what keeps a later run from taking the pin back.
        cur.execute(LIVE_CHARACTERS_SQL)
        live = {row[0] for row in cur.fetchall()}
        pinned = 0
        for pin in load_pins(overrides or DEFAULT_OVERRIDES):
            target, note = resolve_pin(pin, live, links)
            if target not in live:
                continue
            write_pin(cur, pin.cv, target, note)
            pinned += 1

        cur.execute("select count(*) from character_crosswalk")
        after = cur.fetchone()[0]
        cur.execute("select count(*) from character_crosswalk where orphaned_at is null")
        live_rows = cur.fetchone()[0]
        cur.execute("select count(*) from character_crosswalk where orphaned_at is not null")
        orphans = cur.fetchone()[0]

    return {
        "crosswalk_inserted": after - before,
        "crosswalk_orphaned": orphaned,
        "crosswalk_restored": restored,
        "crosswalk_live": live_rows,
        "crosswalk_orphaned_total": orphans,
        "crosswalk_pinned": pinned,
    }


#: The projection's read: one row per (person, issue) the credits actually earn.
#:
#: `{scope}` is empty for the whole-library merge and `and x.cv_issue_id = %(cv_issue_id)s`
#: for one fetched page (D94). One definition, two readers, so a page's projection
#: cannot drift from the full pass that follows it.
CREDITED_SQL = """
select distinct coalesce(m.id, o.id) as canonical_character_id, ci.gcd_issue_id
from cv.issue_character x
join canonical_issue ci on ci.cv_issue_id = x.cv_issue_id
join issue_crosswalk iw
  on iw.cv_issue_id = x.cv_issue_id and iw.orphaned_at is null
left join character_crosswalk cw
  on cw.cv_character_id = x.cv_character_id and cw.orphaned_at is null
left join canonical_character m on m.gcd_character_id = cw.gcd_character_id
left join canonical_character o on o.cv_character_id = x.cv_character_id
where ci.gcd_issue_id is not null
  and coalesce(m.id, o.id) is not null
  {scope}
  -- D68b: ComicVine's cast is written beside GCD's text, not instead of it — the
  -- owner's decision on D68's question, and the reason Batman #428 shows the Joker
  -- again. The old guard refused the whole issue when any GCD row existed.
  --
  -- What is still refused is a *pair*: a person GCD already credits on this issue is
  -- not written a second time from ComicVine, so `character_issue` keeps one row per
  -- (person, issue) — which is what keeps `v_character_issue`'s label honest (it says
  -- `comicvine` when *any* row of the pair is ComicVine's) and what keeps a character's
  -- appearance count from counting the same comic twice.
  and not exists (
      select 1 from character_issue g
      where g.gcd_issue_id = ci.gcd_issue_id
        and g.canonical_character_id = coalesce(m.id, o.id)
        and g.source = 'gcd'
  )
"""


def cv_links(path: Path | None = None) -> dict[int, int]:
    """D122: `gcd_character_id -> cv_character_id`, as the owner's file pins it.

    The crosswalk cannot carry this answer: a pair there also decides whose credits
    those are, so pinning (9052, 5875) would move 9052's own 31 credits onto the
    Kathy Kane row. The overrides file can, because nothing reads it for credits.
    """
    overrides = character_merge.load_overrides(
        CHARACTER_OVERRIDES if path is None else path
    )
    return {gcd: cv for gcd, cv, _ in overrides.cv_link}


def merge_character_credits(
    conn: psycopg.Connection, overrides: Path | None = None
) -> dict[str, int]:
    links = cv_links(overrides)
    gcds = list(links)
    cvs = [links[gcd] for gcd in gcds]
    with conn.transaction(), conn.cursor() as cur:
        # D122: the owner's pins go on first, so the two derivation steps below have
        # something to respect. A pin is skipped where another row already holds that
        # ComicVine id — `cv_character_id` is unique and this pass may not move a
        # credit off a person to satisfy an override.
        cur.execute(
            """
            update canonical_character cc
            set cv_character_id = link.cv, updated_at = now()
            from unnest(%s::bigint[], %s::bigint[]) as link(gcd, cv)
            where cc.gcd_character_id = link.gcd
              and cc.cv_character_id is distinct from link.cv
              and not exists (
                  select 1 from canonical_character other
                  where other.cv_character_id = link.cv
                    and other.id <> cc.id
              )
            """,
            (gcds, cvs),
        )
        pinned = cur.rowcount

        # A cv_character_id on a GCD row is only true while the crosswalk says so —
        # unless the owner pinned it, which is the one exception to "derived".
        cur.execute(
            """
            update canonical_character cc set cv_character_id = null
            where cc.cv_character_id is not null
              and cc.gcd_character_id is not null
              and not exists (
                  select 1 from character_crosswalk cw
                  where cw.cv_character_id = cc.cv_character_id
                    and cw.gcd_character_id = cc.gcd_character_id
                    and cw.orphaned_at is null
              )
              and not exists (
                  select 1 from unnest(%s::bigint[], %s::bigint[]) as link(gcd, cv)
                  where link.gcd = cc.gcd_character_id
                    and link.cv = cc.cv_character_id
              )
            """,
            (gcds, cvs),
        )

        # Link a GCD row to its ComicVine character when exactly one claims it. A row
        # the owner pinned is not re-picked: the pin wins over `min(cv)`.
        cur.execute(
            """
            update canonical_character cc
            set cv_character_id = pick.cv_character_id, updated_at = now()
            from (
                select cw.gcd_character_id, min(cw.cv_character_id) as cv_character_id
                from character_crosswalk cw
                where cw.orphaned_at is null
                group by cw.gcd_character_id
                having count(*) = 1
            ) pick
            where pick.gcd_character_id = cc.gcd_character_id
              and cc.cv_character_id is distinct from pick.cv_character_id
              and not exists (
                  select 1 from canonical_character other
                  where other.cv_character_id = pick.cv_character_id
                    and other.id <> cc.id
              )
              and not exists (
                  select 1 from unnest(%s::bigint[]) as link(gcd)
                  where link.gcd = cc.gcd_character_id
              )
            """,
            (gcds,),
        )

        # A credited ComicVine character with no GCD match gets its own row — but
        # only if a credit will actually survive. Since D68 a shelf issue's cast is
        # its own story text, so a ComicVine character credited only there has no
        # appearance left; creating the row anyway made every run insert ~630 and the
        # prune below delete them again, moving canonical ids each time.
        cur.execute(
            """
            insert into canonical_character (gcd_character_id, cv_character_id, name)
            select null, cv.cv_character_id, cv.name
            from cv.character cv
            where cv.name <> ''
              and exists (
                  select 1 from cv.issue_character x
                  where x.cv_character_id = cv.cv_character_id
                    and exists (
                        select 1 from canonical_issue ci
                        where ci.cv_issue_id = x.cv_issue_id
                          and ci.gcd_issue_id is not null
                    )
              )
              and not exists (
                  select 1 from character_crosswalk cw
                  where cw.cv_character_id = cv.cv_character_id
                    and cw.orphaned_at is null
              )
              and not exists (
                  select 1 from canonical_character cc
                  where cc.cv_character_id = cv.cv_character_id
              )
            """
        )
        created = cur.rowcount

        cur.execute(
            """
            update canonical_character cc
            set name = cv.name, updated_at = now()
            from cv.character cv
            where cc.cv_character_id = cv.cv_character_id
              and cc.gcd_character_id is null
              and cc.name is distinct from cv.name
            """
        )

        cur.execute("select count(*) from character_issue where source = 'comicvine'")
        rows_before = cur.fetchone()[0]

        cur.execute("drop table if exists _cv_character_merge")
        cur.execute(
            "create temporary table _cv_character_merge as "
            + CREDITED_SQL.format(scope="")
        )

        cur.execute(
            """
            delete from character_issue chi
            where chi.source = 'comicvine'
              and not exists (
                  select 1 from _cv_character_merge m
                  where m.canonical_character_id = chi.canonical_character_id
                    and m.gcd_issue_id = chi.gcd_issue_id
              )
            """
        )
        cleared = cur.rowcount

        cur.execute(
            """
            insert into character_issue
                (canonical_character_id, gcd_issue_id, source, story_count)
            select m.canonical_character_id, m.gcd_issue_id, 'comicvine', null
            from _cv_character_merge m
            on conflict do nothing
            """
        )
        inserted = cur.rowcount

        cur.execute("select count(*) from character_issue where source = 'comicvine'")
        rows_after = cur.fetchone()[0]

        # ComicVine-only rows that lost every appearance are no longer derived.
        cur.execute(
            """
            delete from canonical_character cc
            where cc.gcd_character_id is null
              and cc.cv_character_id is not null
              and not exists (
                  select 1 from character_issue chi
                  where chi.canonical_character_id = cc.id
              )
            """
        )
        removed = cur.rowcount

        cur.execute("drop table _cv_character_merge")

    return {
        "comicvine_rows_inserted": inserted,
        "comicvine_rows_cleared": cleared,
        "comicvine_rows": rows_after,
        "comicvine_rows_before": rows_before,
        "characters_created": created,
        "characters_removed": removed,
        "cv_links_applied": pinned,
    }


def merge_issue_credits(conn: psycopg.Connection, cv_issue_id: int) -> dict[str, int]:
    """D94: one fetched issue's ComicVine cast, projected into `character_issue`.

    The page reads `v_character_issue`, and nothing wrote the ComicVine half of it when
    a page arrived — so a fetched cast sat in `cv.issue_character` and the issue
    printed nothing from it until somebody ran a whole-library merge by hand. This is
    that merge's own read (`CREDITED_SQL`, scoped to the one issue) run inside the
    transaction that stored the page: D86's pattern for the editions projection, and
    the reason a fetch is now worth what it costs.

    A projection, not a fetch: no ComicVine call, no key, no `cv.request_log` row. It
    writes one row per person with `source = 'comicvine'` and refuses the pair a GCD row
    already credits, so the label stays GCD's and the count never doubles. Idempotent
    twice over — the delete is scoped to this issue's ComicVine rows and the insert
    conflicts with nothing on a second run.
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "select gcd_issue_id from issue_crosswalk "
            "where cv_issue_id = %s and orphaned_at is null",
            (cv_issue_id,),
        )
        found = cur.fetchone()
        if found is None:
            # Not on the shelf: `character_issue` keys on the GCD issue, and there is
            # nothing to key on until the volume is paired. The page shows such an
            # issue's cast by a different route, if it shows it at all.
            return {"comicvine_rows_inserted": 0, "comicvine_rows_cleared": 0}
        gcd_issue_id = found[0]

        # What this does *not* do is create a person. The whole-library merge invents a
        # `canonical_character` row for a ComicVine character that matched nothing, but
        # it runs the crosswalk immediately before it — so a character that *can* be
        # paired has been. Here there is no such guarantee, and an early CV-only row is
        # not harmless: `merge_character_credits`'s linking step refuses to attach a GCD
        # row to a ComicVine id another row already holds, so a row invented at fetch
        # time could block its own pairing for good. A cast member the index cannot yet
        # name is therefore left for the next full merge to name, and the page shows the
        # ones it can — which is every person the owner's issue already knows.
        # D97: who this issue credits *now*, before the projection changes it. The
        # counts are per character, so the recount has to name both sides of the diff
        # below: a cleared row takes an appearance away, an inserted one adds it, and
        # neither set contains the other.
        credited_before = set(character_stats.characters_on(conn, [gcd_issue_id]))
        cur.execute("drop table if exists _cv_issue_merge")
        cur.execute(
            "create temporary table _cv_issue_merge as "
            + CREDITED_SQL.format(scope="and x.cv_issue_id = %(cv_issue_id)s"),
            {"cv_issue_id": cv_issue_id},
        )

        cur.execute(
            """
            delete from character_issue chi
            where chi.source = 'comicvine'
              and chi.gcd_issue_id = %s
              and not exists (
                  select 1 from _cv_issue_merge m
                  where m.canonical_character_id = chi.canonical_character_id
                    and m.gcd_issue_id = chi.gcd_issue_id
              )
            """,
            (gcd_issue_id,),
        )
        cleared = cur.rowcount

        cur.execute(
            """
            insert into character_issue
                (canonical_character_id, gcd_issue_id, source, story_count)
            select m.canonical_character_id, m.gcd_issue_id, 'comicvine', null
            from _cv_issue_merge m
            on conflict do nothing
            """
        )
        inserted = cur.rowcount
        cur.execute("drop table _cv_issue_merge")

        # D97: the projection changed what this issue contributes to the view, and a
        # character's counts are counts of that view. Recount everyone it touched, in
        # the same transaction as the rows — a fetched cast used to land with no
        # recount, so an already-read issue's cast appeared on the page while the
        # counts still said nobody had read it. A second run changes nothing and pays
        # nothing.
        if inserted or cleared:
            touched = credited_before | set(
                character_stats.characters_on(conn, [gcd_issue_id])
            )
            character_stats.refresh_characters(conn, touched)

    return {
        "comicvine_rows_inserted": inserted,
        "comicvine_rows_cleared": cleared,
    }


def sync_comicvine_characters(conn: psycopg.Connection) -> dict[str, int]:
    """Fold ComicVine's characters and credits into the canonical tables.

    D56: this creates, renames and deletes `canonical_character` rows and rewrites
    their appearances, which is exactly what `character_stats` (D53) counts — so the
    counts are rebuilt when the pass moved anything. A run that changed nothing pays
    nothing.
    """
    crosswalk = build_character_crosswalk(conn)
    credits = merge_character_credits(conn)
    moved = bool(
        crosswalk.get("crosswalk_inserted")
        or crosswalk.get("crosswalk_orphaned")
        or crosswalk.get("crosswalk_restored")
        or credits.get("characters_created")
        or credits.get("characters_removed")
        or credits.get("comicvine_rows_inserted")
        or credits.get("comicvine_rows_cleared")
    )
    if moved:
        character_stats.recompute(conn, dry_run=False, measure=False)
    return {**crosswalk, **credits}
