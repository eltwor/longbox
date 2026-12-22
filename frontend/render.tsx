import { readFileSync } from "node:fs";

import { renderToStaticMarkup } from "react-dom/server";

import { LibraryPage } from "./src/LibraryPage";
import type { LibraryData } from "./src/types";

const path = process.argv[2];
if (!path) {
  throw new Error("usage: tsx render.tsx <library.json>");
}

const data = JSON.parse(readFileSync(path, "utf8")) as LibraryData;
process.stdout.write(renderToStaticMarkup(<LibraryPage data={data} />));
