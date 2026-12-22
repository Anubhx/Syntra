import type { Run } from "../api/types";
import { humanize, safeUrl } from "../lib/format";
import { Icon, Notice } from "./ui";

function Value({ value }: { value: unknown }) {
  const url = safeUrl(value);
  if (url) {
    return (
      <a href={url} target="_blank" rel="noopener noreferrer">
        {new URL(url).hostname.replace(/^www\./, "")}
      </a>
    );
  }
  return <>{value == null || value === "" ? "Not given" : typeof value === "object" ? JSON.stringify(value) : String(value)}</>;
}

export function Answer({ run }: { run: Run }) {
  const summary = run.execution?.result_summary;
  const items = run.execution?.items ?? [];
  const columns = [...new Set(items.flatMap((item) => Object.keys(item)))];
  const v = run.verification;
  const leftOut = (run.raw_evidence ?? []).filter((e) => e.link_status === "closed" || e.link_status === "listing");
  const checkedLinks = items.some((item) => "link_check" in item);
  if (!summary && !items.length) return null;

  return (
    <section className="panel answer" aria-labelledby="answer-title">
      <h2 id="answer-title">{run.ai_mode === "demo" ? "Simulated answer" : "Answer"}</h2>
      {run.ai_mode === "demo" ? (
        <Notice tone="hold" title="This is a demo, not a real result">The text below is a fixed sample. No AI model was called and nothing was carried out.</Notice>
      ) : (
        <p className="hint">Written by the agents. Syntra has no access to your systems, so nothing outside this page was changed.</p>
      )}
      {run.grounded === false && run.ai_mode !== "demo" && (
        <Notice tone="hold" title="No live sources were found">Treat this as unconfirmed and check it yourself.</Notice>
      )}
      {summary && <p className="answer-text">{summary}</p>}

      {items.length > 0 && (
        <div className="table-scroll">
          <table role="table">
            <caption className="sr-only">{items.length} results</caption>
            <thead role="rowgroup">
              <tr role="row">{columns.map((c) => <th role="columnheader" key={c} scope="col">{humanize(c)}</th>)}</tr>
            </thead>
            <tbody role="rowgroup">
              {items.map((item, i) => (
                <tr role="row" key={i}>
                  {columns.map((c) => <td role="cell" key={c} data-label={humanize(c)}><Value value={item[c]} /></td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {leftOut.length > 0 && (
        <details className="claims">
          <summary><Icon name="close" size={14} />{leftOut.length} {leftOut.length === 1 ? "link" : "links"} opened and left out</summary>
          <ul>
            {leftOut.map((e) => {
              const url = safeUrl(e.url);
              return (
                <li key={e.url}>
                  <span className="unmatched">{e.link_note}</span>
                  {url ? <a href={url} target="_blank" rel="noopener noreferrer">{e.title}</a> : e.title}
                </li>
              );
            })}
          </ul>
        </details>
      )}

      {v && v.total_claims > 0 && (
        <details className="claims">
          <summary>
            <Icon name={v.flagged_claims ? "alert" : "check"} size={14} />
            {checkedLinks ? `${v.verified_claims} of ${v.total_claims} links confirmed open` : `${v.verified_claims} of ${v.total_claims} claims matched a source`}
          </summary>
          <p className="hint">{checkedLinks ? "Each page was opened and read. A posting can still close after that." : "A match means the wording overlaps a search result. It is not proof the claim is true."}</p>
          <ul>
            {(v.checks ?? []).map((check, i) => {
              const url = safeUrl(check.evidence_url);
              return (
                <li key={i}>
                  <span className={check.verdict === "verified" ? "matched" : "unmatched"}>
                    {checkedLinks ? (check.verdict === "verified" ? "Open" : "Not confirmed") : check.verdict === "verified" ? "Matched" : "No match"}
                  </span>
                  {check.claim}
                  {url && <a href={url} target="_blank" rel="noopener noreferrer">{check.evidence || url}</a>}
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </section>
  );
}

export function Evidence({ run }: { run: Run }) {
  const findings = run.research?.findings ?? [];
  const questions = run.research?.open_questions ?? [];
  if (!findings.length && !questions.length) return null;
  return (
    <section className="panel" aria-labelledby="evidence-title">
      <h2 id="evidence-title">{run.ai_mode === "demo" ? "Simulated evidence" : "Evidence"}</h2>
      <ol className="findings">
        {findings.map((f, i) => {
          const url = safeUrl(f.source);
          const level = f.confidence >= 0.8 ? "High" : f.confidence >= 0.5 ? "Medium" : "Low";
          return (
            <li key={i}>
              <h3>{f.topic}</h3>
              <p>{f.summary}</p>
              <p className="source">
                <span>{level} confidence</span>
                {url ? <a href={url} target="_blank" rel="noopener noreferrer">{url.replace(/^https?:\/\/(www\.)?/, "")}</a> : <span>Source: {f.source} (no link)</span>}
              </p>
            </li>
          );
        })}
      </ol>
      {questions.length > 0 && (
        <>
          <h3 className="subhead">Still open</h3>
          <ul className="concerns">{questions.map((q, i) => <li key={i}>{q}</li>)}</ul>
        </>
      )}
    </section>
  );
}
