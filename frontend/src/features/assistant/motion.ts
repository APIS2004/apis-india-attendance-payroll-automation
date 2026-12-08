/**
 * APISIQ motion: GSAP for new messages, lookup steps and the welcome cards; Lenis for smooth scrolling of the
 * conversation. Both load on demand, and nothing moves for people who ask their system for reduced motion (or where
 * the browser cannot tell, as in tests).
 */
import { useCallback, useEffect, useRef, type RefObject } from "react";

export function motionAllowed(): boolean {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function webglAvailable(): boolean {
  if (!motionAllowed()) return false;
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

/** Fade and lift the elements matching `selector` inside `root` that have not been animated yet. */
export function useReveal(root: RefObject<HTMLElement | null>, selector: string, deps: unknown[]) {
  useEffect(() => {
    const el = root.current;
    if (!el || !motionAllowed()) return;
    const fresh = Array.from(el.querySelectorAll<HTMLElement>(selector)).filter((n) => !n.dataset.shown);
    if (!fresh.length) return;
    fresh.forEach((n) => { n.dataset.shown = "1"; });
    let cancelled = false;
    void import("gsap").then(({ gsap }) => {
      if (cancelled) return;
      gsap.from(fresh, { y: 14, opacity: 0, duration: 0.45, ease: "power2.out", stagger: 0.05, clearProps: "transform,opacity" });
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}

/**
 * Smooth wheel scrolling inside a scroll container (the conversation). Returns scrollToEnd(): glides to the newest
 * message with Lenis when it is running, else jumps there.
 */
export function useSmoothScroll(wrapper: RefObject<HTMLElement | null>, content: RefObject<HTMLElement | null>, active = true) {
  const glide = useRef<((to: number) => void) | null>(null);
  useEffect(() => {
    const w = wrapper.current, c = content.current;
    if (!active || !w || !c || !motionAllowed()) return;
    let stop = () => {};
    let cancelled = false;
    void import("lenis").then(({ default: Lenis }) => {
      if (cancelled) return;
      const lenis = new Lenis({ wrapper: w, content: c, autoRaf: true, lerp: 0.12,
        prevent: (node: HTMLElement) => !!node.closest?.("pre, .ai-table-wrap, textarea") });
      glide.current = (to) => lenis.scrollTo(to, { duration: 0.6 });
      stop = () => { glide.current = null; lenis.destroy(); };
    });
    return () => { cancelled = true; stop(); };
  }, [wrapper, content, active]);
  return useCallback(() => {
    const w = wrapper.current;
    if (!w) return;
    if (glide.current) glide.current(w.scrollHeight);
    else w.scrollTop = w.scrollHeight;
  }, [wrapper]);
}
