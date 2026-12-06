"use client";

import { useEffect, useRef, useState } from "react";
import styles from "./spatial.module.css";

const vertex = `#version 300 es
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  gl_Position = vec4(p * 2.0 - 1.0, 0., 1.);
}`;

const fragment = `#version 300 es
precision highp float;
out vec4 color;
uniform vec2 resolution;
uniform float time;
uniform float activation;
uniform float station;
const vec3 blue = vec3(.12,.67,1.);
float ring(vec3 p,float radius,vec2 thickness) {
  vec2 q=abs(vec2(length(p.xy)-radius,p.z))-thickness;
  return length(max(q,0.))+min(max(q.x,q.y),0.);
}
float scene(vec3 p) {
  float floorD=p.y+2.35;
  float portal=ring(p,1.85,vec2(.23,.25));
  portal=min(portal,ring(p,2.12,vec2(.035,.32)));
  portal=min(portal,ring(p,1.58,vec2(.035,.28)));
  if(station>=0.) {
    vec3 q=p-vec3(0.,-1.75,0.);
    float pedestal=max(length(q.xz)-.8,abs(q.y)-.55);
    vec3 h=p-vec3(0.,.15,0.);
    float object=(abs(h.x)+abs(h.y)+abs(h.z)-.95)*.577;
    return min(floorD,min(pedestal,object));
  }
  return min(floorD,portal);
}
vec3 normalAt(vec3 p) {
  vec2 e=vec2(.002,0.);
  return normalize(vec3(scene(p+e.xyy)-scene(p-e.xyy),scene(p+e.yxy)-scene(p-e.yxy),scene(p+e.yyx)-scene(p-e.yyx)));
}
void main() {
  vec2 uv=(gl_FragCoord.xy*2.-resolution)/resolution.y;
  vec3 ro=vec3(0.,.15,6.7-activation*.9);
  vec3 rd=normalize(vec3(uv,-2.15));
  float t=0.; float haze=0.; float d=0.;
  for(int i=0;i<84;i++) {
    vec3 p=ro+rd*t;
    d=scene(p);
    float r=abs(length(p.xy)-1.58);
    haze+=exp(-r*9.-abs(p.z)*2.)*.014;
    if(d<.002 || t>19.) break;
    t+=max(d*.8,.004);
  }
  vec3 col=vec3(.008,.018,.043)+blue*haze*(.22+activation*.45);
  if(t<19. && d<.002) {
    vec3 p=ro+rd*t; vec3 n=normalAt(p);
    vec3 l=normalize(vec3(-2.,3.,4.)-p);
    float diffuse=max(dot(n,l),0.);
    float spec=pow(max(dot(reflect(-l,n),-rd),0.),32.);
    float rim=pow(1.-max(dot(n,-rd),0.),3.);
    float grooves=.75+.25*sin(atan(p.y,p.x)*72.);
    col=vec3(.045,.075,.12)*(.6+diffuse*2.)*grooves+vec3(.6,.78,.96)*spec*.6+blue*rim*.15;
    if(station<0. && abs(length(p.xy)-1.58)<.07 && p.y>-2.3) col+=blue*2.;
    if(station>=0. && p.y>-.9) col+=blue*(.3+rim+sin(p.y*100.)*.12);
    if(p.y< -2.3) {
      float grid=min(abs(fract(p.x*.6)-.5),abs(fract(p.z*.6)-.5));
      col=vec3(.015,.025,.055)+blue*(1.-smoothstep(.005,.018,grid))*.10;
    }
    col=mix(col,vec3(.012,.025,.05),1.-exp(-t*.035));
  }
  float plane=-ro.z/rd.z;
  vec3 hit=ro+rd*plane;
  float rr=length(hit.xy);
  if(station<0. && rr<1.56 && plane<t+.02) {
    float wave=sin(rr*27.-time*3.+sin(atan(hit.y,hit.x)*7.)*2.);
    float edge=exp(-abs(rr-1.52)*12.);
    col+=blue*(edge*.55+activation*(.15+.14*wave));
  }
  col+=blue*haze*.45;
  col=col/(1.+col);
  color=vec4(pow(col,vec3(.4545)),1.);
}`;

function PortalCanvas({ active, station }: { active: boolean; station: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const state = useRef({ active, station });
  const [failed, setFailed] = useState(false);
  useEffect(() => { state.current = { active, station }; }, [active, station]);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const gl = el.getContext("webgl2", { antialias: false });
    if (!gl) {
      setFailed(true);
      return;
    }
    const compile = (kind: number, source: string) => {
      const shader = gl.createShader(kind);
      if (!shader) return null;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        gl.deleteShader(shader);
        return null;
      }
      return shader;
    };
    const vs = compile(gl.VERTEX_SHADER, vertex);
    const fs = compile(gl.FRAGMENT_SHADER, fragment);
    const program = gl.createProgram();
    const vao = gl.createVertexArray();
    if (!vs || !fs || !program || !vao) {
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      if (program) gl.deleteProgram(program);
      if (vao) gl.deleteVertexArray(vao);
      setFailed(true);
      return;
    }
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      gl.deleteVertexArray(vao);
      setFailed(true);
      return;
    }
    gl.useProgram(program);
    gl.bindVertexArray(vao);
    const res = gl.getUniformLocation(program, "resolution");
    const time = gl.getUniformLocation(program, "time");
    const activation = gl.getUniformLocation(program, "activation");
    const selected = gl.getUniformLocation(program, "station");
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let progress = 0;
    let previous = -1;
    let lastActive = false;
    let lastStation = -2;
    const draw = (now: number) => {
      const ratio = Math.min(window.devicePixelRatio || 1, 1, 960 / Math.max(el.clientWidth, 1));
      const w = Math.max(1, Math.round(el.clientWidth * ratio));
      const h = Math.max(1, Math.round(el.clientHeight * ratio));
      const resized = el.width !== w || el.height !== h;
      if (resized) { el.width = w; el.height = h; }
      const current = state.current;
      if (!document.hidden && (!reduced.matches || resized || current.active !== lastActive || current.station !== lastStation || previous < 0)) {
        const delta = previous < 0 ? 0 : Math.min((now - previous) / 1000, .05);
        const target = current.active ? 1 : 0;
        progress = reduced.matches ? target : progress + (target - progress) * (1 - Math.exp(-delta * 4));
        gl.viewport(0, 0, w, h);
        gl.uniform2f(res, w, h);
        gl.uniform1f(time, reduced.matches ? 0 : now / 1000);
        gl.uniform1f(activation, progress);
        gl.uniform1f(selected, current.station);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        lastActive = current.active;
        lastStation = current.station;
      }
      previous = now;
      frame = requestAnimationFrame(draw);
    };
    const lost = (event: Event) => { event.preventDefault(); cancelAnimationFrame(frame); setFailed(true); };
    el.addEventListener("webglcontextlost", lost);
    frame = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(frame);
      el.removeEventListener("webglcontextlost", lost);
      gl.deleteVertexArray(vao);
      gl.deleteProgram(program);
    };
  }, []);

  return (
    <div className={styles.visual} aria-hidden="true">
      <div className={styles.fallback} />
      {!failed && <canvas ref={canvas} />}
    </div>
  );
}

const stations = [
  { title: "Video Clipper", text: "Turn long-form videos into short clips." },
  { title: "Image Upscaler", text: "Enhance images and increase their resolution." },
  { title: "Assets", text: "Organize and reuse your creative assets." },
];

export default function SpatialExperience({ appUrl }: { appUrl: string }) {
  const [stage, setStage] = useState<"portal" | "hub" | "station">("portal");
  const [active, setActive] = useState(false);
  const [station, setStation] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  function enter() {
    setActive(true);
    const delay = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 1100;
    timer.current = setTimeout(() => { setStage("hub"); setActive(false); }, delay);
  }
  function reset() {
    if (timer.current) clearTimeout(timer.current);
    setActive(false);
    setStage("portal");
  }
  return (
    <main className={styles.shell}>
      <PortalCanvas active={active} station={stage === "station" ? station : -1} />
      <header className={styles.header}>
        <button className={styles.brand} onClick={reset} aria-label="Return to portal"><span className={styles.mark} /> kizoven</button>
        <a className={styles.glass} href={appUrl}>Open workspace</a>
      </header>
      {stage === "portal" && (
        <section className={styles.hero}>
          <p className={styles.eyebrow}>Spatial experiment / 01</p>
          <h1>Ideas into reality.</h1>
          <p>Explore the Kizoven creative workspace.</p>
          <button className={styles.cta} disabled={active} onClick={enter}>{active ? "Opening portal…" : "Enter Kizoven →"}</button>
        </section>
      )}
      {stage === "hub" && (
        <section className={styles.hero}>
          <p className={styles.eyebrow}>Central hub</p>
          <h1>Explore Kizoven</h1>
          <div className={styles.stations}>
            {stations.map((item, index) => <button className={styles.glass} key={item.title} onClick={() => { setStation(index); setStage("station"); }}><span className={styles.dot} />{item.title} →</button>)}
          </div>
          <button className={styles.glass} onClick={reset}>Return to portal</button>
        </section>
      )}
      {stage === "station" && (
        <section className={styles.panel}>
          <p className={styles.eyebrow}>Station / 0{station + 1}</p>
          <h1>{stations[station].title}</h1>
          <p>{stations[station].text}</p>
          <a className={styles.cta} href={appUrl}>Open workspace →</a>
          <button className={styles.glass} onClick={() => setStage("hub")}>← Return to hub</button>
        </section>
      )}
      <footer className={styles.footer}>Experimental concept · Navigation available without 3D</footer>
    </main>
  );
}
