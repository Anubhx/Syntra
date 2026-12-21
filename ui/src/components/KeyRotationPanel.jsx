import React, { useEffect, useRef } from "react";
import * as Tooltip from "@radix-ui/react-tooltip";
import { motion } from "framer-motion";
import gsap from "gsap";
import { SolarIcon, StatusBadge } from "./Icons.jsx";

function prefersReducedMotion() {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function KeyRotationPanel({ snapshot }) {
  const keys = snapshot?.keys || [];
  const usage = snapshot?.usage || { total_calls: 0, total_tokens: 0, runs_tracked: 0 };
  const cache = snapshot?.cache || { hits: 0, misses: 0 };
  const prevRotationsRef = useRef({});
  const rowRefs = useRef({});

  useEffect(() => {
    if (prefersReducedMotion()) return;
    keys.forEach((k) => {
      const prev = prevRotationsRef.current[k.slot] ?? k.total_rotations;
      if (k.total_rotations > prev && rowRefs.current[k.slot]) {
        gsap.fromTo(
          rowRefs.current[k.slot],
          { x: -6, boxShadow: "0 0 0 3px hsla(36, 90%, 50%, 0.35)" },
          { x: 0, boxShadow: "0 0 0 0px hsla(36, 90%, 50%, 0)", duration: 0.6, ease: "power2.out" }
        );
      }
      prevRotationsRef.current[k.slot] = k.total_rotations;
    });
  }, [keys]);

  return (
    <Tooltip.Provider delayDuration={150}>
      <motion.section
        className="card card-secondary col-span-5"
        aria-labelledby="keys-title"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.32, ease: [0.22, 1, 0.36, 1], delay: 0.18 }}
      >
        <div className="card-header">
          <div className="card-title-group">
            <div className="card-icon">
              <SolarIcon name="key-bold-duotone" size={20} />
            </div>
            <div>
              <h2 id="keys-title">Gemini Key Rotation</h2>
              <span className="card-sub mono">{snapshot?.model || "gemini-3.5-flash-lite"}</span>
            </div>
          </div>
          <span className="badge badge-running mono">
            <SolarIcon name="clock-circle-linear" size={13} />
            <span>{snapshot?.limits_per_key?.rpm ?? 15} RPM / key</span>
          </span>
        </div>

        <div className="key-list" role="list" aria-label="Masked Gemini API keys">
          {keys.map((key) => {
            const cooling = key.status === "cooling_down";
            return (
              <Tooltip.Root key={key.slot}>
                <Tooltip.Trigger asChild>
                  <div
                    ref={(el) => {
                      rowRefs.current[key.slot] = el;
                    }}
                    tabIndex={0}
                    className={`key-row${cooling ? " is-cooling" : ""}`}
                    role="listitem"
                    aria-label={`Key ${key.slot} ${key.masked_id} ${cooling ? "cooling down" : "available"}`}
                  >
                    <div className="key-left">
                      <div className="key-icon">
                        <SolarIcon
                          name={cooling ? "lock-keyhole-bold-duotone" : "key-minimalistic-linear"}
                          size={16}
                        />
                      </div>
                      <div className="key-meta">
                        <span className="key-id mono">
                          Key {key.slot} · {key.masked_id}
                        </span>
                        <span className="key-stats mono">
                          {key.total_calls} calls · {key.total_rotations} rotations
                          {cooling ? ` · cooldown ${key.cooldown_remaining_s}s` : ""}
                        </span>
                      </div>
                    </div>
                    <StatusBadge
                      variant={cooling ? "warn" : "ok"}
                      label={cooling ? "Cooling Down" : "Available"}
                    />
                  </div>
                </Tooltip.Trigger>
                <Tooltip.Portal>
                  <Tooltip.Content className="radix-tooltip" sideOffset={6}>
                    <div className="radix-tooltip-title mono">
                      Slot #{key.slot} · {key.masked_id}
                    </div>
                    <div className="radix-tooltip-grid mono">
                      <span>Calls: {key.total_calls}</span>
                      <span>Rotations: {key.total_rotations}</span>
                      <span>Failures: {key.consecutive_failures ?? 0}</span>
                      <span>Tokens est: {key.total_tokens_est ?? 0}</span>
                    </div>
                    <Tooltip.Arrow className="radix-tooltip-arrow" />
                  </Tooltip.Content>
                </Tooltip.Portal>
              </Tooltip.Root>
            );
          })}
        </div>

        <div className="usage-strip" aria-label="Usage summary">
          <div className="usage-cell">
            <span className="usage-val mono">{usage.total_calls}</span>
            <span className="usage-lbl">Calls</span>
          </div>
          <div className="usage-cell">
            <span className="usage-val mono">{usage.total_tokens}</span>
            <span className="usage-lbl">Est. Tokens</span>
          </div>
          <div className="usage-cell">
            <span className="usage-val mono">
              {cache.hits}/{cache.hits + cache.misses}
            </span>
            <span className="usage-lbl">Cache Hits</span>
          </div>
        </div>
      </motion.section>
    </Tooltip.Provider>
  );
}
