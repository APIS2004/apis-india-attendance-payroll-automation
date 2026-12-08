/**
 * APISIQ's welcome mark: a slowly turning honeycomb of golden hexagonal cells (Three.js). It spins faster while APISIQ
 * is thinking and follows the pointer a little. Three.js lives only in this lazily loaded chunk; without WebGL, or for
 * people who ask for reduced motion, the flat SVG mark is shown instead.
 */
import { useEffect, useRef } from "react";
import {
  AmbientLight, CylinderGeometry, DirectionalLight, Group, Mesh, MeshStandardMaterial, PerspectiveCamera, PointLight, Scene,
  WebGLRenderer,
} from "three";

const CELLS: [number, number][] = [[0, 0], [1, 0], [0, 1], [-1, 1], [-1, 0], [0, -1], [1, -1],
  [2, -1], [1, 1], [-1, 2], [-2, 1], [-1, -1], [1, -2]];

export default function HiveOrb({ thinking = false, size = 220 }: { thinking?: boolean; size?: number }) {
  const host = useRef<HTMLDivElement>(null);
  const speed = useRef(thinking ? 1.6 : 0.35);
  speed.current = thinking ? 1.6 : 0.35;

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let renderer: WebGLRenderer;
    try {
      renderer = new WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      return;                                            // no WebGL: the CSS fallback behind the canvas stays visible
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(size, size);
    el.appendChild(renderer.domElement);
    el.classList.add("ai-orb-live");

    const scene = new Scene();
    const camera = new PerspectiveCamera(34, 1, 0.1, 100);
    camera.position.set(0, 5.2, 7.4);
    camera.lookAt(0, 0, 0);
    scene.add(new AmbientLight(0xffffff, 0.9));
    const sun = new DirectionalLight(0xfff1c9, 2.4);
    sun.position.set(3, 8, 5);
    scene.add(sun);
    const glow = new PointLight(0xffb020, 18, 12);
    glow.position.set(0, 2.2, 0);
    scene.add(glow);

    const hive = new Group();
    const geo = new CylinderGeometry(0.5, 0.5, 1, 6);
    const mats = [new MeshStandardMaterial({ color: 0xf5b800, metalness: 0.35, roughness: 0.35 }),
                  new MeshStandardMaterial({ color: 0xf2a72b, metalness: 0.3, roughness: 0.45 }),
                  new MeshStandardMaterial({ color: 0x14213d, metalness: 0.2, roughness: 0.6 })];
    const cells = CELLS.map(([q, r], i) => {
      const m = new Mesh(geo, mats[i === 0 ? 2 : i % 2]);
      m.position.set(0.95 * (q + r / 2) * 1.05, 0, 0.95 * r * 0.91);
      m.scale.y = i === 0 ? 1.4 : 0.5 + ((i * 37) % 10) / 14;
      m.position.y = m.scale.y / 2 - 0.5;
      m.userData.phase = i * 0.7;
      m.userData.base = m.scale.y;
      hive.add(m);
      return m;
    });
    scene.add(hive);

    let tiltX = 0, tiltY = 0;
    const onMove = (e: PointerEvent) => {
      const r = el.getBoundingClientRect();
      tiltY = ((e.clientX - r.left) / r.width - 0.5) * 0.5;
      tiltX = ((e.clientY - r.top) / r.height - 0.5) * 0.3;
    };
    window.addEventListener("pointermove", onMove);

    let raf = 0, last = performance.now(), t = 0;
    const frame = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      t += dt;
      hive.rotation.y += dt * speed.current;
      hive.rotation.x += (tiltX - hive.rotation.x) * 0.05;
      hive.rotation.z += (tiltY * 0.4 - hive.rotation.z) * 0.05;
      for (const c of cells) {
        const s = c.userData.base * (1 + Math.sin(t * (speed.current > 1 ? 5 : 1.6) + c.userData.phase) * 0.12);
        c.scale.y = s;
        c.position.y = s / 2 - 0.5;
      }
      renderer.render(scene, camera);
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("pointermove", onMove);
      geo.dispose();
      mats.forEach((m) => m.dispose());
      renderer.dispose();
      renderer.domElement.remove();
      el.classList.remove("ai-orb-live");
    };
  }, [size]);

  return <div ref={host} className="ai-orb-canvas" style={{ width: size, height: size }} aria-hidden="true" />;
}
