/** The 3D hive on the Command Centre: one hexagonal column per group (the hero: one per employee category, HO / Plant /
 * Sales), its height and colour set by that group's attendance; a few labelled columns stand on a ring with their name
 * and percentage above them. Three.js lives only in this lazily loaded chunk. Click a cell to open its people. */
import { useEffect, useRef, useState } from "react";
import {
  AmbientLight, CanvasTexture, CylinderGeometry, DirectionalLight, Group, Mesh, MeshStandardMaterial, PerspectiveCamera, Raycaster, Scene,
  Sprite, SpriteMaterial, SRGBColorSpace, Vector2, WebGLRenderer, type Material,
} from "three";
import { cellColor, cellTitle, type HiveCell } from "./hive";

const R = 1;                                   // hexagon radius
const GAP = 0.12;
const MAX_H = 2.6;

/** Axial hex coordinates in a spiral from the centre, so the lowest attendance (listed first) sits in the middle. */
function spiral(n: number): [number, number][] {
  const out: [number, number][] = [[0, 0]];
  const dirs: [number, number][] = [[1, 0], [0, 1], [-1, 1], [-1, 0], [0, -1], [1, -1]];
  for (let ring = 1; out.length < n; ring++) {
    let q = -ring, r = ring;                   // start at direction 4 scaled
    for (const [dq, dr] of dirs) {
      for (let i = 0; i < ring && out.length < n; i++) {
        out.push([q, r]);
        q += dq; r += dr;
      }
    }
  }
  return out.slice(0, n);
}

/** A few labelled columns (the categories) stand evenly on a ring, so each one passes the front as the hive turns. */
function ring(n: number): [number, number][] {
  const rad = n <= 1 ? 0 : R * 2.3;
  return Array.from({ length: n }, (_, i) => {
    const a = (i / n) * Math.PI * 2 - Math.PI / 2;
    return [Math.cos(a) * rad, Math.sin(a) * rad];
  });
}

/** Name and percentage drawn on a canvas, shown as a sprite that always faces the camera. */
function labelSprite(c: HiveCell): Sprite {
  const cv = document.createElement("canvas");
  cv.width = 256; cv.height = 128;
  const g = cv.getContext("2d");
  if (g) {
    g.textAlign = "center";
    g.fillStyle = "#ffffff";
    g.font = "600 44px system-ui, sans-serif";
    g.fillText(c.label ?? c.name, 128, 50);
    g.fillStyle = "#f5c542";
    g.font = "700 40px system-ui, sans-serif";
    g.fillText(c.value === null ? "–" : `${Math.round(c.value)}%`, 128, 104);
  }
  const tex = new CanvasTexture(cv);
  tex.colorSpace = SRGBColorSpace;
  const sp = new Sprite(new SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  sp.scale.set(1.7, 0.85, 1);
  return sp;
}

export default function HiveScene({ cells, onPick, label }: { cells: HiveCell[]; onPick: (name: string) => void; label: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ x: number; y: number; cell: HiveCell } | null>(null);
  const pick = useRef(onPick);
  pick.current = onPick;

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const renderer = new WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    el.appendChild(renderer.domElement);
    const scene = new Scene();
    const camera = new PerspectiveCamera(38, 1, 0.1, 100);
    scene.add(new AmbientLight(0xffffff, 1.1));
    const sun = new DirectionalLight(0xfff1c9, 2.2);
    sun.position.set(4, 10, 6);
    scene.add(sun);

    const hive = new Group();
    const geo = new CylinderGeometry(R - GAP, R - GAP, 1, 6);
    const labelled = cells.length <= 6 && cells.every((c) => c.label);
    const coords: [number, number][] = labelled ? ring(cells.length)
      : spiral(cells.length).map(([q, r]) => [R * 1.5 * q, R * Math.sqrt(3) * (r + q / 2)]);
    const sprites: Sprite[] = [];
    const meshes: Mesh[] = cells.map((c, i) => {
      const [x, z] = coords[i];
      const h = 0.25 + (MAX_H * Math.max(0, Math.min(100, c.value ?? 0))) / 100;
      const m = new Mesh(geo, new MeshStandardMaterial({ color: cellColor(c.value), roughness: 0.55, metalness: 0.15 }));
      m.scale.set(labelled ? 0.8 : 1, h, labelled ? 0.8 : 1);
      m.position.set(x, h / 2, z);
      m.userData = { cell: c, h };
      hive.add(m);
      if (labelled) {
        const sp = labelSprite(c);
        sp.position.set(x, h + 0.65, z);
        sp.userData = { h };
        hive.add(sp);
        sprites.push(sp);
      }
      return m;
    });
    scene.add(hive);
    // frame the whole hive: its radius on the ground plus the tallest cell, seen from above at an angle
    const reach = Math.max(...meshes.map((m) => Math.hypot(m.position.x, m.position.z)), 0) + R;
    const dist = Math.max(5.2, (reach + MAX_H) * (labelled ? 2.05 : 1.85));
    camera.position.set(0, dist * 0.62, dist * 0.8);
    camera.lookAt(0, MAX_H * 0.3, 0);

    const resize = () => {
      const w = el.clientWidth || 1, h = el.clientHeight || 1;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();

    const ray = new Raycaster();
    const ptr = new Vector2();
    let hover: Mesh | null = null;
    const hit = (e: PointerEvent): Mesh | null => {
      const b = renderer.domElement.getBoundingClientRect();
      ptr.set(((e.clientX - b.left) / b.width) * 2 - 1, -((e.clientY - b.top) / b.height) * 2 + 1);
      ray.setFromCamera(ptr, camera);
      return (ray.intersectObjects(meshes)[0]?.object as Mesh | undefined) ?? null;
    };
    const move = (e: PointerEvent) => {
      const m = hit(e);
      if (m !== hover) {
        if (hover) (hover.material as MeshStandardMaterial).emissive.setHex(0x000000);
        if (m) (m.material as MeshStandardMaterial).emissive.setHex(0x3a2a00);
        hover = m;
      }
      renderer.domElement.style.cursor = m ? "pointer" : "default";
      const b = el.getBoundingClientRect();
      setTip(m ? { x: e.clientX - b.left, y: e.clientY - b.top, cell: m.userData.cell as HiveCell } : null);
    };
    const leave = () => { setTip(null); if (hover) (hover.material as MeshStandardMaterial).emissive.setHex(0x000000); hover = null; };
    const click = (e: PointerEvent) => { const m = hit(e); if (m) pick.current((m.userData.cell as HiveCell).name); };
    renderer.domElement.addEventListener("pointermove", move);
    renderer.domElement.addEventListener("pointerleave", leave);
    renderer.domElement.addEventListener("click", click);

    // grow the cells in, then turn the hive slowly; stop drawing while the tab is hidden
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 900);
      const ease = 1 - Math.pow(1 - t, 3);
      for (const m of meshes) {
        const h = (m.userData.h as number) * ease + 0.001;
        m.scale.y = h;
        m.position.y = h / 2;
      }
      for (const sp of sprites) sp.position.y = (sp.userData.h as number) * ease + 0.65;
      hive.rotation.y = (now - start) / 14000;
      renderer.render(scene, camera);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      ro.disconnect();
      renderer.domElement.removeEventListener("pointermove", move);
      renderer.domElement.removeEventListener("pointerleave", leave);
      renderer.domElement.removeEventListener("click", click);
      geo.dispose();
      for (const m of meshes) (m.material as Material).dispose();
      for (const sp of sprites) { sp.material.map?.dispose(); sp.material.dispose(); }
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, [cells]);

  return (
    <div className="hive-3d" ref={host} role="img" aria-label={`${label}. ${cells.map(cellTitle).join("; ")}`}>
      {tip && (
        <div className="hive-tip" style={{ left: tip.x, top: tip.y }}>
          <strong>{tip.cell.name}</strong>
          <span>{tip.cell.value === null ? "no attendance counted" : `${tip.cell.value}% attendance`} · {tip.cell.employees} people</span>
          {tip.cell.note && <span>{tip.cell.note}</span>}
        </div>
      )}
    </div>
  );
}
