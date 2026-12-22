import type { Run } from "../api/types";
import { formatWhen, plainMessage, STATUS } from "../lib/format";
import { Empty, Skeleton, Status } from "./ui";

interface Props { runs: Run[] | null; loading: boolean; selected?: string }

export function RunList({ runs, loading, selected }: Props) {
  if (loading) return <Skeleton lines={5} label="Loading your runs" />;
  if (!runs) return <p className="hint">Your runs couldn't be loaded.</p>;
  if (!runs.length) return <Empty title="No runs yet">Your history will appear here.</Empty>;

  const newest = [...runs].reverse();
  const waiting = newest.filter((r) => r.status === "awaiting_hitl");
  const rest = newest.filter((r) => r.status !== "awaiting_hitl");
  const group = (title: string, list: Run[]) =>
    list.length > 0 && (
      <>
        <h2>{title}</h2>
        <ul>
          {list.map((run) => (
            <li key={run.run_id}>
              <a href={`#/runs/${run.run_id}`} aria-current={run.run_id === selected ? "page" : undefined}>
                <span className="run-goal" title={plainMessage(run.goal)}>{plainMessage(run.goal)}</span>
                <span className="run-meta">
                  <Status tone={STATUS[run.status].tone}>{STATUS[run.status].label}</Status>
                  <time dateTime={run.created_at}>{formatWhen(run.created_at)}</time>
                </span>
              </a>
            </li>
          ))}
        </ul>
      </>
    );

  return (
    <nav className="run-list" aria-label="Runs">
      {group("Waiting for you", waiting)}
      {group("History", rest)}
    </nav>
  );
}
