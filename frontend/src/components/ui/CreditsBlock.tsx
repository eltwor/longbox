import { EntityLink, type LinkTo } from "./EntityLink";
import { label } from "./kit";

/** One person's line: a name and the roles they held on this issue. */
export type Credit = {
  name: string;
  /** "writer", "penciler, inker, cover" — shown after a middle dot, in dim. */
  roles?: string;
  /**
   * D95: where this person's page is, when the index knows them. A name is a link
   * (DESIGN.md pattern 7); a person the index cannot name stays text rather than
   * becoming a link that opens nothing.
   */
  link?: LinkTo;
};

/**
 * DESIGN.md pattern 7: credits, never a table.
 *
 * Two columns from `sm`, one below. Role headings are the Uppercase label role,
 * not table headers, because a role column cannot hold a person who wrote and
 * inked the same issue.
 */
export function CreditsBlock({
  groups,
  emptyCopy = "No credits recorded for this issue.",
}: {
  groups: { role: string; people: Credit[] }[];
  emptyCopy?: string;
}) {
  const shown = groups.filter((group) => group.people.length > 0);

  return (
    <div data-component="CreditsBlock">
      {shown.length === 0 ? (
        <p className="text-sm text-muted">{emptyCopy}</p>
      ) : (
        <div className="mt-5 grid grid-cols-1 gap-x-8 gap-y-4 text-sm sm:grid-cols-2">
          {shown.map((group) => (
            <div key={group.role}>
              <h2 className={label}>{group.role}</h2>
              <ul className="mt-1 space-y-1 text-body">
                {group.people.map((person) => (
                  <li key={`${group.role}:${person.name}`}>
                    {person.link ? (
                      <EntityLink
                        link={person.link}
                        className="transition-colors hover:text-accent"
                      >
                        {person.name}
                      </EntityLink>
                    ) : (
                      <span>{person.name}</span>
                    )}
                    {person.roles ? <span className="text-dim"> · {person.roles}</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
