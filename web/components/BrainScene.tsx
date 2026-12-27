"use client";

// The brain in space: a slowly turning constellation of notes, drawn with three.js. The points, lines
// and dust are WebGL; names, folder marks and everything that can be clicked are ordinary elements laid
// over the canvas and moved every frame, so they stay sharp, selectable and testable. Without WebGL the
// overlay alone still shows the brain.

import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef } from "react";
import { areaSlot, type BrainGraph } from "@/lib/graph";
import { arc, type Space } from "@/lib/graph3d";

export type SceneHandle = { zoomBy: (factor: number) => void; setZoom: (k: number) => void; fit: () => void };

type Props = {
  graph: BrainGraph;
  space: Space;
  selected: string | null;
  active: string | null; // hovered or selected: its lines are drawn bright
  focus: Set<string> | null; // when set, everything else steps back
  labelled: Set<string>;
  showLinks?: boolean; // when false, hides ambient cross-links until a node is hovered/selected
  leaderTo: { x: number; y: number } | null; // where the line from the selected point ends
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
  onPointer: (x: number, y: number) => void;
  onZoom: (k: number) => void;
};

const MAX_DOM_NOTES = 700; // above this, only folders and highlighted notes get an element
const FOV = 38;

function mulberry(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const BrainScene = forwardRef<SceneHandle, Props>(function BrainScene(props, ref) {
  const { graph, space, selected, active, focus, labelled, onSelect, onHover } = props;
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const leader = useRef<SVGPathElement>(null);
  const els = useRef(new Map<string, HTMLElement>());
  const live = useRef(props); // what the frame loop reads: always the latest props
  live.current = props;
  const cam = useRef({ theta: 0.6, phi: 1.2, k: 1, goalTheta: 0.6, goalPhi: 1.2, goalK: 1, idle: 0, moved: false });
  const dirty = useRef({ colors: true, active: true });

  useImperativeHandle(ref, () => {
    const set = (k: number) => {
      cam.current.goalK = Math.min(6, Math.max(0.5, k));
      cam.current.idle = 0;
      live.current.onZoom(cam.current.goalK);
    };
    return {
      zoomBy: (f) => set(cam.current.goalK * f),
      setZoom: set,
      fit: () => {
        cam.current.goalTheta = 0.6;
        cam.current.goalPhi = 1.2;
        set(1);
      },
    };
  }, []);

  useEffect(() => {
    dirty.current.colors = true;
  }, [focus, selected, props.showLinks]);
  useEffect(() => {
    dirty.current.active = true;
  }, [active, space]);

  // Which nodes exist as elements. Folders always; notes while the brain is small, else the lit ones.
  const shown = useMemo(() => {
    const notes = space.nodes.filter((n) => n.kind === "note");
    if (notes.length <= MAX_DOM_NOTES) return space.nodes;
    return space.nodes.filter((n) => n.kind !== "note" || n.id === selected || labelled.has(n.id));
  }, [space, selected, labelled]);

  useEffect(() => {
    const host = box.current;
    if (!host) return;
    let stop = false;
    let frame = 0;
    const cleanup: (() => void)[] = [];
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const c = cam.current;
    const size = { w: host.clientWidth || 1, h: host.clientHeight || 1 };

    // ---- pointer: drag turns the brain, wheel and pinch zoom it
    const pointers = new Map<number, { x: number; y: number }>();
    let pinch = 0;
    const down = (e: PointerEvent) => {
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      c.moved = false;
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = Math.hypot(a.x - b.x, a.y - b.y);
      }
    };
    const move = (e: PointerEvent) => {
      live.current.onPointer(e.clientX / size.w, e.clientY / size.h);
      const p = pointers.get(e.pointerId);
      if (!p) return;
      if (pointers.size === 2) {
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch > 0) {
          c.goalK = Math.min(6, Math.max(0.5, (c.goalK * d) / pinch));
          live.current.onZoom(c.goalK);
        }
        pinch = d;
        c.moved = true;
        return;
      }
      const dx = e.clientX - p.x;
      const dy = e.clientY - p.y;
      if (!c.moved && Math.hypot(dx, dy) < 4) return;
      c.moved = true;
      c.idle = 0;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      c.goalTheta -= dx * 0.006;
      c.goalPhi = Math.min(2.6, Math.max(0.5, c.goalPhi - dy * 0.006));
    };
    const up = (e: PointerEvent) => {
      const had = pointers.delete(e.pointerId);
      pinch = 0;
      // A plain click on empty space lets go of the selection.
      if (had && !c.moved && e.target === host) live.current.onSelect(null);
    };
    const wheel = (e: WheelEvent) => {
      c.goalK = Math.min(6, Math.max(0.5, c.goalK * Math.exp(-e.deltaY * 0.0015)));
      c.idle = 0;
      live.current.onZoom(c.goalK);
    };
    host.addEventListener("pointerdown", down);
    host.addEventListener("pointermove", move);
    host.addEventListener("pointerup", up);
    host.addEventListener("pointercancel", up);
    host.addEventListener("wheel", wheel, { passive: true });
    cleanup.push(() => {
      host.removeEventListener("pointerdown", down);
      host.removeEventListener("pointermove", move);
      host.removeEventListener("pointerup", up);
      host.removeEventListener("pointercancel", up);
      host.removeEventListener("wheel", wheel);
    });

    (async () => {
      const THREE = await import("three");
      if (stop) return;
      const css = () => {
        const style = getComputedStyle(host);
        const ink = new THREE.Color(style.getPropertyValue("--ink").trim() || "#e9e3d6");
        const areas = [
          ink,
          ...[1, 2, 3, 4, 5, 6, 7, 8].map((i) => {
            const v = style.getPropertyValue(`--area-${i}`).trim();
            return v ? new THREE.Color(v) : ink;
          }),
        ];
        return {
          ink,
          paper: new THREE.Color(style.getPropertyValue("--paper").trim() || "#141311"),
          areas,
        };
      };
      let tone = css();

      const v0 = new THREE.Vector3();
      const camera = new THREE.PerspectiveCamera(FOV, size.w / size.h, 1, 20000);
      const scene = new THREE.Scene();
      const world = new THREE.Group();
      scene.add(world);
      const base = (space.radius * 1.2) / Math.tan((FOV * Math.PI) / 360); // distance that fits the brain
      const fog = new THREE.Fog(tone.paper, base - space.radius * 0.6, base + space.radius * 2.6);
      scene.fog = fog;

      let renderer: import("three").WebGLRenderer | null = null;
      try {
        renderer = new THREE.WebGLRenderer({ canvas: canvas.current!, antialias: true, alpha: true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.setSize(size.w, size.h, false);
      } catch {
        renderer = null; // no WebGL: the overlay draws the notes itself
      }
      host.dataset.gl = renderer ? "true" : "false";

      // ---- notes as points, in two sizes
      const notes = space.nodes.filter((n) => n.kind === "note");
      const cloud = (list: typeof notes, px: number) => {
        const geometry = new THREE.BufferGeometry();
        geometry.setAttribute(
          "position",
          new THREE.Float32BufferAttribute(
            list.flatMap((n) => [n.x, n.y, n.z]),
            3,
          ),
        );
        geometry.setAttribute("color", new THREE.Float32BufferAttribute(new Float32Array(list.length * 3), 3));
        const material = new THREE.PointsMaterial({ size: px, vertexColors: true, sizeAttenuation: true, fog: true });
        world.add(new THREE.Points(geometry, material));
        return { list, geometry, material };
      };
      const clouds = [
        cloud(
          notes.filter((n) => n.links < 2),
          9,
        ),
        cloud(
          notes.filter((n) => n.links >= 2),
          13,
        ),
      ];

      // ---- lines: the folder tree, the links between notes, and the bright ones of the active note
      const line = (points: number[], opacity: number) => {
        const geometry = new THREE.BufferGeometry();
        geometry.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
        const material = new THREE.LineBasicMaterial({ color: tone.ink, transparent: true, opacity, fog: true });
        const object = new THREE.LineSegments(geometry, material);
        world.add(object);
        return { geometry, material, object, opacity };
      };
      const segments = (strip: number[]) => {
        const out: number[] = [];
        for (let i = 0; i + 5 < strip.length; i += 3) out.push(...strip.slice(i, i + 6));
        return out;
      };
      const tree: number[] = [];
      const links: number[] = [];
      for (const e of graph.edges) {
        const a = space.byId.get(e.source);
        const b = space.byId.get(e.target);
        if (!a || !b) continue;
        if (e.kind === "contains") tree.push(a.x, a.y, a.z, b.x, b.y, b.z);
        else links.push(...segments(arc(a, b)));
      }
      const treeLines = line(tree, 0.24);
      const linkLines = line(links, 0.09);
      const activeLines = line([], 0.95);
      host.dataset.links = String(graph.edges.filter((e) => e.kind === "link").length);

      // ---- dust: a little haze, so the brain sits in a space
      const random = mulberry(7);
      const dust: number[] = [];
      for (let i = 0; i < 900; i++) {
        const r = space.radius * (0.4 + 2.2 * Math.cbrt(random()));
        const p = [random() * 2 - 1, random() * 2 - 1, random() * 2 - 1];
        const l = Math.hypot(p[0], p[1], p[2]) || 1;
        dust.push((p[0] / l) * r, (p[1] / l) * r, (p[2] / l) * r);
      }
      const dustGeometry = new THREE.BufferGeometry();
      dustGeometry.setAttribute("position", new THREE.Float32BufferAttribute(dust, 3));
      const dustMaterial = new THREE.PointsMaterial({
        size: 2.2,
        color: tone.ink,
        transparent: true,
        opacity: 0.32,
        fog: true,
      });
      world.add(new THREE.Points(dustGeometry, dustMaterial));

      const paint = () => {
        const { focus: f, selected: s, showLinks = true } = live.current;
        for (const { list, geometry } of clouds) {
          const color = geometry.getAttribute("color") as import("three").BufferAttribute;
          list.forEach((n, i) => {
            // The selected note is drawn by the overlay, in the accent colour.
            const a = n.id === s ? 0 : f ? (f.has(n.id) ? 1 : 0.16) : 0.88;
            const c = tone.areas[areaSlot(n.area)] ?? tone.ink;
            color.setXYZ(
              i,
              tone.paper.r + (c.r - tone.paper.r) * a,
              tone.paper.g + (c.g - tone.paper.g) * a,
              tone.paper.b + (c.b - tone.paper.b) * a,
            );
          });
          color.needsUpdate = true;
        }
        treeLines.material.opacity = f ? 0.08 : treeLines.opacity;
        linkLines.material.opacity = !showLinks ? 0 : f ? 0.04 : linkLines.opacity;
      };
      const lightUp = () => {
        const id = live.current.active;
        const points: number[] = [];
        let count = 0;
        if (id) {
          for (const e of graph.edges) {
            if (e.source !== id && e.target !== id) continue;
            const a = space.byId.get(e.source);
            const b = space.byId.get(e.target);
            if (!a || !b) continue;
            if (e.kind === "contains") points.push(a.x, a.y, a.z, b.x, b.y, b.z);
            else {
              points.push(...segments(arc(a, b)));
              count++;
            }
          }
        }
        activeLines.geometry.setAttribute("position", new THREE.Float32BufferAttribute(points, 3));
        host.dataset.activeLinks = String(count);
      };

      const scheme = matchMedia("(prefers-color-scheme: dark)");
      const retone = () => {
        tone = css();
        fog.color = tone.paper;
        for (const l of [treeLines, linkLines, activeLines]) l.material.color = tone.ink;
        dustMaterial.color = tone.ink;
        dirty.current.colors = true;
      };
      scheme.addEventListener("change", retone);
      window.addEventListener("sumiq-theme-change", retone);
      cleanup.push(() => {
        scheme.removeEventListener("change", retone);
        window.removeEventListener("sumiq-theme-change", retone);
      });

      // The brain sits a little above the middle: the name of what is selected stands below it.
      const frameView = () => {
        camera.aspect = size.w / size.h;
        camera.setViewOffset(size.w, size.h, 0, Math.round(size.h * (size.w < 768 ? 0.13 : 0.05)), size.w, size.h);
        camera.updateProjectionMatrix();
      };
      frameView();
      const observer = new ResizeObserver(() => {
        size.w = host.clientWidth || 1;
        size.h = host.clientHeight || 1;
        frameView();
        renderer?.setSize(size.w, size.h, false);
      });
      observer.observe(host);
      cleanup.push(() => observer.disconnect());

      // With nothing selected the view rests on the middle of all notes, not on the root.
      const centre = new THREE.Vector3();
      for (const n of space.nodes) centre.add(v0.set(n.x, n.y, n.z));
      if (space.nodes.length) centre.divideScalar(space.nodes.length).multiplyScalar(0.6);
      const target = centre.clone();
      const goal = new THREE.Vector3();
      const v = new THREE.Vector3();
      let grow = reduced ? 1 : 0.55; // the brain opens up when it first appears
      let last = performance.now();
      if (reduced) {
        c.theta = c.goalTheta;
        c.phi = c.goalPhi;
        c.k = c.goalK;
      }

      const tick = (now: number) => {
        if (stop) return;
        frame = requestAnimationFrame(tick);
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        const state = live.current;
        const ease = reduced ? 1 : 1 - Math.exp(-dt * 4.5);

        c.idle += dt;
        if (!reduced && pointers.size === 0 && c.idle > 1.5 && !state.selected) c.goalTheta += dt * 0.045;
        c.theta += (c.goalTheta - c.theta) * ease;
        c.phi += (c.goalPhi - c.phi) * ease;
        c.k += (c.goalK - c.k) * ease;
        grow += (1 - grow) * (reduced ? 1 : 1 - Math.exp(-dt * 2.2));
        world.scale.setScalar(grow);

        // Selecting a note brings it towards the middle of the view.
        const chosen = state.selected ? space.byId.get(state.selected) : null;
        if (chosen) goal.set(chosen.x * 0.55, chosen.y * 0.55, chosen.z * 0.55);
        else goal.copy(centre);
        target.lerp(goal, ease);

        const dist = base / Math.min(1, camera.aspect * 1.3) / c.k; // upright screens: fit the width
        // The haze starts just in front of the brain and swallows what lies far behind it.
        fog.near = Math.max(1, dist - space.radius * 0.6);
        fog.far = dist + space.radius * 2.6;
        camera.position.set(
          target.x + dist * Math.sin(c.phi) * Math.sin(c.theta),
          target.y + dist * Math.cos(c.phi),
          target.z + dist * Math.sin(c.phi) * Math.cos(c.theta),
        );
        camera.lookAt(target);
        camera.updateMatrixWorld();

        if (dirty.current.colors) {
          paint();
          dirty.current.colors = false;
        }
        if (dirty.current.active) {
          lightUp();
          dirty.current.active = false;
        }
        renderer?.render(scene, camera);

        // Move every overlay element to where its note is on screen.
        let anchor: { x: number; y: number } | null = null;
        for (const [id, el] of els.current) {
          const n = space.byId.get(id);
          if (!n) continue;
          v.set(n.x * grow, n.y * grow, n.z * grow).project(camera);
          const visible = v.z > -1 && v.z < 1;
          const x = Math.round((v.x * 0.5 + 0.5) * size.w);
          const y = Math.round((-v.y * 0.5 + 0.5) * size.h);
          el.style.transform = `translate3d(${x}px, ${y}px, 0)`;
          el.style.visibility = visible ? "visible" : "hidden";
          // Far points are fainter, like in the fog of the scene.
          el.style.setProperty("--depth", String(Math.min(1, Math.max(0.35, 1.7 - v.z * v.z * 1.1))));
          if (id === state.selected && visible) anchor = { x, y };
        }
        if (leader.current) {
          const to = state.leaderTo;
          if (anchor && to) {
            const elbow = to.x + Math.min(240, Math.round(size.w * 0.45));
            leader.current.setAttribute("d", `M${anchor.x},${anchor.y} L${elbow},${to.y} L${to.x},${to.y}`);
          } else leader.current.setAttribute("d", "");
        }
        host.dataset.ready = "true";
      };
      frame = requestAnimationFrame(tick);

      cleanup.push(() => {
        for (const { geometry, material } of clouds) {
          geometry.dispose();
          material.dispose();
        }
        for (const l of [treeLines, linkLines, activeLines]) {
          l.geometry.dispose();
          l.material.dispose();
        }
        dustGeometry.dispose();
        dustMaterial.dispose();
        renderer?.dispose();
      });
    })();

    return () => {
      stop = true;
      cancelAnimationFrame(frame);
      for (const fn of cleanup) fn();
    };
  }, [graph, space]);

  return (
    <div className="hud-scene" ref={box}>
      <canvas
        ref={canvas}
        role="img"
        aria-label={`Map of the brain: ${space.nodes.filter((n) => n.kind === "note").length} notes, ${graph.edges.filter((e) => e.kind === "link").length} links`}
      />
      <svg className="hud-lines" aria-hidden>
        <path className="hud-leader" ref={leader} />
      </svg>
      {shown.map((n, i) => {
        const lit = !!focus?.has(n.id);
        const label = labelled.has(n.id) && n.id !== selected;
        return (
          <button
            key={n.id}
            ref={(el) => {
              if (el) els.current.set(n.id, el);
              else els.current.delete(n.id);
            }}
            className={`hud-node ${n.kind}${focus ? (lit ? " lit" : " dim") : ""}${n.id === selected ? " selected" : ""}`}
            style={{ ["--i" as string]: Math.min(i, 60) }}
            data-node={n.id}
            data-area={areaSlot(n.area)}
            tabIndex={-1}
            aria-label={n.title}
            onClick={(e) => {
              e.stopPropagation();
              if (!cam.current.moved) onSelect(n.id);
            }}
            onPointerEnter={() => onHover(n.id)}
            onPointerLeave={() => onHover(null)}
          >
            <i className="mark" />
            {label && <span className="label">{n.title.length > 30 ? `${n.title.slice(0, 28)}…` : n.title}</span>}
          </button>
        );
      })}
    </div>
  );
});
