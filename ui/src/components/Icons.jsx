import React from "react";
import { Icon } from "@iconify/react";
import { motion } from "framer-motion";

export function SolarIcon({ name, size = 18, className = "" }) {
  return (
    <Icon
      icon={`solar:${name}`}
      width={size}
      height={size}
      aria-hidden="true"
      className={className}
    />
  );
}

const VARIANT_ICONS = {
  ok: "check-circle-linear",
  running: "refresh-circle-linear",
  warn: "clock-circle-linear",
  high: "danger-triangle-linear",
};

export function StatusBadge({ variant = "ok", label }) {
  const iconName = VARIANT_ICONS[variant] || VARIANT_ICONS.ok;
  return (
    <motion.span
      layout
      initial={false}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
      className={`badge badge-${variant}`}
    >
      <SolarIcon name={iconName} size={14} />
      <span>{label}</span>
    </motion.span>
  );
}
