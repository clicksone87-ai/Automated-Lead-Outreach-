// Compile the template's Tailwind CSS once per template version: node render/build-css.mjs
// The class names live in the components, so one stylesheet serves every preview.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import tailwind from "@tailwindcss/postcss";
import postcss from "postcss";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const from = path.join(root, "app", "globals.css");
const result = await postcss([tailwind({ base: root, optimize: true })]).process(
  fs.readFileSync(from, "utf8"),
  { from, to: path.join(root, "styles.css") },
);
// The preview's own fonts (Poppins, SIL OFL, see fonts/OFL.txt), embedded as data so a preview
// is one stylesheet and needs no network.
const face = (file, weights) =>
  `@font-face{font-family:"Studio Sans";font-style:normal;font-weight:${weights};font-display:swap;` +
  `src:url(data:font/woff;base64,${fs.readFileSync(path.join(root, "fonts", file)).toString("base64")}) format("woff")}`;
const fonts = face("studio-sans-Medium.woff", "100 500") + face("studio-sans-Bold.woff", "600 900");
fs.writeFileSync(path.join(root, "styles.css"), fonts + result.css, "utf8");
console.log(JSON.stringify({ bytes: result.css.length }));
