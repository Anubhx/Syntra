import { useEffect, useState } from "react";
import gsap from "gsap";
import { CustomEase } from "gsap/CustomEase";

gsap.registerPlugin(CustomEase);

export const EASE_ARRAY = [0.22, 1, 0.36, 1];
export const GSAP_EASE = CustomEase.create("syntraEase", "M0,0 C0.22,1 0.36,1 1,1");

export const HERO_DURATION = 0.8;
export const REVEAL_DURATION = 1;
export const REVEAL_DELAY = 0.1;
export const SIBLING_STAGGER = 0.1;
export const FEEDBACK_DURATION = 0.25;

/**
 * Tracks mobile breakpoint (<= 600px) so entrance travel uses 8px instead of 12px
 * and sibling stagger offsets are removed on phones while preserving base delay.
 */
export function useIsPhone() {
  const [isPhone, setIsPhone] = useState(() => {
    if (typeof window === "undefined" || !window.matchMedia) return false;
    return window.matchMedia("(max-width: 600px)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia("(max-width: 600px)");
    const onChange = (e) => setIsPhone(e.matches);
    setIsPhone(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  return isPhone;
}

/**
 * Builds consistent Framer Motion entrance props matching the motion spec:
 * - Hero: mount, 0.8s, delay 0, y = 12px (8px on phone), opacity 0 -> 1
 * - Scroll reveals: whileInView (amount 0.15, once), 1s, delay 0.1s (+ sibling stagger on desktop)
 * - No blur, rotation, horizontal travel, bounce, or exit animations.
 */
export function getEntranceProps({ isHero = false, isPhone = false, siblingIndex = 0, tall = false } = {}) {
  const yOffset = isPhone ? 8 : 12;
  const staggerOffset = isPhone ? 0 : siblingIndex * SIBLING_STAGGER;

  if (isHero) {
    return {
      initial: { opacity: 0, y: yOffset },
      animate: { opacity: 1, y: 0 },
      transition: { duration: HERO_DURATION, delay: 0, ease: EASE_ARRAY },
    };
  }

  return {
    initial: { opacity: 0, y: yOffset },
    whileInView: { opacity: 1, y: 0 },
    viewport: { once: true, amount: tall ? "some" : 0.15 },
    transition: {
      duration: REVEAL_DURATION,
      delay: REVEAL_DELAY + staggerOffset,
      ease: EASE_ARRAY,
    },
  };
}

/**
 * Attaches smooth, restrained GSAP hover/press feedback (scale 1.01 hover, 0.99 press,
 * 0.25s, cubic-bezier(0.22, 1, 0.36, 1), no delay) to buttons and clickable cards
 * inside `containerRef`, strictly respecting `prefers-reduced-motion`.
 *
 * Uses event delegation inside gsap.context() + gsap.matchMedia() so dynamically
 * mounted buttons (inside Run details, HITL panel, modals) also get crisp feedback
 * and everything cleans up cleanly on unmount.
 */
export function useGsapButtonFeedback(containerRef) {
  useEffect(() => {
    const root = containerRef.current;
    if (!root || typeof window === "undefined" || !window.matchMedia) return;

    const mm = gsap.matchMedia();

    mm.add("(prefers-reduced-motion: no-preference)", () => {
      const ctx = gsap.context(() => {
        const selector = "button:not(:disabled), a.btn, [data-interactive-card]";
        let hoveredEl = null;

        const findTarget = (eventTarget) => {
          if (!(eventTarget instanceof Element)) return null;
          const el = eventTarget.closest(selector);
          if (!el || !root.contains(el)) return null;
          return el;
        };

        const animateEl = (el, scale) => {
          gsap.to(el, {
            scale,
            duration: FEEDBACK_DURATION,
            ease: GSAP_EASE,
            overwrite: "auto",
            clearProps: scale === 1 ? "transform" : undefined,
          });
        };

        const onPointerOver = (e) => {
          if (e.pointerType === "touch") return;
          const target = findTarget(e.target);
          if (!target || target === hoveredEl) return;
          if (hoveredEl) animateEl(hoveredEl, 1);
          hoveredEl = target;
          animateEl(target, 1.01);
        };

        const onPointerOut = (e) => {
          if (!hoveredEl) return;
          const next = findTarget(e.relatedTarget);
          if (next === hoveredEl) return;
          animateEl(hoveredEl, 1);
          hoveredEl = null;
        };

        const onPointerDown = (e) => {
          const target = findTarget(e.target);
          if (!target) return;
          animateEl(target, 0.99);
        };

        const onPointerUp = (e) => {
          const target = findTarget(e.target);
          if (!target) return;
          animateEl(target, e.pointerType !== "touch" && hoveredEl === target ? 1.01 : 1);
        };

        const onPointerCancel = () => {
          if (hoveredEl) {
            animateEl(hoveredEl, 1);
            hoveredEl = null;
          }
        };

        root.addEventListener("pointerover", onPointerOver);
        root.addEventListener("pointerout", onPointerOut);
        root.addEventListener("pointerdown", onPointerDown);
        root.addEventListener("pointerup", onPointerUp);
        root.addEventListener("pointercancel", onPointerCancel);

        return () => {
          root.removeEventListener("pointerover", onPointerOver);
          root.removeEventListener("pointerout", onPointerOut);
          root.removeEventListener("pointerdown", onPointerDown);
          root.removeEventListener("pointerup", onPointerUp);
          root.removeEventListener("pointercancel", onPointerCancel);
        };
      }, root);

      return () => ctx.revert();
    });

    return () => mm.revert();
  }, [containerRef]);
}
