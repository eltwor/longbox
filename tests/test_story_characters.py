"""D68 done-check: GCD's story text, parsed and resolved, with no database."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest


from longbox import story_characters as sc

BATMAN_428 = (
    "Ayatollah Khomeini of Iran (cameo, unnamed); "
    "Bahrām (named Abdul by Joker) (villain)"
)


@pytest.fixture()
def db() -> Iterator[psycopg.Connection]:
    """The copy. The D110 fixture writes one column and puts it back."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set")
    with psycopg.connect(url) as conn:
        yield conn


def test_batman_428s_story_text_is_two_people() -> None:
    entries = sc.parse_story(BATMAN_428)

    assert [entry.name for entry in entries] == [
        "Ayatollah Khomeini of Iran",
        "Bahrām",
    ]
    assert [entry.role for entry in entries] == ["cameo", "villain"]
    assert [entry.unnamed for entry in entries] == [True, False]
    assert entries[0].qualifiers == "cameo, unnamed"
    assert entries[1].qualifiers == "named Abdul by Joker, villain"
    # The role is a vocabulary, not free text: these are the words `character_issue`
    # stores and the page prints.
    assert {entry.role for entry in entries} <= set(sc.ROLE_RANK)


def test_a_semicolon_inside_brackets_does_not_split_a_name() -> None:
    entries = sc.parse_story("JLA [Justice League; America] (cameo); Batman [Bruce Wayne]")

    assert [entry.name for entry in entries] == [
        "JLA [Justice League; America]",
        "Batman [Bruce Wayne]",
    ]
    # The alter ego is tried first, because it is the more specific identity.
    assert entries[1].variants[0] == "Bruce Wayne"
    assert entries[1].variants[1] == "Batman"


def test_the_qualifiers_are_kept_but_only_the_role_is_a_role() -> None:
    (entry,) = sc.parse_story("Superman [Clark Kent] (flashback, death)")

    assert entry.name == "Superman [Clark Kent]"
    assert entry.qualifiers == "flashback, death"
    assert entry.role is None, "flashback and death are not roles"
    assert entry.unnamed is False


def test_a_name_resolves_through_a_title_or_a_place_suffix() -> None:
    lookup = sc.build_lookup(
        [
            (74945, "Ayatollah Khomeini"),
            (28224, "James Gordon"),
            (700, "Dick Grayson"),
        ]
    )

    # "of Iran" is dropped from the tail; "Commissioner" from the front.
    assert sc.resolve(sc.parse_story(BATMAN_428)[0], lookup) == 74945
    assert sc.resolve(sc.parse_story("Commissioner James Gordon")[0], lookup) == 28224
    # The bracket variant wins: "Robin [Dick Grayson]" is Dick Grayson, whoever
    # else carries the name "Robin".
    assert sc.resolve(sc.parse_story("Robin [Dick Grayson]")[0], lookup) == 700


def test_a_name_the_dump_cannot_name_resolves_to_nothing() -> None:
    lookup = sc.build_lookup([(74945, "Ayatollah Khomeini")])
    entry = sc.parse_story(BATMAN_428)[1]

    assert sc.normalise(entry.name) == "bahram", "accents are folded for comparison"
    assert sc.resolve(entry, lookup) is None, "Bahrām has no gcd_character row"


def test_the_accent_is_not_what_decides_it() -> None:
    # Filed without the macron, named with it: still the same person.
    lookup = sc.build_lookup([(31337, "Bahram")])

    assert sc.resolve(sc.parse_story(BATMAN_428)[1], lookup) == 31337


def test_only_story_content_is_the_cast() -> None:
    """D94: an allow-list of five GCD type names, not a blocklist of four ids."""
    assert sc.STORY_CONTENT_TYPES == (
        "cartoon",
        "comic story",
        "photo story",
        "recap",
        "text story",
    )
    for furniture in (
        "cover",
        "cover reprint (on interior page)",
        "letters page",
        "promo (ad from the publisher)",
        "in-house column",
        "advertisement",
        "(backcovers) *do not use* / *please fix*",
    ):
        assert furniture not in sc.STORY_CONTENT_TYPES, furniture


def test_an_empty_text_is_no_entries_not_a_placeholder() -> None:
    assert sc.parse_story("") == []
    assert sc.parse_story("   ") == []
    # A chunk that is only a qualifier names nobody and is dropped rather than
    # becoming a character called "".
    assert sc.parse_story("(cameo)") == []


def test_a_tribute_is_recognised_whatever_it_is_typed() -> None:
    """D110: the rule is the notes, case-insensitively, and it is one constant."""
    assert sc.TRIBUTE_PATTERN in sc.TRIBUTE_NOTES.pattern
    assert sc.tribute_story("Tribute to Neal Adams. Neal Adams dialogue quoted from")
    assert sc.tribute_story("A TRIBUTE to Joe Kubert")
    assert sc.tribute_story("In memory of; a tribute."), "the word mid-sentence counts"
    assert not sc.tribute_story("Promotional advertisement for the mini-series")
    assert not sc.tribute_story("")
    assert not sc.tribute_story(None)


def test_a_tribute_storys_cast_is_not_the_issues_cast(db: psycopg.Connection) -> None:
    """D110's fixture: mark one shelf story a tribute, and it leaves the projection."""
    with db.cursor() as cur:
        cur.execute(
            "select s.id, s.issue_id, coalesce(s.notes, '') "
            "from gcd.gcd_story s "
            "join gcd.gcd_story_type t on t.id = s.type_id "
            "where coalesce(s.deleted, 0) = 0 and t.name = 'comic story' "
            "  and coalesce(s.characters, '') <> '' "
            "  and coalesce(s.notes, '') !~* %s "
            "  and exists (select 1 from issue_crosswalk ic "
            "              where ic.gcd_issue_id = s.issue_id and ic.orphaned_at is null) "
            "  and exists (select 1 from gcd.gcd_story other "
            "              where other.issue_id = s.issue_id and other.id <> s.id "
            "                and coalesce(other.deleted, 0) = 0) "
            "order by s.id limit 1",
            (sc.TRIBUTE_PATTERN,),
        )
        story_id, issue_id, notes = cur.fetchone()
    before = {story.story_id for story in sc.read_stories(db)}
    assert story_id in before, "the chosen story is not in the projection to begin with"

    try:
        with db.cursor() as cur:
            cur.execute(
                "update gcd.gcd_story set notes = %s where id = %s",
                ("Tribute to somebody. The cast is everybody they ever drew.", story_id),
            )
        db.commit()
        after = {story.story_id: story for story in sc.read_stories(db)}
        assert story_id not in after, "a tribute story was read as the issue's cast"
        # Its siblings on the same issue are untouched: this excludes one story, not
        # an issue, and not a type.
        assert any(
            story.issue_id == issue_id for story in after.values()
        ), "the whole issue left the projection"
    finally:
        with db.cursor() as cur:
            cur.execute("update gcd.gcd_story set notes = %s where id = %s", (notes, story_id))
        db.commit()
        assert {story.story_id for story in sc.read_stories(db)} == before

def test_d143_a_text_pin_is_read_and_normalised(tmp_path: Path) -> None:
    """D143: `text:` maps a *word* to a row, and the file is written the way a reader writes it."""
    path = tmp_path / "character_overrides.yaml"
    path.write_text(
        "text:\n"
        "  - name: Artemis\n"
        "    id: gcd:6004\n"
        "    note: DC's Artemis, not the Marvel row.\n"
        '  - name: "Dc\'s Black Orchid."\n'
        "    id: gcd:33803\n",
        encoding="utf-8",
    )

    assert sc.text_pins(path) == {"artemis": 6004, "dc s black orchid": 33803}


def test_d143_a_text_pin_must_name_a_gcd_row(tmp_path: Path) -> None:
    """A `cv:` ref is an error, and so is an entry with no name."""
    path = tmp_path / "character_overrides.yaml"
    path.write_text("text:\n  - name: artemis\n    id: cv:2359\n", encoding="utf-8")
    with pytest.raises(ValueError, match="gcd"):
        sc.text_pins(path)

    path.write_text("text:\n  - id: gcd:6004\n", encoding="utf-8")
    with pytest.raises(ValueError, match="name"):
        sc.text_pins(path)


def test_d143_a_pinned_name_wins_over_the_lowest_id() -> None:
    """The tie-break is mechanical, and this is the only place the owner can overrule it."""
    rows = [(5465, "Artemis"), (6004, "Artemis")]
    entry = sc.parse_story("Artemis")[0]

    assert sc.resolve(entry, sc.build_lookup(rows)) == 5465
    assert sc.resolve(entry, sc.build_lookup(rows, {"artemis": 6004})) == 6004


def test_d143_a_pin_on_a_row_the_dump_lacks_is_skipped(db: psycopg.Connection) -> None:
    """Reported by name, not obeyed: the row has to exist for the word to mean anything."""
    pins = {"artemis": 6004, "nobody at all": 9_902_601_999}

    with db.cursor() as cur:
        proven, skipped = sc.proven_pins(cur, pins)

    assert proven == {"artemis": 6004}
    assert skipped == ["nobody at all"]


def test_d147_a_text_pin_covers_every_spelling_of_its_word() -> None:
    """The owner's two Joker chips: one word, two spellings, two rows, two answers."""

    rows = [
        (26109, "Joker"),
        (32472, "Joker"),
        (33298, "Joker"),
        (33298, "The Joker"),
        (61128, "The Joker"),
    ]
    pins = {"joker": 32472}

    bare = sc.build_lookup(rows)
    pinned = sc.build_lookup(rows, pins)
    # The two answers that were wrong, in the order the dump gives them.
    for spelling, lowest in (("Joker", 26109), ("The Joker", 33298), ("the Joker", 33298)):
        assert sc.resolve(sc.parse_story(spelling)[0], bare) == lowest, spelling
    # One pin, every spelling of the word: capitals, the article, the possessive.
    for spelling in ("Joker", "The Joker", "the Joker", "JOKER", "Joker's gang"):
        assert sc.resolve(sc.parse_story(spelling)[0], pinned) == 32472, spelling


def test_d147_the_rule_is_the_word_and_not_the_character() -> None:
    """A second word takes the same rule, and a word nobody pinned does not move."""

    rows = [
        (9001, "Penguin"),
        (9002, "Penguin"),
        (9002, "The Penguin"),
        (9003, "The Penguin"),
        (9004, "Riddler"),
        (9005, "Riddler"),
    ]
    pinned = sc.build_lookup(rows, {"penguin": 9003})

    assert sc.resolve(sc.parse_story("Penguin")[0], pinned) == 9003
    assert sc.resolve(sc.parse_story("The Penguin")[0], pinned) == 9003
    # Untouched: no pin, so the tie-break still answers, unchanged from the bare lookup.
    assert sc.resolve(sc.parse_story("Riddler")[0], pinned) == 9004
    assert sc.resolve(sc.parse_story("Riddler")[0], sc.build_lookup(rows)) == 9004
    # And the family is the word's, not the file's: the pin does not reach a longer name.
    assert sc.resolve(sc.parse_story("The Penguin's gang")[0], pinned) == 9003


def test_d147_volume_796s_cast_names_one_joker(db: psycopg.Connection) -> None:
    """The owner's page after the pin: one Joker row carries Batman (1940)'s text, and it is the row ComicVine's Joker is crosswalked to — gcd 32472 since D152's move."""

    with db.cursor() as cur:
        cur.execute(
            """
            select cc.gcd_character_id, count(distinct ch.gcd_issue_id) as issues
            from character_issue ch
            join canonical_character cc on cc.id = ch.canonical_character_id
            join canonical_issue ci on ci.gcd_issue_id = ch.gcd_issue_id
            join canonical_series cs on cs.id = ci.canonical_series_id
            where cs.cv_volume_id = 796
              and ch.source = 'gcd' and ch.basis = 'text'
              and cc.gcd_character_id = any(%s)
            group by 1 order by 1
            """,
            ([26109, 32472, 33298],),
        )
        rows = cur.fetchall()

    assert len(rows) == 1, f"the volume's story text still names {len(rows)} Joker rows: {rows}"
    gcd_id, issues = rows[0]
    assert gcd_id == 32472, f"the Joker row is gcd {gcd_id}, not the one ComicVine's 1702 names"
    assert issues > 50, f"the DC row carries only {issues} of the volume's issues"


def test_d152_the_pinned_row_is_the_dc_labelled_one() -> None:
    """D152's decision, stated as a fixture: the survivor is *not* the row holding the ComicVine name detail, and not the lowest id either."""

    rows = [
        (26109, "Joker"),  # "Joker | LEGO" — the lowest id
        (32472, "Joker"),  # "Joker | DC" — the owner's survivor
        (33298, "Joker"),  # "Joker | secret identity unknown, Batman villain"
        (33298, "The Joker"),  # the name detail that made it the second chip
        (61128, "The Joker"),  # an unrelated row with the same detail
    ]
    pinned = sc.build_lookup(rows, {"joker": 32472})

    assert sc.resolve(sc.parse_story("Joker")[0], pinned) == 32472
    assert sc.resolve(sc.parse_story("The Joker")[0], pinned) == 32472
    assert sc.resolve(sc.parse_story("the Joker (villain)")[0], pinned) == 32472
    # 33298 is still a row the dump holds and still answers its own spellings when nothing
    # pins the word: the move is the owner's decision, not a deletion.
    assert sc.resolve(sc.parse_story("The Joker")[0], sc.build_lookup(rows)) == 33298


def test_d173_the_word_wally_west_is_the_original_and_not_the_lower_id() -> None:
    """D173: two people were Wally West, and the tie-break picked the second one's row."""
    rows = [
        (6485, "Wallace West"),
        (6485, "Wally West"),
        (6488, "Wally West"),
        (6488, "Wallace West"),
        (73962, "Wally West"),  # the member row behind the same printed alias
    ]
    pins = {"wally west": 6488}

    bare = sc.build_lookup(rows)
    for spelling in ("Wally West", "Flash [Wally West]", "Kid Flash [Wally West]"):
        assert sc.resolve(sc.parse_story(spelling)[0], bare) == 6485, spelling

    pinned = sc.build_lookup(rows, pins)
    for spelling in ("Wally West", "Flash [Wally West]", "Kid Flash [Wally West]"):
        assert sc.resolve(sc.parse_story(spelling)[0], pinned) == 6488, spelling
    # The other Wally's own word does not move: he is the second Wally West, and his
    # spellings are still his.
    assert sc.resolve(sc.parse_story("Wallace West")[0], bare) == 6485
    assert sc.resolve(sc.parse_story("Wallace West")[0], pinned) == 6485
    assert sc.resolve(sc.parse_story("Kid Flash [Wallace West]")[0], pinned) == 6485


def test_d173_the_wally_text_is_on_the_originals_page_and_not_on_the_seconds(
    db: psycopg.Connection,
) -> None:
    """The split, on the copy: the word's story rows are all on the original's row."""
    with db.cursor() as cur:
        cur.execute(
            """
            select cc.gcd_character_id, count(distinct ci.gcd_issue_id) as issues
            from character_issue ci
            join canonical_character cc on cc.id = ci.canonical_character_id
            where ci.source = 'gcd' and ci.basis = 'text'
              and cc.gcd_character_id = any(%s)
              and exists (
                  select 1 from gcd.gcd_story s
                  where s.issue_id = ci.gcd_issue_id
                    and lower(coalesce(s.characters, '')) like '%%wally west%%'
                    and lower(coalesce(s.characters, '')) not like '%%wallace%%'
              )
            group by 1 order by 1
            """,
            ([6488, 6485],),
        )
        issues = dict(cur.fetchall())
    assert issues.get(6485, 0) == 0, (
        f"the second Wally West still holds {issues.get(6485)} of the word's issues"
    )
    assert issues.get(6488, 0) >= 50, (
        f"the original holds only {issues.get(6488)} of the word's issues"
    )

    with db.cursor() as cur:
        # The second Wally West is still there, still a page, still with its own ids.
        cur.execute(
            "select cc.id, cc.cv_character_id from canonical_character cc"
            " where cc.gcd_character_id = 6485",
        )
        wallace = cur.fetchone()
        assert wallace is not None, "the second Wally West lost his row"
        cur.execute(
            "select count(*) from character_issue where canonical_character_id = %s"
            " and source = 'comicvine'",
            (wallace[0],),
        )
        assert cur.fetchone()[0] > 0, "his own ComicVine credits moved"


def test_d176_the_split_personas_words_are_pinned_to_the_page_the_owner_named() -> None:
    """D176: five personas were filed twice, and the text resolved to the split row."""
    pins = sc.text_pins()
    assert pins["harvey dent"] == 1191
    assert pins["dinah lance"] == 32683
    assert pins["dinah laurel lance"] == 32683
    # `normalise` strips the apostrophe, so the key is the resolver's own.
    assert pins["koriand r"] == 6857
    assert pins["carter hall"] == 5981

    # (story text, the rows the dump files, the split row, the page)
    cases = (
        (
            "Two-Face [Harvey Dent]",
            [(30946, "Harvey Dent"), (5941, "Harvey Dent"), (1191, "Two-Face")],
            5941,
            1191,
        ),
        (
            "Harvey Dent",
            [(30946, "Harvey Dent"), (5941, "Harvey Dent"), (1191, "Two-Face")],
            5941,
            1191,
        ),
        (
            "Black Canary [Dinah Lance]",
            [(6688, "Dinah Lance"), (32683, "Dinah Laurel Lance")],
            6688,
            32683,
        ),
        (
            # The split row holds "Dinah Laurel Lance" as an alias detail, which is why
            # the second spelling landed there too.
            "Black Canary [Dinah Laurel Lance]",
            [(6688, "Dinah Laurel Lance"), (32683, "Dinah Laurel Lance")],
            6688,
            32683,
        ),
        (
            "Starfire [Koriand'r]",
            [(36265, "Koriand'r"), (6857, "Starfire")],
            36265,
            6857,
        ),
        (
            "Hawkman [Carter Hall]",
            [(7824, "Carter Hall"), (5981, "Katar Hol")],
            7824,
            5981,
        ),
    )
    for text, rows, split, page in cases:
        bare = sc.build_lookup(rows)
        assert sc.resolve(sc.parse_story(text)[0], bare) == split, text
        pinned = sc.build_lookup(rows, pins)
        assert sc.resolve(sc.parse_story(text)[0], pinned) == page, text

    # The page's own words do not move, and neither does the other person's: the Black
    # Canary page is Dinah Laurel Lance's, and "Black Canary" alone still answers the
    # row the bare text already answered.
    pinned = sc.build_lookup(
        [(30946, "Harvey Dent"), (5941, "Harvey Dent"), (1191, "Two-Face")], pins
    )
    assert sc.resolve(sc.parse_story("Two-Face")[0], pinned) == 1191
    pinned = sc.build_lookup([(6185, "Black Canary"), (6688, "Dinah Lance")], pins)
    assert sc.resolve(sc.parse_story("Black Canary")[0], pinned) == 6185


#: D187: Jason Todd's 52 #8 — the credit the owner asked about on 2026-11-29 — and an
#: issue whose stories carry a single content story, where a label would say nothing.
D187_JASON = "Jason Todd"
D187_ISSUE_52_8 = 15
D187_ISSUE_SINGLE_STORY = 3310  # Infinite Crisis #7: 287 names, one content story.
D187_PAGE = 33044654
D187_SERIES_52 = 16626
D187_STORY_52_8 = 479820
D187_STORY_TITLE_52_8 = "History of the DCU: Part 7"
#: The 52 group, story title per issue number: three issues carry one, two do not.
D187_52_TITLES = {
    "6": None,
    "8": D187_STORY_TITLE_52_8,
    "10": "History of the DCU: Part 9",
    "30": "Dark Knight Down",
    "50": None,
}


def test_d187_a_credit_carries_its_story_only_where_the_issue_has_several(
    db: psycopg.Connection,
) -> None:
    """D187: the label exists to disambiguate, so one-story issues say nothing."""
    from longbox.api.characters import character_volumes
    from longbox.api.issues import load_issue_detail

    detail = load_issue_detail(db, D187_ISSUE_52_8)
    assert detail is not None, "52 #8 is not in this database"
    jason = next(c for c in detail.characters if c.name == D187_JASON)
    assert jason.story_id == D187_STORY_52_8, jason
    assert jason.story_title == D187_STORY_TITLE_52_8, jason

    # Every GCD credit names one of the issue's two content stories, and nothing else.
    stories = {c.story_title for c in detail.characters if c.source == "gcd"}
    assert stories == {"Thief", D187_STORY_TITLE_52_8}, stories
    assert all(c.story_title is None for c in detail.characters if c.source == "comicvine")

    # One content story: the cast is obviously that story, so there is no label at all.
    single = load_issue_detail(db, D187_ISSUE_SINGLE_STORY)
    assert single is not None and len(single.characters) > 100, "the fixture issue changed"
    assert {c.story_title for c in single.characters} == {None}
    assert {c.story_id for c in single.characters} == {None}

    # The character page's own payload: the same rule, per chip in the 52 group.
    volumes = character_volumes(db, D187_PAGE, None, "all")
    group = next(g for g in volumes.groups if g.series_id == D187_SERIES_52)
    assert {i.number: i.story_title for i in group.issues} == D187_52_TITLES
    assert next(i for i in group.issues if i.number == "8").story_id == D187_STORY_52_8

    # And the two shapes that carry no heading: nineteen "Batman & Robin Eternal" issues
    # with one content story each, and a single issue whose one story is worth saying.
    quiet = next(g for g in volumes.groups if g.series_id == 92864)
    assert quiet.issue_count > 10 and all(i.story_title is None for i in quiet.issues)
    lone = next(g for g in volumes.groups if g.series_id == 4378)
    assert sum(1 for i in lone.issues if i.story_title) == 1


#: D207: the roster row on JLU #2 (gcd 2689421, story 4143855), verbatim from the copy's
#: projection — the blob pill the owner asked about on #/issues/3450.
D207_JLU2_ROSTER = (
    "Justice League [Blue Beetle [Jaime Reyes]; Superman [Clark Kent; Kal-El]; "
    "Wonder Woman [Diana of Themyscira]; Star Sapphire [Carol Ferris]; "
    "Doctor Occult [Richard Occult]; Martian Manhunter [J'onn J'onzz; John Jones]; "
    "Mary Marvel [Mary Bromfield]; Black Lightning [Jefferson Pierce]; "
    "Batman [Bruce Wayne]; Atom Smasher [Albert Rothstein]; The Atom [Ray Palmer]; "
    "The Atom [Ryan Choi]; Stargirl [Courtney Whitmore]; Red Tornado; "
    "Mister Terrific [Michael Holt]; Air Wave [Harold Jordan]]"
)


def test_d207_the_jlu_roster_splits_into_its_individual_members() -> None:
    """D207: one team row becomes one entry per member, not one blob pill."""
    members = sc.split_roster(D207_JLU2_ROSTER)

    assert members is not None
    assert [member.name for member in members] == [
        "Blue Beetle",
        "Superman",
        "Wonder Woman",
        "Star Sapphire",
        "Doctor Occult",
        "Martian Manhunter",
        "Mary Marvel",
        "Black Lightning",
        "Batman",
        "Atom Smasher",
        "The Atom",
        "The Atom",
        "Stargirl",
        "Red Tornado",
        "Mister Terrific",
        "Air Wave",
    ]
    assert members[0].variants == ("Jaime Reyes", "Blue Beetle")
    red_tornado = members[13]
    assert red_tornado.name == "Red Tornado"
    assert red_tornado.variants == ("Red Tornado",)
    # The two Atoms are one name with two alter egos — both kept, distinguished by variant.
    assert members[10].variants == ("Ray Palmer", "The Atom")
    assert members[11].variants == ("Ryan Choi", "The Atom")


def test_d207_a_single_bracket_is_an_alter_ego_not_a_roster() -> None:
    """D207: only a bracket holding two or more members is a roster."""
    assert sc.split_roster("Batman [Bruce Wayne]") is None
    assert sc.split_roster("Darkseid") is None
    assert sc.split_roster("Team [A; B") is None
    assert sc.split_roster("") is None
    # An alter-ego *list* is not a roster either: "Superman [Clark Kent; Kal-El]" is one
    # man with two identities — the inner text is all bare names, no member carries its
    # own bracket — so it stays one entry, as does "JLA [Justice League; America]".
    assert sc.split_roster("Superman [Clark Kent; Kal-El]") is None
    assert sc.split_roster("JLA [Justice League; America]") is None


#: D225: the roster row on Justice League of America (2007) #4 — the owner's blob pill on
#: #/issues/3898610 (gcd issue 301172, story 522875), verbatim from the live table. Not one
#: member carries an alter-ego bracket of its own, which is exactly what D207's guard read
#: as "this is an alter-ego list"; the ten names are ten different people.
D225_JLA_ROSTER = (
    "Justice League of America [Superman; Batman; Wonder Woman; Black Lightning; "
    "Hawkgirl; Red Tornado; Vixen; Black Canary; Green Lantern; Arsenal]"
)


def test_d225_a_bare_team_roster_splits_into_its_members() -> None:
    """D225: an all-bare roster is ten people, not one blob pill."""
    members = sc.split_roster(D225_JLA_ROSTER)

    assert members is not None
    assert [member.name for member in members] == [
        "Superman",
        "Batman",
        "Wonder Woman",
        "Black Lightning",
        "Hawkgirl",
        "Red Tornado",
        "Vixen",
        "Black Canary",
        "Green Lantern",
        "Arsenal",
    ]
    # Each member is its own name with no alter ego to print — the shape the row has.
    for member in members:
        assert member.variants == (member.name,)
    assert members[5].name == "Red Tornado"


def test_d225_a_bare_roster_from_the_shelf_splits_into_its_members() -> None:
    """D225: the shelf's own wording — six Metal Men, no brackets anywhere."""
    members = sc.split_roster("Metal Men [Platinum; Tin; Gold; Lead; Mercury; Iron]")

    assert members is not None
    assert [member.name for member in members] == [
        "Platinum",
        "Tin",
        "Gold",
        "Lead",
        "Mercury",
        "Iron",
    ]


def test_d225_an_alter_ego_list_stays_one_entry_at_any_length() -> None:
    """D225: GCD's alias words keep a list of one person's names whole.

    Two bare names are never a roster on their own ("Superman [Clark Kent; Kal-El]" is
    610 shelf rows of one man), and three or more need no alias word either — so the
    words are what separates the owner's team from the owner's alter egos.
    """
    for alter_egos in (
        "Superman [Clark Kent; Kal-El]",
        "Power Girl [Kara Zor-L; Karen Starr]",
        "Superman [also as Kal-El; Superboy; Clark Kent]",
        "Superman [Clark Kent; Kal-El; also as Superboy]",
        "Supergirl [4 versions; Kara Zor-El; Linda Danvers; Cir-El]",
        "The Joker [aka Henry Verne; aka I. Rekoj; aka Duke Micheal]",
        "Brainiac [Milton Fine; Vril Dox; disguised as Guardian]",
        "JLA [Justice League; America]",
    ):
        assert sc.split_roster(alter_egos) is None, alter_egos


def test_d225_a_bracketed_roster_splits_whatever_the_alias_words_say() -> None:
    """D225 leaves D207 byte-identical: a member with its own bracket is still a roster.

    The alias words only ever decide the all-bare case, so a roster that carries one of
    them beside a bracketed member still splits — synthetic, but that is the shape
    "Forever People [...]" and "Darkseid's Legion [...]" take on the shelf.
    """
    members = sc.split_roster(
        "Forever People [Big Bear [Bear]; also as Infinity Man]"
    )

    assert members is not None
    assert [member.name for member in members] == ["Big Bear", "also as Infinity Man"]


# --------------------------------------------------------------------------- #
# D226: the word "Hawkgirl" is Kendra Saunders, and a roster member that prints it
# --------------------------------------------------------------------------- #
#
# D207's roster resolver does not read the `text:` pins: it buckets
# `gcd.gcd_character.name` to `character_member` and keeps the highest confidence, most
# member rows when they tie — and `ROSTER_GCD_SQL` has no `ORDER BY`, so a word two
# people answer lands on whichever row the server returned first. Kendra Saunders and
# Shiera Sanders Hall are both filed "Hawkgirl". The test seeds the disagreement: two
# rows of one word are the bucket's answer, and the shelf's own story text names the
# other page — so the word decides, and it decides where it actually landed.

D226_WORD = "D226 Word"
D226_BUCKET_GCD = (994_226_101, 994_226_102)
D226_LOST_GCD = 994_226_103


def d226_seed(cur: psycopg.Cursor) -> dict[str, int]:
    """Two rows of one word on one page, and a third the bucket weighs least."""
    cur.execute(
        "insert into gcd.gcd_character (id, name, disambiguation, language_id)"
        " values (%s, %s, 'D226 Bucket', 25), (%s, %s, 'D226 Bucket', 25),"
        "        (%s, %s, 'D226 Word Page', 25)",
        (
            D226_BUCKET_GCD[0],
            D226_WORD,
            D226_BUCKET_GCD[1],
            D226_WORD,
            D226_LOST_GCD,
            D226_WORD,
        ),
    )
    pages: dict[str, int] = {}
    for key, gcd_id in (("bucket", D226_BUCKET_GCD[0]), ("lost", D226_LOST_GCD)):
        cur.execute(
            "insert into canonical_character (gcd_character_id, name, disambiguation)"
            " values (%s, %s, %s) returning id",
            (gcd_id, D226_WORD, "D226 Bucket" if key == "bucket" else "D226 Word Page"),
        )
        pages[key] = int(cur.fetchone()[0])
    for gcd_id, page in (
        (D226_BUCKET_GCD[0], "bucket"),
        (D226_BUCKET_GCD[1], "bucket"),
        # A member row of its own, so the word is filed on this page too — the bucket
        # has it as a candidate with one row, and answers with the other page's two.
        (D226_LOST_GCD, "lost"),
    ):
        cur.execute(
            "insert into character_member"
            " (gcd_character_id, canonical_id, method, confidence, notes)"
            " values (%s, %s, 'backfill', 1.000, 'D226 fixture')",
            (gcd_id, pages[page]),
        )
    return pages


def d226_story_rows(cur: psycopg.Cursor, page: int, rows: int) -> None:
    """`rows` story rows that print the word and resolved to `page`."""
    cur.execute("select id from gcd.gcd_issue order by id limit 1")
    issue = cur.fetchone()[0]
    for position in range(9_226_000, 9_226_000 + rows):
        cur.execute(
            "insert into issue_story_character"
            " (story_id, position, gcd_issue_id, story_type, story_title,"
            "  name, role, qualifiers, canonical_character_id)"
            " values (%s, %s, %s, 19, 'D226 fixture', %s, null, '', %s)",
            (9_226_100, position, issue, D226_WORD, page),
        )


def test_d226_a_roster_member_lands_where_the_word_landed(db: psycopg.Connection) -> None:
    """The bucket is a coin flip; the shelf's story text has already answered the word."""
    from longbox.api.issues import resolve_roster_canonicals

    with db.transaction(force_rollback=True), db.cursor() as cur:
        pages = d226_seed(cur)
        key = sc.normalise(D226_WORD)

        # Nothing has resolved the word yet: the bucket's answer stands, which is the
        # row with the most member rows.
        assert resolve_roster_canonicals(cur, {D226_WORD}) == {key: pages["bucket"]}

        # Two story rows printed it and resolved to the other page. That is where the
        # word landed, so that is where the member lands.
        d226_story_rows(cur, pages["lost"], rows=2)
        assert resolve_roster_canonicals(cur, {D226_WORD}) == {key: pages["lost"]}

        # A word nobody has printed keeps the bucket's answer rather than inventing one.
        cur.execute(
            "insert into gcd.gcd_character (id, name, disambiguation, language_id)"
            " values (%s, %s, 'D226 Bucket', 25)",
            (994_226_104, "D226 Unprinted"),
        )
        cur.execute(
            "insert into canonical_character (gcd_character_id, name)"
            " values (%s, %s) returning id",
            (994_226_104, "D226 Unprinted"),
        )
        unprinted = int(cur.fetchone()[0])
        cur.execute(
            "insert into character_member"
            " (gcd_character_id, canonical_id, method, confidence, notes)"
            " values (%s, %s, 'backfill', 1.000, 'D226 fixture')",
            (994_226_104, unprinted),
        )
        assert resolve_roster_canonicals(cur, {"D226 Unprinted"}) == {
            sc.normalise("D226 Unprinted"): unprinted
        }


# --------------------------------------------------------------------------- #
# D226e: a story-text name the owner rules is not a character writes no cast row
# --------------------------------------------------------------------------- #
#
# GCD issue 16128 is a historical story — Pocahontas, Buffalo Bill, Annie Oakley, George
# Washington, Betsy Ross — whose `characters` field also names the Virginia Company's
# Captain John Smith. There is no row in the dump for that man, and the word had resolved
# to something else's row since long before D226d, so the pill linked a DC android to a
# colonial captain. `text:` cannot say it (a pin names a row) and `never_index` cannot
# either (it takes a row away), so the verdict is a story-text suppression applied where
# the cast rows are written: the name writes no `issue_story_character` row and no pair.

D226E_CAST = (
    "Supergirl; Annie Oakley; Buffalo Bill; George Washington; Betsy Ross; "
    "Captain John Smith; Running Deer; Pocahontas; Superman"
)

#: The nine names of that issue's story, as the resolver answers them live: everything
#: has a row but `Running Deer`, and `Captain John Smith` answers the android's own
#: `John Smith` filing through `resolve`'s leading-word drop.
D226E_LOOKUP = [
    (4314, "Supergirl"),
    (32000, "Annie Oakley"),
    (21521, "Buffalo Bill"),
    (23844, "George Washington"),
    (13156, "Betsy Ross"),
    (19606, "John Smith"),
    (11172, "Pocahontas"),
    (6053, "Superman"),
]


def d226e_story(text: str = D226E_CAST) -> list[sc.Story]:
    return [
        sc.Story(
            story_id=127891,
            issue_id=16128,
            story_type=19,
            sequence_number=1,
            title="The Story of Pocahontas",
            entries=tuple(sc.parse_story(text)),
        )
    ]


def test_d226e_a_suppressed_name_writes_no_cast_row() -> None:
    """The word is not flagged: it is absent, from the table and from the pairs."""
    lookup = sc.build_lookup(D226E_LOOKUP)

    # What the resolver does with the word on its own: the leading-word drop reaches the
    # android's `John Smith` row, which is how the false appearance got in.
    (captain,) = sc.parse_story("Captain John Smith")
    assert sc.resolve(captain, lookup) == 19606

    display, pairs, unresolved, dropped = sc.cast_rows(
        d226e_story(), lookup, frozenset({"captain john smith"})
    )

    # No row for the name, and the word is reported rather than silently lost.
    assert [row[5] for row in display] == [
        "Supergirl",
        "Annie Oakley",
        "Buffalo Bill",
        "George Washington",
        "Betsy Ross",
        "Running Deer",
        "Pocahontas",
        "Superman",
    ]
    assert dropped == ["Captain John Smith"]
    # No pair either: nothing folds an appearance onto the android's page.
    assert 19606 not in {pair[0] for pair in pairs}
    assert len(pairs) == 7
    # `Running Deer` stays unlinked, as an unlinked name should: the rule is one word.
    assert unresolved == ["Running Deer"]


def test_d226e_the_rows_around_the_suppressed_name_keep_their_positions() -> None:
    """`position` is the index in the story's text, so only the one stored row is cleared."""
    lookup = sc.build_lookup(D226E_LOOKUP)

    display, _pairs, _unresolved, _dropped = sc.cast_rows(
        d226e_story(), lookup, frozenset({"captain john smith"})
    )

    # Betsy Ross is 4 and Running Deer 6 in the text; suppressing 5 must not renumber them.
    assert [(row[1], row[5]) for row in display] == [
        (0, "Supergirl"),
        (1, "Annie Oakley"),
        (2, "Buffalo Bill"),
        (3, "George Washington"),
        (4, "Betsy Ross"),
        (6, "Running Deer"),
        (7, "Pocahontas"),
        (8, "Superman"),
    ]


def test_d226e_an_unsuppressed_name_still_writes_its_row() -> None:
    """Every other cast name keeps printing exactly as it does today."""
    lookup = sc.build_lookup(D226E_LOOKUP)

    display, pairs, unresolved, dropped = sc.cast_rows(d226e_story(), lookup)

    assert dropped == []
    assert "Captain John Smith" in {row[5] for row in display}
    assert 19606 in {pair[0] for pair in pairs}
    assert len(display) == 9
    assert unresolved == ["Running Deer"]


def test_d226e_the_rule_is_the_whole_name_and_never_a_substring() -> None:
    """`John Smith` and `Red Tornado` are different words and keep their rows."""
    lookup = sc.build_lookup(D226E_LOOKUP + [(36274, "Red Tornado")])
    story = d226e_story("Red Tornado; John Smith; Captain John Smith")

    display, _pairs, _unresolved, dropped = sc.cast_rows(
        story, lookup, frozenset({"captain john smith"})
    )

    assert dropped == ["Captain John Smith"]
    assert [row[5] for row in display] == ["Red Tornado", "John Smith"]
    assert [row[8] for row in display] == [36274, 19606]


def test_d226e_the_suppressed_name_is_read_from_the_owners_file(tmp_path: Path) -> None:
    """Read through `character_merge`'s loader, normalised, and named the way a reader writes it."""
    path = tmp_path / "character_overrides.yaml"
    path.write_text(
        "suppress_text:\n"
        "  - name: Captain John Smith\n"
        "    note: the Virginia Company's captain, not a character.\n"
        '  - name: "Nyarlathotep!"\n',
        encoding="utf-8",
    )

    assert sc.suppressed_names(path) == frozenset(
        {"captain john smith", "nyarlathotep"}
    )


def test_d226e_a_suppression_must_carry_a_name_that_survives_normalising(
    tmp_path: Path,
) -> None:
    """An entry that matches nothing is an error, not a silent no-op."""
    path = tmp_path / "character_overrides.yaml"

    path.write_text("suppress_text:\n  - note: no name\n", encoding="utf-8")
    with pytest.raises(ValueError, match="name"):
        sc.suppressed_names(path)

    path.write_text('suppress_text:\n  - name: "!!!"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="normalises to nothing"):
        sc.suppressed_names(path)


def test_d226e_the_shipped_file_suppresses_the_captains_name_and_nothing_else() -> None:
    """The owner's entry, and the two words it must not touch."""
    names = sc.suppressed_names()

    assert "captain john smith" in names
    assert "john smith" not in names
    assert "red tornado" not in names
    # A substring rule would have taken these with it: `captain john smith` contains both
    # `captain john` and `john smith`, and neither is suppressed.
    assert sc.normalise("Captain John Smith") == "captain john smith"
    assert sc.normalise("Captain John Smith Jr") != "captain john smith"
