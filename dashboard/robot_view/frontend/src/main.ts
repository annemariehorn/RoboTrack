// Live side view of one robot arm. The pose follows the latest joint angles, each joint ring
// shows its anomaly status, and clicking a joint sends its id back to the dashboard.
import "./style.css";
import { onRender, setComponentValue, setFrameHeight } from "./streamlit";

interface Joint {
  id: string;
  position: number | null;
  temp: number | null;
  vibration: number | null;
  score: number | null;
  anomaly: boolean;       // an alert is open (vibration model or fault classifier)
  calibrating: boolean;
  elevated?: boolean;     // either detector is past half its alert level
  cause?: string | null;  // classifier's most likely fault, when it sees one
  confidence?: number | null;
  mlReady?: boolean;
}

interface Args {
  robot: string;
  task: string;
  joints: Joint[];
  selected: string;
  threshold: number;
}

type Pt = { x: number; y: number };
type Status = "normal" | "elevated" | "anomaly" | "calibrating" | "offline";

const NAMES: Record<string, string> = {
  J1: "Base rotation", J2: "Shoulder", J3: "Elbow", J4: "Forearm roll", J5: "Wrist", J6: "Tool flange",
};
const STATUS_TEXT: Record<Status, string> = {
  normal: "Normal", elevated: "Watch", anomaly: "Alert open", calibrating: "Calibrating", offline: "No data",
};
const HUB_R: Record<string, number> = { J1: 13, J2: 30, J3: 26, J4: 16, J5: 19, J6: 13 };
const LABEL_AT: Record<string, Pt> = {                // label offset from each joint
  J1: { x: 0, y: 32 }, J2: { x: -52, y: 5 }, J3: { x: -2, y: -44 }, J4: { x: 0, y: -30 },
  J5: { x: 4, y: -36 }, J6: { x: 40, y: -16 },
};
const SVG = "http://www.w3.org/2000/svg";
const BASE: Pt = { x: 200, y: 318 };       // shoulder joint (J2) position
const UPPER = 172, FORE = 160, WRIST = 40;
const TWEEN_MS = 1900;                      // a little under the 2 s update interval: motion stays continuous

const deg = (a: number) => (a * Math.PI) / 180;
const dir = (a: number): Pt => ({ x: Math.cos(deg(a)), y: -Math.sin(deg(a)) });
const add = (p: Pt, d: Pt, k = 1): Pt => ({ x: p.x + d.x * k, y: p.y + d.y * k });
const fmt = (v: number | null, digits: number, unit: string) => (v === null ? "–" : `${v.toFixed(digits)} ${unit}`);

function el<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {},
                                                   parent?: Element): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  parent?.appendChild(node);
  return node;
}

function status(j: Joint | undefined, threshold: number): Status {
  if (!j || j.position === null) return "offline";
  if (j.calibrating || j.score === null) return "calibrating";
  if (j.anomaly) return "anomaly";
  return j.elevated || j.score >= threshold * 0.5 ? "elevated" : "normal";
}

// ---------------------------------------------------------------- static drawing
const root = document.getElementById("root")!;
root.innerHTML = `
  <div class="head"><div><b id="robot"></b><span id="task"></span></div><span class="hint">Tap a joint to inspect it</span></div>
  <div class="stage"></div>
  <div class="readout">
    <div class="who"><span class="jid" id="jid"></span><span id="jname"></span><span class="pill" id="pill"></span></div>
    <div class="cause" id="cause"></div>
    <div class="nums">
      <div><span>Angle</span><b id="vpos"></b></div>
      <div><span>Motor temp</span><b id="vtemp"></b></div>
      <div><span>Vibration</span><b id="vvib"></b></div>
      <div class="score"><span>Anomaly score</span><b id="vscore"></b><i><em id="bar"></em><s id="mark"></s></i></div>
    </div>
  </div>`;
const svg = el("svg", { viewBox: "10 66 500 384", role: "img", "aria-label": "Live robot arm diagram" },
               root.querySelector(".stage")!);
const defs = el("defs", {}, svg);
const paint = el("linearGradient", { id: "paint", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
el("stop", { offset: 0, "stop-color": "#F7D352" }, paint);
el("stop", { offset: 1, "stop-color": "#D79E0E" }, paint);
const hz = el("pattern", { id: "hz", width: 12, height: 12, patternUnits: "userSpaceOnUse",
                            patternTransform: "rotate(45)" }, defs);
el("rect", { width: 12, height: 12, fill: "#151515" }, hz);
el("rect", { width: 6, height: 12, fill: "#E8C21C" }, hz);

el("ellipse", { cx: 200, cy: 437, rx: 175, ry: 14, fill: "#000", opacity: 0.55 }, svg);
for (const x of [36, 330]) el("rect", { x, y: 414, width: 54, height: 18, rx: 7, fill: "#1d1d1d" }, svg);
el("rect", { x: 56, y: 400, width: 288, height: 30, rx: 14, fill: "#3b3b3b" }, svg);
el("rect", { x: 62, y: 418, width: 276, height: 7, rx: 3.5, fill: "url(#hz)" }, svg);
el("rect", { x: 92, y: 392, width: 216, height: 12, rx: 6, fill: "#202020" }, svg);
for (const x of [112, 150, 250, 288]) el("circle", { cx: x, cy: 398, r: 3, fill: "#8a8a84" }, svg);

const cables = el("path", { fill: "none", stroke: "#141414", "stroke-width": 11, "stroke-linecap": "round" }, svg);
const cable2 = el("path", { fill: "none", stroke: "#2b2b2b", "stroke-width": 5, "stroke-linecap": "round" }, svg);
el("rect", { x: 128, y: 334, width: 144, height: 62, rx: 22, fill: "url(#paint)" }, svg);              // base drum
el("rect", { x: 102, y: 356, width: 26, height: 30, rx: 6, fill: "#1d1d1d" }, svg);                    // control box
el("rect", { x: 106, y: 348, width: 18, height: 10, rx: 3, fill: "#E9BE1C" }, svg);
el("circle", { cx: 252, cy: 380, r: 3.5, fill: "#5BD67D", class: "led" }, svg);
el("rect", { x: 152, y: 282, width: 96, height: 70, rx: 30, fill: "url(#paint)" }, svg);              // shoulder
const j1Dial = el("g", {}, svg);
el("circle", { cx: 0, cy: 0, r: 13, fill: "#1b1b1b" }, j1Dial);
el("line", { x1: 0, y1: 0, x2: 0, y2: -9, stroke: "#E8E145", "stroke-width": 3, "stroke-linecap": "round" }, j1Dial);

const upper = el("path", { fill: "none", stroke: "url(#paint)", "stroke-width": 50, "stroke-linecap": "round" }, svg);
const upperHi = el("path", { fill: "none", stroke: "#FFE89A", "stroke-width": 8, "stroke-linecap": "round",
                             opacity: 0.4 }, svg);
const fore = el("path", { fill: "none", stroke: "url(#paint)", "stroke-width": 38, "stroke-linecap": "round" }, svg);
const foreHi = el("path", { fill: "none", stroke: "#FFE89A", "stroke-width": 6, "stroke-linecap": "round",
                            opacity: 0.4 }, svg);
const j4Band = el("rect", { x: -7, y: -22, width: 14, height: 44, rx: 4, fill: "#1b1b1b" }, svg);
const wristLink = el("path", { fill: "none", stroke: "url(#paint)", "stroke-width": 28, "stroke-linecap": "round" }, svg);
const gripper = el("g", {}, svg);
el("rect", { x: -2, y: -9, width: 12, height: 18, rx: 3, fill: "#1b1b1b" }, gripper);                // J6 flange
el("rect", { x: 10, y: -20, width: 16, height: 40, rx: 5, fill: "#242424" }, gripper);
for (const s of [-1, 1]) {                                                                   // open two-jaw claw
  el("path", { d: `M20 ${s * 12} L40 ${s * 27} L60 ${s * 21} L66 ${s * 9}`, fill: "none", stroke: "#2c2c2c",
               "stroke-width": 8, "stroke-linecap": "round", "stroke-linejoin": "round" }, gripper);
  el("circle", { cx: 40, cy: s * 27, r: 3.4, fill: "#8a8a84" }, gripper);
  el("circle", { cx: 66, cy: s * 9, r: 3.4, fill: "#b9b9b2" }, gripper);
}

// one hub per planar joint, plus status ring, selection ring, label and hit target for all six joints
const hubs: Record<string, SVGGElement> = {};
for (const id of ["J2", "J3", "J5"]) {
  const g = el("g", {}, svg);
  const r = HUB_R[id];
  el("circle", { r, fill: "url(#paint)" }, g);
  el("circle", { r: r * 0.66, fill: "none", stroke: "#2a2a2a", "stroke-width": 3.4, "stroke-linecap": "round",
                 "stroke-dasharray": `0.1 ${((2 * Math.PI * r * 0.66) / 10 - 0.1).toFixed(2)}` }, g);
  el("circle", { r: r * 0.34, fill: "#1b1b1b" }, g);
  el("line", { x1: 0, y1: 0, x2: 0, y2: -r * 0.3, stroke: "#E8E145", "stroke-width": 2.4, "stroke-linecap": "round",
               class: "tick" }, g);
  hubs[id] = g;
}
const overlay = el("g", {}, svg);
const marks: Record<string, { ring: SVGCircleElement; sel: SVGCircleElement; label: SVGTextElement;
                              hit: SVGCircleElement; tip: SVGTitleElement }> = {};
for (const id of Object.keys(NAMES)) {
  const r = HUB_R[id] + 7;
  const ring = el("circle", { r, fill: "none", "stroke-width": 3, class: "ring" }, overlay);
  const sel = el("circle", { r: r + 7, fill: "none", stroke: "#E8E145", "stroke-width": 1.6,
                             "stroke-dasharray": "5 5", class: "sel" }, overlay);
  const label = el("text", { class: "label", "text-anchor": "middle" }, overlay);
  label.textContent = id;
  const hit = el("circle", { r: Math.max(r + 6, 22), fill: "transparent", class: "hit", tabindex: 0,
                             role: "button", "aria-label": `${id} ${NAMES[id]}` }, overlay);
  const tip = el("title", {}, hit);
  marks[id] = { ring, sel, label, hit, tip };
}

// ---------------------------------------------------------------- state and animation
let args: Args | null = null;
const shown: Record<string, number> = {};     // angle currently drawn, per joint
let from: Record<string, number> = {};
let target: Record<string, number> = {};
let tweenStart = 0;

for (const [id, { hit }] of Object.entries(marks)) {
  const choose = () => {
    if (!args) return;
    args.selected = id;
    paintStatus();
    setComponentValue({ joint: id, n: Date.now() });   // n makes every click a new value
  };
  hit.addEventListener("click", choose);
  hit.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter") choose(); });
}

function pose(p: Record<string, number>) {
  const g = (id: string) => p[id] ?? 0;
  const a2 = 100 + 0.35 * g("J2");
  const j3 = add(BASE, dir(a2), UPPER);
  const a3 = a2 - 104 + 0.42 * g("J3");
  const j5 = add(j3, dir(a3), FORE);
  const a5 = a3 - 48 + 0.6 * g("J5");
  const j6 = add(j5, dir(a5), WRIST);
  const j4 = add(j3, dir(a3), FORE * 0.45);

  // S-curve: bows forward low on the arm and back near the elbow
  const c1 = add(add(BASE, dir(a2), UPPER * 0.38), dir(a2 - 90), 22);
  const c2 = add(add(j3, dir(a2), -UPPER * 0.38), dir(a2 + 90), 20);
  const upperD = `M${BASE.x} ${BASE.y} C${c1.x} ${c1.y} ${c2.x} ${c2.y} ${j3.x} ${j3.y}`;
  upper.setAttribute("d", upperD);
  upperHi.setAttribute("d", upperD);
  upperHi.setAttribute("transform", `translate(${(dir(a2 + 90).x * 13).toFixed(1)} ${(dir(a2 + 90).y * 13).toFixed(1)})`);
  const fc = add(add(j3, dir(a3), FORE * 0.5), dir(a3 + 90), 8);
  const foreD = `M${j3.x} ${j3.y} Q${fc.x} ${fc.y} ${j5.x} ${j5.y}`;
  fore.setAttribute("d", foreD);
  foreHi.setAttribute("d", foreD);
  foreHi.setAttribute("transform", `translate(${(dir(a3 + 90).x * 10).toFixed(1)} ${(dir(a3 + 90).y * 10).toFixed(1)})`);
  wristLink.setAttribute("d", `M${j5.x} ${j5.y} L${j6.x} ${j6.y}`);
  j4Band.setAttribute("transform", `translate(${j4.x} ${j4.y}) rotate(${-a3})`);
  gripper.setAttribute("transform", `translate(${j6.x} ${j6.y}) rotate(${-a5})`);

  // cable bundle runs from the base, behind the shoulder, up the back of the arm to the elbow
  const back = dir(a2 + 90);
  const k1 = add(add(BASE, dir(a2), UPPER * 0.3), back, 46);
  const k2 = add(add(j3, dir(a2), -UPPER * 0.25), back, 44);
  const cab = `M150 360 C118 320 ${k1.x} ${k1.y} ${k1.x} ${k1.y - 10} S ${k2.x} ${k2.y} ${j3.x - 6} ${j3.y - 14}`;
  cables.setAttribute("d", cab);
  cable2.setAttribute("d", cab);
  cable2.setAttribute("transform", "translate(4 2)");

  const at: Record<string, Pt> = { J1: { x: 200, y: 366 }, J2: BASE, J3: j3, J4: j4, J5: j5,
                                   J6: add(j6, dir(a5), 6) };
  j1Dial.setAttribute("transform", `translate(200 366) rotate(${g("J1") * 1.4})`);
  for (const id of ["J2", "J3", "J5"]) {
    hubs[id].setAttribute("transform", `translate(${at[id].x.toFixed(1)} ${at[id].y.toFixed(1)})`);
    hubs[id].querySelector(".tick")!.setAttribute("transform", `rotate(${g(id) * 1.6})`);
  }
  for (const [id, m] of Object.entries(marks)) {
    const { x, y } = at[id];
    for (const c of [m.ring, m.sel, m.hit]) { c.setAttribute("cx", x.toFixed(1)); c.setAttribute("cy", y.toFixed(1)); }
    m.sel.style.transformOrigin = `${x}px ${y}px`;
    const off = LABEL_AT[id];
    m.label.setAttribute("x", (x + off.x).toFixed(1));
    m.label.setAttribute("y", (y + off.y).toFixed(1));
  }
}

const ease = (t: number) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2);

function frame(now: number) {
  const t = Math.min(1, (now - tweenStart) / TWEEN_MS);
  for (const id of Object.keys(target)) shown[id] = from[id] + (target[id] - from[id]) * ease(t);
  pose(shown);
  if (t < 1) requestAnimationFrame(frame);
}

function paintStatus() {
  if (!args) return;
  const byId = Object.fromEntries(args.joints.map((j) => [j.id, j]));
  for (const [id, m] of Object.entries(marks)) {
    const j = byId[id];
    const s = status(j, args.threshold);
    m.ring.setAttribute("class", `ring ${s}`);
    m.sel.style.display = id === args.selected ? "" : "none";
    m.label.setAttribute("class", `label${id === args.selected ? " on" : ""}`);
    m.tip.textContent = `${id} · ${NAMES[id]} · ${STATUS_TEXT[s]}` +
      (j ? ` · ${fmt(j.temp, 1, "°C")} · ${fmt(j.vibration, 2, "mm/s")}` : "");
  }
  const j = byId[args.selected];
  const s = status(j, args.threshold);
  document.getElementById("robot")!.textContent = args.robot;
  document.getElementById("task")!.textContent = args.task;
  document.getElementById("jid")!.textContent = args.selected;
  document.getElementById("jname")!.textContent = NAMES[args.selected] ?? "";
  const pill = document.getElementById("pill")!;
  pill.textContent = STATUS_TEXT[s];
  pill.className = `pill ${s}`;
  const cause = document.getElementById("cause")!;
  if (!j?.mlReady) cause.innerHTML = "Fault classifier warming up";
  else if (j.cause) cause.innerHTML = `Likely cause: <b>${j.cause}</b> · ${Math.round((j.confidence ?? 0) * 100)}%`;
  else if (s === "anomaly") cause.innerHTML = "Readings back to normal · alert closing";
  else cause.innerHTML = "No fault pattern recognised";
  cause.className = `cause${j?.cause ? " found" : ""}`;
  document.getElementById("vpos")!.textContent = fmt(j?.position ?? null, 1, "°");
  document.getElementById("vtemp")!.textContent = fmt(j?.temp ?? null, 1, "°C");
  document.getElementById("vvib")!.textContent = fmt(j?.vibration ?? null, 2, "mm/s");
  document.getElementById("vscore")!.textContent =
    j?.score == null ? "–" : `${j.score.toFixed(1)} / ${args.threshold.toFixed(0)}`;
  const max = args.threshold * 1.5;
  const bar = document.getElementById("bar")!;
  bar.style.width = `${Math.min(100, ((j?.score ?? 0) / max) * 100)}%`;
  bar.className = s;
  document.getElementById("mark")!.style.left = `${(args.threshold / max) * 100}%`;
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
  paintStatus();
  tweenStart = performance.now();
  requestAnimationFrame(frame);
  setFrameHeight(document.body.scrollHeight);
});

window.addEventListener("resize", () => setFrameHeight(document.body.scrollHeight));
pose({});
