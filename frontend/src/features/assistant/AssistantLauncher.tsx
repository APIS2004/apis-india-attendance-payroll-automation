import { useRef, useState } from "react";
import { motionAllowed } from "./motion";
import "./launcher.css";

/**
 * APISIQ's button: a 3D-looking beehive on a branch with two bees flying round it, fixed in the bottom-right
 * corner. Clicking it plays a short launch (the hive pulses, a golden ripple, the bees dart out) and opens the chat.
 * Pure SVG + CSS (no images, nothing downloaded); the motion stops for people who ask for reduced motion.
 */
export const LAUNCH_MS = 420;

export function AssistantLauncher({ onOpen, hidden }: { onOpen: () => void; hidden?: boolean }) {
  const [launching, setLaunching] = useState(false);
  const timer = useRef<number | null>(null);
  if (hidden) return null;
  const launch = () => {
    if (launching) return;
    if (!motionAllowed()) { onOpen(); return; }
    setLaunching(true);
    timer.current = window.setTimeout(() => { setLaunching(false); onOpen(); }, LAUNCH_MS);
  };
  return (
    <button type="button" className={`hive-launcher${launching ? " hive-launching" : ""}`} onClick={launch}
      aria-haspopup="dialog" aria-label="Open APISIQ">
      <span className="hive-ripple" aria-hidden="true" /><span className="hive-ripple hive-ripple-b" aria-hidden="true" />
      <span className="hive-tip" aria-hidden="true">Ask APISIQ</span>
      <svg className="hive-art" viewBox="0 0 120 120" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id="hive-body" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#c9771a" />
            <stop offset=".35" stopColor="#f7b733" />
            <stop offset=".6" stopColor="#ffd36b" />
            <stop offset="1" stopColor="#d98a1f" />
          </linearGradient>
          <linearGradient id="hive-ring" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#ffe29a" stopOpacity=".9" />
            <stop offset="1" stopColor="#b8650f" stopOpacity=".55" />
          </linearGradient>
          <radialGradient id="hive-hole" cx=".45" cy=".4" r=".6">
            <stop offset="0" stopColor="#3b1f05" />
            <stop offset="1" stopColor="#6b3a0a" />
          </radialGradient>
          <linearGradient id="hive-branch" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#7a4a22" />
            <stop offset="1" stopColor="#a8693a" />
          </linearGradient>
          <linearGradient id="hive-leaf" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#7fd66b" />
            <stop offset="1" stopColor="#3f9b3a" />
          </linearGradient>
          <radialGradient id="hive-shadow" cx=".5" cy=".5" r=".5">
            <stop offset="0" stopColor="#000" stopOpacity=".28" />
            <stop offset="1" stopColor="#000" stopOpacity="0" />
          </radialGradient>
        </defs>

        <ellipse className="hive-ground" cx="60" cy="113" rx="26" ry="5" fill="url(#hive-shadow)" />

        <g className="hive-sway">
          {/* branch and leaves */}
          <path d="M18 22 C40 16 74 14 104 20" stroke="url(#hive-branch)" strokeWidth="7" strokeLinecap="round" fill="none" />
          <path d="M30 19 C22 6 36 2 44 10 C40 16 36 19 30 19 Z" fill="url(#hive-leaf)" />
          <path d="M33 18 C30 12 34 8 40 9" stroke="#2f7a2b" strokeWidth="1" fill="none" opacity=".6" />
          <path d="M40 18 C46 4 60 6 58 16 C52 19 46 19 40 18 Z" fill="url(#hive-leaf)" />
          <path d="M60 18 L60 28" stroke="#6b4423" strokeWidth="3" strokeLinecap="round" />

          {/* hive: stacked rings, widest in the middle */}
          <ellipse cx="60" cy="33" rx="13" ry="7" fill="url(#hive-body)" />
          <ellipse cx="60" cy="44" rx="23" ry="9" fill="url(#hive-body)" />
          <ellipse cx="60" cy="57" rx="30" ry="11" fill="url(#hive-body)" />
          <ellipse cx="60" cy="71" rx="32" ry="12" fill="url(#hive-body)" />
          <ellipse cx="60" cy="85" rx="28" ry="11" fill="url(#hive-body)" />
          <ellipse cx="60" cy="97" rx="19" ry="8" fill="url(#hive-body)" />
          {RINGS.map(([y, half]) => (
            <path key={y} d={`M${60 - half} ${y + 2} Q60 ${y + 10} ${60 + half} ${y + 2}`} stroke="url(#hive-ring)" strokeWidth="2" fill="none" />
          ))}
          <ellipse cx="47" cy="55" rx="6" ry="14" fill="#fff" opacity=".22" transform="rotate(-12 47 55)" />
          <ellipse cx="60" cy="74" rx="9" ry="8" fill="url(#hive-hole)" />
          <ellipse cx="58" cy="71" rx="3" ry="2" fill="#fff" opacity=".18" />
        </g>

        {/* two bees on their own orbits */}
        <g className="hive-orbit hive-orbit-a"><Bee x={98} y={48} /></g>
        <g className="hive-orbit hive-orbit-b"><Bee x={22} y={82} flip /></g>
      </svg>
    </button>
  );
}

// ring grooves between the hive's layers: [y, half width]
const RINGS: [number, number][] = [[44, 22], [57, 29], [71, 31], [85, 27]];

export function Bee({ x, y, flip }: { x: number; y: number; flip?: boolean }) {
  return (
    <g transform={`translate(${x} ${y}) scale(${flip ? -1 : 1} 1)`}>
      <g className="hive-bee">
        <ellipse className="hive-wing" cx="-1" cy="-7" rx="5" ry="7" fill="#e8f4ff" opacity=".85" transform="rotate(-25 -1 -7)" />
        <ellipse className="hive-wing hive-wing-b" cx="4" cy="-7" rx="5" ry="7" fill="#e8f4ff" opacity=".7" transform="rotate(20 4 -7)" />
        <ellipse cx="0" cy="0" rx="9" ry="6.5" fill="#ffcc2e" />
        <path d="M-3 -6 Q-1 0 -3 6 M2 -6.2 Q4 0 2 6.2" stroke="#2b2118" strokeWidth="2.6" fill="none" />
        <circle cx="8" cy="-1" r="3.6" fill="#2b2118" />
        <circle cx="9.2" cy="-2" r="1" fill="#fff" />
        <path d="M-9 0 L-12 1" stroke="#2b2118" strokeWidth="1.6" strokeLinecap="round" />
      </g>
    </g>
  );
}
