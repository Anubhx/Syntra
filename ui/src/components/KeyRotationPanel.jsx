import React from "react";
import { StatusBadge } from "./Icons.jsx";

export function KeyRotationPanel({ snapshot }) {
  const keys = snapshot?.keys || [];
  const usage = snapshot?.usage || { total_calls: 0, total_tokens: 0, runs_tracked: 0 };
  const cache = snapshot?.cache || { hits: 0, misses: 0 };

  return (
    <section className="panel" aria-labelledby="keys-title">
      <div className="panel-header">
        <div>
          <h2 id="keys-title">Gemini Key Rotation</h2>
          <span className="panel-sub mono">{snapshot?.model || "gemini-3.5-flash-lite"}</span>
        </div>
        <span className="panel-sub mono">
          {snapshot?.limits_per_key?.rpm ?? 15} RPM / key
        </span>
      </div>

      <div className="key-list" role="list" aria-label="Masked Gemini API keys">
        {keys.map((key) => {
          const cooling = key.status === "cooling_down";
          return (
            <div key={key.slot} className="key-row" role="listitem">
              <div className="key-meta">
                <span className="key-id mono">
                  Key {key.slot} · {key.masked_id}
                </span>
                <span className="key-stats mono">
                  {key.total_calls} calls · {key.total_rotations} rotations
                  {cooling ? ` · cooldown ${key.cooldown_remaining_s}s` : ""}
                </span>
              </div>
              <StatusBadge
                variant={cooling ? "pending" : "ok"}
                label={cooling ? "Cooling Down" : "Available"}
              />
            </div>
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
    </section>
  );
}
