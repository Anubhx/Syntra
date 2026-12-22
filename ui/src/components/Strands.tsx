import { useEffect, useRef, useState } from "react";

export interface Link {
  from: string;
  to: string;
  /** idle: not travelled · lit: travelled · held: travelled, and waiting for a person at the end */
  state: "idle" | "lit" | "held";
}

interface Point { x: number; y: number }

const STRANDS = [0, 1, -1];

/** A slow organic curve between two points; each strand bows a little differently and meets at the ends. */
function curve(a: Point, b: Point, strand: number) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const sway = strand * 16;
  if (Math.abs(dx) > Math.abs(dy) * 1.4) {
    const k = dx * 0.45;
    return `M${a.x} ${a.y}C${a.x + k} ${a.y + sway - 10} ${b.x - k} ${b.y + sway + 10} ${b.x} ${b.y}`;
  }
  const k = dy * 0.55;
  const bow = Math.abs(dx) < 24 ? 14 : 0; // stacked nodes still get a gentle bend
  return `M${a.x} ${a.y}C${a.x + sway + bow} ${a.y + k} ${b.x + sway - bow} ${b.y - k} ${b.x} ${b.y}`;
}

/**
 * Luminous lines between elements marked `data-port="id"` inside the parent, which must be positioned.
 * Positions are measured, so the same lines work for any layout.
 */
export function Strands({ links, flowing = true }: { links: Link[]; flowing?: boolean }) {
  const svg = useRef<SVGSVGElement>(null);
  const [ports, setPorts] = useState<Record<string, Point>>({});

  useEffect(() => {
    const parent = svg.current?.parentElement;
    if (!parent) return;
    const measure = () => {
      const box = parent.getBoundingClientRect();
      const next: Record<string, Point> = {};
      parent.querySelectorAll<HTMLElement>("[data-port]").forEach((el) => {
        const r = el.getBoundingClientRect();
        next[el.dataset.port!] = { x: Math.round(r.left - box.left + r.width / 2), y: Math.round(r.top - box.top + r.height / 2) };
      });
      setPorts((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
    };
    measure();
    if (!("ResizeObserver" in window)) return;
    const watch = new ResizeObserver(measure);
    watch.observe(parent);
    [...parent.children].forEach((child) => child !== svg.current && watch.observe(child));
    return () => watch.disconnect();
  }, []);

  return (
    <svg ref={svg} className={`strands${flowing ? " is-flowing" : ""}`} aria-hidden="true">
      {links.map((link) => {
        const a = ports[link.from];
        const b = ports[link.to];
        if (!a || !b) return null;
        return (
          <g key={`${link.from}-${link.to}`} className={`strand strand-${link.state}`}>
            {STRANDS.map((s) => <path key={`b${s}`} className="strand-base" d={curve(a, b, s)} />)}
            <path className="strand-glow" pathLength={1} d={curve(a, b, 0)} />
            {STRANDS.map((s) => <path key={`l${s}`} className={`strand-lit${s ? " is-side" : ""}`} pathLength={1} d={curve(a, b, s)} />)}
            <path className="strand-current" pathLength={1} d={curve(a, b, 0)} />
          </g>
        );
      })}
    </svg>
  );
}
