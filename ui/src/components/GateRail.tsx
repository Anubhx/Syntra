import { Fragment } from "react";
import type { Run } from "../api/types";
import { AGENTS } from "../lib/format";
import { railState, type StationState } from "../lib/flow";
import { Icon } from "./ui";

const WORD: Record<StationState, string> = { done: "Done", active: "Working", waiting: "Waiting", stopped: "Stopped here" };
const ICON = { done: "check", active: "spin", waiting: "dot", stopped: "close" } as const;

/** The signature element: one line through the steps, with a physical bar where a person must act. */
interface Props {
  run: Run;
  /** A picture of where runs stop, not of a run: no step states. */
  preview?: boolean;
}

export function GateRail({ run, preview }: Props) {
  const { stations, heldAfter } = railState(run);
  const ended = !["pending", "running", "awaiting_hitl"].includes(run.status);
  return (
    <ol className="rail" aria-label={preview ? "Where runs stop" : "Run progress"}>
      {stations.map(({ node, state }, i) => (
        <Fragment key={node.id}>
          <li className={`station station-${preview ? "waiting" : state}`} aria-current={state === "active" ? "step" : undefined}>
            <span className="station-mark"><Icon name={preview ? "dot" : ICON[state]} size={13} /></span>
            <span className="station-name">{AGENTS[node.agent_type].label}</span>
            {!preview && <span className="station-state">{ended && state === "waiting" ? "Not run" : WORD[state]}</span>}
          </li>
          {i === heldAfter && (
            <li className="hold-bar">
              <span className="hold-bar-post" aria-hidden="true" />
              <span>{preview ? "Stops here" : "Held for you"}</span>
            </li>
          )}
        </Fragment>
      ))}
    </ol>
  );
}
