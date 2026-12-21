import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(ROOT, "ui", "node_modules", "playwright-core"));

export function findChromiumExecutable() {
  const cacheDir = path.join(os.homedir(), "Library", "Caches", "ms-playwright");
  if (fs.existsSync(cacheDir)) {
    const entries = fs.readdirSync(cacheDir).sort().reverse();
    for (const entry of entries) {
      const candidates = [
        path.join(cacheDir, entry, "chrome-headless-shell-mac-arm64", "chrome-headless-shell"),
        path.join(cacheDir, entry, "chrome-mac-arm64", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"),
      ];
      for (const c of candidates) {
        if (fs.existsSync(c)) return c;
      }
    }
  }
  return undefined;
}

export function slugify(text) {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40) || "report";
}

export function escapeHtml(str) {
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

export function inlineFormat(line) {
  return escapeHtml(line)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

export function markdownToHtml(md) {
  const lines = md.split(/\r?\n/);
  const out = [];
  let inList = false;

  const closeList = () => {
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (!line.trim() || line.trim() === "---") {
      closeList();
      continue;
    }
    if (line.startsWith("### ")) {
      closeList();
      out.push(`<h3>${inlineFormat(line.slice(4))}</h3>`);
    } else if (line.startsWith("## ")) {
      closeList();
      out.push(`<h2>${inlineFormat(line.slice(3))}</h2>`);
    } else if (/^\s*[-*]\s+/.test(line)) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${inlineFormat(line.replace(/^\s*[-*]\s+/, ""))}</li>`);
    } else {
      closeList();
      out.push(`<p>${inlineFormat(line)}</p>`);
    }
  }
  closeList();
  return out.join("\n");
}

export function parseStages(statusMarkdown) {
  const sections = [];
  const regex = /^## Stage\s+(\d+)\s*[—–-]\s*(.+)$/gm;
  const matches = [...statusMarkdown.matchAll(regex)];

  for (let i = 0; i < matches.length; i++) {
    const m = matches[i];
    const start = m.index;
    const end = i + 1 < matches.length ? matches[i + 1].index : statusMarkdown.length;
    const body = statusMarkdown.slice(start, end).split(/\n## Final Summary/)[0].trim();
    sections.push({
      number: Number(m[1]),
      title: m[2].trim(),
      slug: slugify(m[2].trim()),
      markdown: body,
    });
  }
  return sections;
}

export function buildReportHtml({ title, subtitle, bodyHtml, tokensCss }) {
  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${escapeHtml(title)}</title>
    <style>
      ${tokensCss}
      @page { size: A4; margin: 18mm 16mm; }
      body {
        background: #FFFFFF;
        color: var(--ink-primary);
        font-family: var(--font-sans);
        margin: 0;
        padding: 0;
        font-size: 13px;
        line-height: 1.55;
      }
      .pdf-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding-bottom: 14px;
        margin-bottom: 18px;
        border-bottom: 2px solid var(--accent);
      }
      .pdf-brand {
        font-family: var(--font-display);
        font-size: 20px;
        font-weight: 700;
        color: var(--accent);
        letter-spacing: -0.02em;
      }
      .pdf-tag {
        font-family: var(--font-mono);
        font-size: 11px;
        color: var(--ink-secondary);
        font-variant-numeric: slashed-zero tabular-nums;
      }
      .stage-sheet {
        background: var(--bg-elevated);
        border: 1px solid var(--border-default);
        border-radius: 12px;
        padding: 18px 20px;
        break-inside: avoid;
      }
      .stage-sheet + .stage-sheet {
        margin-top: 18px;
        break-before: page;
      }
      h2 {
        margin: 0 0 12px;
        font-family: var(--font-display);
        font-size: 18px;
        font-weight: 700;
        color: var(--ink-primary);
        border-bottom: 1px solid var(--border-subtle);
        padding-bottom: 8px;
      }
      h3 {
        margin: 14px 0 6px;
        font-size: 14px;
        font-weight: 600;
        color: var(--accent);
      }
      p { margin: 6px 0; color: var(--ink-primary); }
      ul { margin: 6px 0 10px 18px; padding: 0; }
      li { margin: 4px 0; color: var(--ink-primary); }
      code {
        font-family: var(--font-mono);
        font-variant-numeric: slashed-zero tabular-nums;
        font-size: 11.5px;
        background: var(--accent-soft);
        color: var(--accent);
        padding: 1px 5px;
        border-radius: 4px;
      }
      .pdf-footer {
        margin-top: 16px;
        padding-top: 10px;
        border-top: 1px solid var(--border-subtle);
        font-family: var(--font-mono);
        font-size: 10px;
        color: var(--ink-muted);
        display: flex;
        justify-content: space-between;
      }
    </style>
  </head>
  <body>
    <header class="pdf-header">
      <div>
        <div class="pdf-brand">Syntra</div>
        <div class="pdf-tag">${escapeHtml(subtitle)}</div>
      </div>
      <div class="pdf-tag">${escapeHtml(title)}</div>
    </header>
    ${bodyHtml}
    <footer class="pdf-footer">
      <span>Syntra — Synchronized intelligence working together</span>
      <span>Generated from STATUS.md using tokens.css</span>
    </footer>
  </body>
</html>`;
}

export async function renderHtmlToPdf(html, outputPath) {
  fs.mkdirSync(path.dirname(outputPath), { recursive: true });
  const executablePath = findChromiumExecutable();
  const browser = await chromium.launch({ headless: true, executablePath });
  try {
    const page = await browser.newPage();
    await page.setContent(html, { waitUntil: "load" });
    await page.pdf({
      path: outputPath,
      format: "A4",
      printBackground: true,
      margin: { top: "14mm", right: "14mm", bottom: "14mm", left: "14mm" },
    });
  } finally {
    await browser.close();
  }
}

async function main() {
  const args = process.argv.slice(2);
  const stageArg = args.find((a) => /^\d+$/.test(a));
  if (!stageArg) {
    console.error("Usage: node scripts/generate-stage-report.mjs <stage_number> [--input STATUS.md] [--output out.pdf]");
    process.exit(1);
  }
  const stageNum = Number(stageArg);
  const inputIdx = args.indexOf("--input");
  const outputIdx = args.indexOf("--output");
  const statusPath = inputIdx >= 0 ? path.resolve(args[inputIdx + 1]) : path.join(ROOT, "STATUS.md");

  const statusMd = fs.readFileSync(statusPath, "utf-8");
  const tokensCss = fs.readFileSync(path.join(ROOT, "ui", "src", "tokens.css"), "utf-8");
  const stage = parseStages(statusMd).find((s) => s.number === stageNum);
  if (!stage) {
    console.error(`Stage ${stageNum} not found in ${statusPath}`);
    process.exit(1);
  }

  const padded = String(stage.number).padStart(2, "0");
  const outPath =
    outputIdx >= 0
      ? path.resolve(args[outputIdx + 1])
      : path.join(ROOT, "reports", `stage-${padded}-${stage.slug}.pdf`);

  const html = buildReportHtml({
    title: `Stage ${padded} Report`,
    subtitle: "Branded Stage Execution Report",
    bodyHtml: `<section class="stage-sheet">${markdownToHtml(stage.markdown)}</section>`,
    tokensCss,
  });

  await renderHtmlToPdf(html, outPath);
  const bytes = fs.statSync(outPath).size;
  console.log(`Generated ${path.relative(ROOT, outPath)} (${bytes} bytes)`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
