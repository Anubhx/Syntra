import type { Run } from "../api/types";
import { AGENTS } from "../lib/format";
import { railState, type StationState } from "../lib/flow";
import { Icon } from "./ui";

const WORD: Record<StationState, string> = { done: "Done", active: "Working", waiting: "Waiting", stopped: "Stopped here" };
const ICON = { done: "check", active: "spin", waiting: "dot", stopped: "close" } as const;

interface Props {
  run: Run;
  /** A picture of where runs stop, not of a run: no step states. */
  preview?: boolean;
}

/** The stretch of line that arrives at a stop. */
const Wave = () => (
  <svg className="rail-wave" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true">
    <path d="M0 12C18 2 32 2 50 12S82 22 100 12" />
    <path className="is-side" d="M0 12C18 7 32 5 50 12S82 18 100 12" />
  </svg>
);

/** The living line through a run: it flows through finished steps and stops where a person must act. */
export function GateRail({ run, preview }: Props) {
  const { stations, heldAfter } = railState(run);
  const ended = !["pending", "running", "awaiting_hitl"].includes(run.status);
  const stops = stations.flatMap(({ node, state }, i) => {
    const shown = preview ? "waiting" : state;
    const step = (
      <li key={node.id} className={`station station-${shown}`} aria-current={state === "active" && !preview ? "step" : undefined}>
        {i > 0 && <Wave />}
        <span className="station-mark"><Icon name={ICON[shown]} size={13} /></span>
        <span className="station-name">{AGENTS[node.agent_type].label}</span>
        {!preview && <span className="station-state">{ended && state === "waiting" ? "Not run" : WORD[state]}</span>}
      </li>
    );
    if (i !== heldAfter) return [step];
    return [
      step,
      <li key="hold" className="station station-hold">
        <Wave />
        <span className="station-mark"><Icon name="hold" size={16} /></span>
        <span className="station-name">{preview ? "Stops here" : "Held for you"}</span>
      </li>,
    ];
  });
  return <ol className="rail" aria-label={preview ? "Where runs stop" : "Run progress"}>{stops}</ol>;
}
