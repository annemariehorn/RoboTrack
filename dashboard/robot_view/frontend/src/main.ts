// One robot's joints: a live side view of the arm (its pose follows the latest joint angles) and a list of
// every joint's temperature, mean torque and anomaly score. Clicking a joint on the arm or in the list sends
// its id back to the dashboard.
import "./style.css";
import { onRender, setComponentValue, setFrameHeight } from "./streamlit";

type Status = "normal" | "watch" | "alert" | "calibrating" | "offline";

interface Joint {
  id: string;
  name: string;               // "base", "shoulder", ...
  position: number | null;    // degrees
  temp: number | null;        // °C
  torque: number | null;      // N·m, mean over the selected window
  score: number | null;
  status: Status;
}

interface Args {
  robot: string;
  task: string;
  joints: Joint[];
  selected: string;
  threshold: number;
}

type Pt = { x: number; y: number };

const SVG = "http://www.w3.org/2000/svg";
const STATUS_TEXT: Record<Status, string> = {
  normal: "Normal", watch: "Watch", alert: "Alert open", calibrating: "Warming up", offline: "No recent data",
};
const IDS = ["J1", "J2", "J3", "J4", "J5", "J6"];
const J1: Pt = { x: 80, y: 166 };
const J2: Pt = { x: 80, y: 124 };
const UPPER = 110, FORE = 90, WRIST = 37;   // link lengths in the drawing's units
const TWEEN_MS = 1900;                     // a little under the refresh interval, so motion stays continuous

const deg = (a: number) => (a * Math.PI) / 180;
const step = (p: Pt, a: number, len: number): Pt => ({ x: p.x + Math.cos(deg(a)) * len, y: p.y - Math.sin(deg(a)) * len });
const lerp = (p: Pt, q: Pt, t: number): Pt => ({ x: p.x + (q.x - p.x) * t, y: p.y + (q.y - p.y) * t });
const fmt = (v: number | null, digits: number, unit = "") => (v === null ? "–" : `${v.toFixed(digits)}${unit}`);

function el<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {},
                                                   parent?: Element): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  parent?.appendChild(node);
  return node;
}

// ---------------------------------------------------------------- static layout
const root = document.getElementById("root")!;
root.innerHTML = `
  <section class="card arm">
    <div class="title" id="robot"></div>
    <div class="sub" id="task"></div>
    <div class="stage"></div>
  </section>
  <section class="card list" role="group" aria-label="Joints">
    <div class="row head"><span></span><span>Joint</span><span>Temp</span><span>Torque</span><span>Score</span></div>
    <div id="rows"></div>
    <div class="note" id="note"></div>
  </section>`;

const svg = el("svg", { viewBox: "28 30 280 166", role: "img" }, root.querySelector(".stage")!);
el("rect", { x: 40, y: 178, width: 80, height: 10, rx: 3, fill: "#D2D2D7" }, svg);
el("rect", { x: 62, y: 150, width: 36, height: 30, rx: 6, fill: "#E8E8ED" }, svg);
const links = el("polyline", { fill: "none", stroke: "#D2D2D7", "stroke-width": 14, "stroke-linecap": "round",
                               "stroke-linejoin": "round" }, svg);
const gripper = el("path", { fill: "none", stroke: "#AEAEB2", "stroke-width": 4, "stroke-linecap": "round" }, svg);
const selRing = el("circle", { r: 19, fill: "none", stroke: "#0D9488", "stroke-width": 4 }, svg);

const marks: Record<string, { g: SVGGElement; ring: SVGCircleElement; tip: SVGTitleElement }> = {};
for (const id of IDS) {
  const g = el("g", { class: "joint", tabindex: 0, role: "button" }, svg);
  const ring = el("circle", { r: 13, fill: "#FFFFFF", "stroke-width": 3 }, g);
  const text = el("text", { "text-anchor": "middle", y: 4, class: "jlabel" }, g);
  text.textContent = id;
  const tip = el("title", {}, g);
  marks[id] = { g, ring, tip };
}

// ---------------------------------------------------------------- state
let args: Args | null = null;
const shown: Record<string, number> = {};
let from: Record<string, number> = {};
let target: Record<string, number> = {};
let tweenStart = 0;

// The score's own colour: red at or over the alarm level, amber past half of it.
const scoreLevel = (s: number | null, threshold: number) =>
  s === null ? "" : s >= threshold ? "alert" : s >= threshold / 2 ? "watch" : "";

function choose(id: string) {
  if (!args || id === args.selected) return;
  args.selected = id;
  paint();
  setComponentValue({ joint: id, n: Date.now() });   // n makes every click a new value
}
for (const id of IDS) {
  marks[id].g.addEventListener("click", () => choose(id));
  marks[id].g.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") choose(id); });
}

function pose(p: Record<string, number>) {
  const g = (id: string) => p[id] ?? 0;
  const a2 = 36.9 + 0.15 * g("J2");
  const j3 = step(J2, a2, UPPER);
  const a3 = a2 - 61.8 + 0.2 * g("J3");
  const j5 = step(j3, a3, FORE);
  const j4 = lerp(j3, j5, 0.56);
  const a5 = a3 - 28.8 + 0.3 * g("J5");
  const j6 = step(j5, a5, WRIST);
  const at: Record<string, Pt> = { J1, J2, J3: j3, J4: j4, J5: j5, J6: j6 };
  links.setAttribute("points", [J1, J2, j3, j5, j6].map((q) => `${q.x.toFixed(1)},${q.y.toFixed(1)}`).join(" "));
  const tip = step(j6, a5, 24);
  const side = step({ x: 0, y: 0 }, a5 + 90, 10);
  gripper.setAttribute("d", `M${(tip.x - side.x).toFixed(1)} ${(tip.y - side.y).toFixed(1)} ` +
                            `L${(tip.x + side.x).toFixed(1)} ${(tip.y + side.y).toFixed(1)} ` +
                            `M${(tip.x - side.x).toFixed(1)} ${(tip.y - side.y).toFixed(1)} l${(step({ x: 0, y: 0 }, a5, 10).x).toFixed(1)} ${(step({ x: 0, y: 0 }, a5, 10).y).toFixed(1)} ` +
                            `M${(tip.x + side.x).toFixed(1)} ${(tip.y + side.y).toFixed(1)} l${(step({ x: 0, y: 0 }, a5, 10).x).toFixed(1)} ${(step({ x: 0, y: 0 }, a5, 10).y).toFixed(1)}`);
  for (const id of IDS) marks[id].g.setAttribute("transform", `translate(${at[id].x.toFixed(1)} ${at[id].y.toFixed(1)})`);
  if (args) {
    const s = at[args.selected];
    selRing.setAttribute("cx", s.x.toFixed(1));
    selRing.setAttribute("cy", s.y.toFixed(1));
  }
}

const ease = (t: number) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2);

function frame(now: number) {
  const t = Math.min(1, (now - tweenStart) / TWEEN_MS);
  for (const id of Object.keys(target)) shown[id] = from[id] + (target[id] - from[id]) * ease(t);
  pose(shown);
  if (t < 1) requestAnimationFrame(frame);
}

function paint() {
  if (!args) return;
  const a = args;
  document.getElementById("robot")!.textContent = a.robot;
  document.getElementById("task")!.textContent = a.task;
  svg.setAttribute("aria-label", `${a.robot} joints J1 to J6. ` + a.joints.map((j) =>
    `${j.id} ${STATUS_TEXT[j.status].toLowerCase()}`).join(", ") + `. ${a.selected} selected`);
  for (const j of a.joints) {
    const m = marks[j.id];
    if (!m) continue;
    m.ring.setAttribute("class", `ring ${j.status}`);
    m.g.setAttribute("aria-label", `${j.id} ${j.name}, ${STATUS_TEXT[j.status]}`);
    m.tip.textContent = `${j.id} ${j.name} · ${STATUS_TEXT[j.status]} · ${fmt(j.temp, 1, " °C")} · score ${fmt(j.score, 1)}`;
  }
  const rows = document.getElementById("rows")!;
  rows.innerHTML = "";
  for (const j of a.joints) {
    const b = document.createElement("button");
    b.className = `row joint-row${j.id === a.selected ? " sel" : ""}`;
    b.setAttribute("aria-pressed", String(j.id === a.selected));
    b.innerHTML = `<span class="dot ${j.status}" title="${STATUS_TEXT[j.status]}"></span>` +
      `<span class="name">${j.id} ${j.name}</span><span>${fmt(j.temp, 1, " °C")}</span>` +
      `<span>${fmt(j.torque, 1)}</span><span class="score ${scoreLevel(j.score, a.threshold)}">${fmt(j.score, 1)}</span>`;
    b.addEventListener("click", () => choose(j.id));
    rows.appendChild(b);
  }
  document.getElementById("note")!.textContent =
    `Select a joint on the arm or in the list. Alarm at a score of ${a.threshold.toFixed(0)}. ` +
    `Torque is the mean over the selected window, in N·m.`;
}

onRender<Args>((next) => {
  const first = args === null;
  args = next;
  from = { ...shown };
  target = {};
  for (const j of next.joints) {
    if (j.position === null) continue;
    target[j.id] = j.position;
    if (first || from[j.id] === undefined) from[j.id] = j.position;
  }
  for (const id of Object.keys(target)) shown[id] = from[id];
  paint();
  tweenStart = performance.now();
  requestAnimationFrame(frame);
  setFrameHeight(document.body.scrollHeight);
});

window.addEventListener("resize", () => setFrameHeight(document.body.scrollHeight));
pose({});
