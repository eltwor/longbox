import { renderToStaticMarkup } from "react-dom/server";

import { VolumeGroupRow } from "./src/components/ui/VolumeGroupRow";

/**
 * A cover and its absence, in the pattern that owns them.
 *
 * The old `Cover` cell lived in the Library's issue table, which D3 removed:
 * issue browsing moved to the volume page, and the initials box is now pattern 1's
 * (a volume group row) and pattern 11's (a portrait card). The behaviour the test
 * checks is unchanged — a missing cover draws initials, a present one draws the
 * image — so the fixture follows the component rather than the page.
 */
const row = (cover: string | null) =>
  renderToStaticMarkup(
    <VolumeGroupRow
      name="Detective Comics"
      meta="2 issues"
      cover={cover}
      open={false}
      onToggle={() => {}}
    />,
  );

process.stdout.write(row(null));
process.stdout.write("\n");
process.stdout.write(row("https://example.test/cover.jpg"));
