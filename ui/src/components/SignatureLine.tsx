import { Icon } from "./ui";

/** held: waiting for a person · working: redoing Review after a send back · done · rejected */
export type Phase = "held" | "working" | "done" | "rejected";

const STEPS = [
  { name: "Plan", job: "Splits the goal" },
  { name: "Research", job: "Gathers evidence" },
  { name: "Review", job: "Rates the risk" },
  { name: "Execute", job: "Does what you approved" },
];

interface Props {
  phase?: Phase;
  /** How many steps run before the approval point (1 to 3). */
  gateAfter?: number;
  label: string;
}

/**
 * The signature line: one continuous track from request to execution, interrupted in amber where a
 * person decides. Solid means travelled, dashed means not yet.
 */
export function SignatureLine({ phase = "held", gateAfter = 3, label }: Props) {
  const stops = [...STEPS.slice(0, gateAfter), { name: "Human approval", job: "You decide" }, ...STEPS.slice(gateAfter)];

  const stateOf = (i: number) => {
    if (i === gateAfter) return { held: "held", working: "next", done: "done", rejected: "stopped" }[phase];
    if (phase === "working" && i === gateAfter - 1) return "now";
    if (phase === "done") return "done";
    return i < gateAfter ? "done" : "next";
  };
  const WORDS: Record<string, string> = { done: "Done", now: "Working", held: "Waiting for you", next: "Pending", stopped: "Rejected" };
  const ICONS = { done: "check", now: "spin", held: "hold", next: "dot", stopped: "close" } as const;

  return (
    <ol className="sig" aria-label={label}>
      {stops.map((stop, i) => {
        const state = stateOf(i) as keyof typeof ICONS;
        const gate = i === gateAfter;
        return (
          <li key={stop.name} className={`sig-stop sig-${state}${gate ? " sig-gate" : ""}`} style={{ "--i": i } as React.CSSProperties}>
            <span className="sig-node"><Icon name={ICONS[state]} size={gate ? 20 : 14} /></span>
            <span className="sig-name">{stop.name}</span>
            <span className="sig-job">{stop.job}</span>
            <span className="sig-word">{WORDS[state]}</span>
          </li>
        );
      })}
    </ol>
  );
}
