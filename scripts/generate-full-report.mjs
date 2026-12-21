import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildReportHtml,
  markdownToHtml,
  parseStages,
  renderHtmlToPdf,
} from "./generate-stage-report.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

async function main() {
  const args = process.argv.slice(2);
  const inputIdx = args.indexOf("--input");
  const outputIdx = args.indexOf("--output");
  const statusPath = inputIdx >= 0 ? path.resolve(args[inputIdx + 1]) : path.join(ROOT, "STATUS.md");
  const outPath =
    outputIdx >= 0
      ? path.resolve(args[outputIdx + 1])
      : path.join(ROOT, "reports", "syntra-full-run-report.pdf");

  const statusMd = fs.readFileSync(statusPath, "utf-8");
  const tokensCss = fs.readFileSync(path.join(ROOT, "ui", "src", "tokens.css"), "utf-8");
  const stages = parseStages(statusMd);

  if (stages.length === 0) {
    console.error(`No '## Stage N' sections found in ${statusPath}`);
    process.exit(1);
  }

  const sheets = stages
    .map((s) => `<section class="stage-sheet">${markdownToHtml(s.markdown)}</section>`)
    .join("\n");

  const html = buildReportHtml({
    title: `Full Run Report (${stages.length} Stages)`,
    subtitle: "Syntra Autonomous Build Summary",
    bodyHtml: sheets,
    tokensCss,
  });

  await renderHtmlToPdf(html, outPath);
  const bytes = fs.statSync(outPath).size;
  console.log(`Generated ${path.relative(ROOT, outPath)} (${stages.length} stages, ${bytes} bytes)`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
