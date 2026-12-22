import { useEffect, useRef } from "react";
import { reducedMotion } from "../lib/motion";

const VERTEX = "attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}";

/* Slow light through dark water: folded noise, thinned to a few soft filaments. */
const FRAGMENT = `precision highp float;
uniform vec2 size;uniform float time;uniform vec2 focus;uniform vec2 drift;
float hash(vec2 p){p=fract(p*vec2(123.34,345.45));p+=dot(p,p+34.345);return fract(p.x*p.y);}
float noise(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*f*(f*(f*6.-15.)+10.);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y);}
float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<4;i++){v+=a*noise(p);p=mat2(1.6,1.2,-1.2,1.6)*p;a*=.5;}return v;}
void main(){
  vec2 p=(gl_FragCoord.xy-.5*size)/size.y;
  vec2 q=p*1.15+drift*.12;
  vec2 fold=vec2(fbm(q+time*.020),fbm(q+vec2(5.2,1.3)-time*.016));
  vec2 bend=vec2(fbm(q+2.4*fold+vec2(1.7,9.2)),fbm(q+2.4*fold+vec2(8.3,2.8)+time*.012));
  float body=fbm(q+2.2*bend);
  float thread=pow(1.-abs(2.*body-1.),9.);
  float fade=1.-smoothstep(.05,1.05,length((p-focus)*vec2(.85,1.)));
  vec3 sage=vec3(.84,.88,.82),amber=vec3(.73,.65,.49),ink=vec3(.035,.043,.047);
  vec3 light=mix(sage,amber,smoothstep(.45,.7,bend.x)*.5);
  vec3 c=ink+light*(thread*.17+smoothstep(.35,.8,body)*.055)*fade;
  c+=(hash(gl_FragCoord.xy+time)-.5)/255.;
  gl_FragColor=vec4(c,1.);
}`;

/** Ambient light behind the signed-out page. Decorative: draws small, slowly, and only while visible. */
export function Ambient({ paused, focus = [0.35, 0] }: { paused: boolean; focus?: [number, number] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const stop = useRef(paused);
  stop.current = paused;

  useEffect(() => {
    const el = canvas.current!;
    const gl = typeof WebGLRenderingContext === "undefined" ? null : el.getContext("webgl", { antialias: false, powerPreference: "low-power" });
    if (!gl) return; // the CSS glow behind the canvas stays
    const compile = (type: number, source: string) => {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      return shader;
    };
    const program = gl.createProgram()!;
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const at = gl.getAttribLocation(program, "p");
    gl.enableVertexAttribArray(at);
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    const u = (name: string) => gl.getUniformLocation(program, name);
    const [size, time, centre, drift] = [u("size"), u("time"), u("focus"), u("drift")];

    let clock = 40;
    let last = 0;
    let frame = 0;
    let visible = true;
    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };

    const draw = () => {
      const w = Math.max(1, Math.round(el.clientWidth / 2));
      const h = Math.max(1, Math.round(el.clientHeight / 2));
      if (el.width !== w || el.height !== h) {
        el.width = w;
        el.height = h;
        gl.viewport(0, 0, w, h);
      }
      const narrow = el.clientWidth < 1024;
      gl.uniform2f(size, w, h);
      gl.uniform1f(time, clock);
      gl.uniform2f(centre, narrow ? 0 : focus[0], focus[1]);
      gl.uniform2f(drift, pointer.x, pointer.y);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      el.dataset.ready = "true";
    };
    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      if (!visible || stop.current || now - last < 33) return; // about 30 frames a second
      clock += Math.min((now - last) / 1000, 0.05);
      last = now;
      pointer.x += (pointer.tx - pointer.x) * 0.03;
      pointer.y += (pointer.ty - pointer.y) * 0.03;
      draw();
    };
    draw();
    const resize = "ResizeObserver" in window ? new ResizeObserver(draw) : null;
    resize?.observe(el);
    if (reducedMotion()) return () => resize?.disconnect();

    const onMove = (e: PointerEvent) => {
      pointer.tx = e.clientX / window.innerWidth - 0.5;
      pointer.ty = 0.5 - e.clientY / window.innerHeight;
    };
    const seen = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; });
    seen.observe(el);
    window.addEventListener("pointermove", onMove, { passive: true });
    frame = requestAnimationFrame(loop);
    return () => {
      cancelAnimationFrame(frame);
      seen.disconnect();
      resize?.disconnect();
      window.removeEventListener("pointermove", onMove);
    };
  }, [focus[0], focus[1]]);

  return <canvas ref={canvas} className="ambient" aria-hidden="true" />;
}
