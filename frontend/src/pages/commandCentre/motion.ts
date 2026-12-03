/** Scroll motion for the Command Centre: Lenis smooth scrolling and GSAP ScrollTrigger reveals of each band.
 * Loaded on demand, only while the page is open, and never under prefers-reduced-motion. Reveals touch only opacity and
 * transform, so React keeps owning the text. Scrollable panels (dialogs, the assistant, the menu) keep native scrolling. */
import { useEffect, type RefObject } from "react";
import { prefersReducedMotion } from "./hive";

const NATIVE_SCROLL = ".modal-scrim, [role='dialog'], aside, .sidebar, [data-lenis-prevent]";

export function useScrollMotion(root: RefObject<HTMLElement | null>, ready: boolean): void {
  useEffect(() => {
    if (!ready || !root.current || prefersReducedMotion() || typeof window.matchMedia !== "function") return;
    let stop = () => {};
    let cancelled = false;
    void (async () => {
      const [{ gsap }, { ScrollTrigger }, { default: Lenis }] = await Promise.all([
        import("gsap"), import("gsap/ScrollTrigger"), import("lenis")]);
      if (cancelled || !root.current) return;
      gsap.registerPlugin(ScrollTrigger);
      const lenis = new Lenis({ autoRaf: false, prevent: (node: HTMLElement) => !!node.closest?.(NATIVE_SCROLL) });
      const offScroll = lenis.on("scroll", ScrollTrigger.update);
      const tick = (time: number) => lenis.raf(time * 1000);
      gsap.ticker.add(tick);
      gsap.ticker.lagSmoothing(0);
      const ctx = gsap.context(() => {
        for (const el of gsap.utils.toArray<HTMLElement>(".cc-reveal")) {
          gsap.from(el, { y: 28, opacity: 0, duration: 0.7, ease: "power2.out",
                          scrollTrigger: { trigger: el, start: "top 92%", once: true } });
        }
      }, root.current);
      stop = () => {
        ctx.revert();
        gsap.ticker.remove(tick);
        offScroll();
        lenis.destroy();
      };
    })();
    return () => {
      cancelled = true;
      stop();
    };
  }, [root, ready]);
}
