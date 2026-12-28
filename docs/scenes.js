// The landing page's four 3D pictures, one per project. index.html imports this file
// when a picture is about to scroll into view and calls start(). Each scene is an object
// that acts out what its project does:
//
//   pins     a pin board, one steel pin per company, that sorts itself (screener)
//   coins    twenty years of cash, part of which turns to glass when discounted (calculator)
//   candles  five wax candles that form the inside bar spring, then burn (scanner)
//   marbles  a tilting tray whose marbles settle into the four skew groups (skew map)
//
// A scene is a function (stage, data) returning { update(t), still, hover?, leave? }.
// `t` is seconds of playing time; `still` is the moment shown when motion is reduced.

import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { toCreasedNormals } from 'three/addons/utils/BufferGeometryUtils.js';

const { PI, sin, cos, abs, min, max, exp, sqrt, floor, round } = Math;
const clamp = (v, lo = 0, hi = 1) => max(lo, min(hi, v));
const lerp = (a, b, k) => a + (b - a) * k;
const smooth = k => { k = clamp(k); return k * k * (3 - 2 * k); };
const spring = k => k <= 0 ? 0 : k >= 1 ? 1 : 1 - exp(-6.5 * k) * cos(9 * k) * (1 - k); // settles with a little overshoot
const V = (x, y, z) => new THREE.Vector3(x, y, z);

// Repeatable random numbers, so the page looks the same on each visit
function random(seed) {
  return () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
}

function texture(w, h, draw, { srgb = false, repeat = null } = {}) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c);
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...repeat); }
  t.anisotropy = 8;
  return t;
}

// A photographer's studio: softboxes in a room whose floor is the poster's colour, so
// metal and glass pick that colour up. Rendered once into an environment map.
function studio(renderer, bg) {
  const room = new THREE.Scene();
  const add = (geo, color, power, pos) => {
    const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(power), side: THREE.DoubleSide }));
    m.position.set(...pos); m.lookAt(0, 0, 0); room.add(m); return m;
  };
  const wall = new THREE.Color(bg).lerp(new THREE.Color('#77777c'), 0.78).multiplyScalar(0.5);
  room.add(new THREE.Mesh(new THREE.SphereGeometry(30, 32, 16), new THREE.MeshBasicMaterial({ color: wall, side: THREE.BackSide })));
  add(new THREE.CircleGeometry(26, 32), bg, 0.55, [0, -9, 0.01]);
  add(new THREE.PlaneGeometry(16, 10), '#fffaf2', 6, [-6, 14, 5]);
  // Upright strips at eye level: these are the bright lines down the side of anything round
  add(new THREE.PlaneGeometry(5, 20), '#ffffff', 8, [-17, 3, 5]);
  add(new THREE.PlaneGeometry(2.5, 20), '#ffffff', 5, [-7, 2, 17]);
  add(new THREE.PlaneGeometry(6, 16), '#eaf0ff', 4, [17, 4, 2]);
  add(new THREE.PlaneGeometry(9, 14), '#ffffff', 1.6, [2, 5, -18]);
  add(new THREE.PlaneGeometry(7, 20), '#08080e', 1, [7, 1, 16]);
  add(new THREE.PlaneGeometry(5, 20), '#08080e', 1, [-15, 1, -8]);
  const pmrem = new THREE.PMREMGenerator(renderer);
  const env = pmrem.fromScene(room, 0.02).texture;
  pmrem.dispose();
  return env;
}

class Stage {
  constructor(el, { bg, fov = 26, az = 0, el: elevation = 30, sway = 1, light = [-7, 13, 8], ambient = 1 }) {
    this.el = el;
    this.section = el.closest('.poster');
    this.bg = bg;
    this.small = matchMedia('(max-width: 1000px)').matches;
    const r = this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    r.setClearColor(bg, 1);
    r.toneMapping = THREE.NeutralToneMapping;
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFShadowMap;
    this.ratio = min(devicePixelRatio || 1, 2);
    this.scene = new THREE.Scene();
    this.scene.environment = studio(r, bg);
    this.scene.environmentIntensity = ambient;
    this.camera = new THREE.PerspectiveCamera(fov, 1, 1, 200);
    this.az = az * PI / 180; this.elv = elevation * PI / 180; this.sway = sway;
    this.target = V(0, 0, 0); this.distance = 40;
    this.pointer = { x: 0, y: 0, px: 0, py: 0 };
    this.points = []; this.inset = { l: .05, r: .05, t: .05, b: .05 };
    this.tags = [];
    this.key = new THREE.DirectionalLight('#fff4e4', 2.6);
    this.key.position.set(...light);
    this.key.castShadow = true;
    this.key.shadow.mapSize.set(2048, 2048);
    this.key.shadow.radius = 5;
    this.key.shadow.bias = -0.0004;
    this.key.shadow.normalBias = 0.03;
    this.scene.add(this.key, this.key.target);
  }

  // Everything the camera must keep in view, and how much of each edge to leave free
  frame(points, inset) {
    this.points = points;
    Object.assign(this.inset, inset);
    const s = new THREE.Box3().setFromPoints(points).getBoundingSphere(new THREE.Sphere());
    const c = this.key.shadow.camera, k = s.radius * 1.12;
    this.key.position.setLength(s.radius * 3).add(s.center);
    this.key.target.position.copy(s.center);
    Object.assign(c, { left: -k, right: k, top: k, bottom: -k, near: 1, far: s.radius * 6 });
    c.updateProjectionMatrix();
  }

  aim(az, elv) {
    const d = V(sin(az) * cos(elv), sin(elv), cos(az) * cos(elv));
    this.camera.position.copy(this.target).addScaledVector(d, this.distance);
    this.camera.lookAt(this.target);
    this.camera.updateMatrixWorld();
  }

  resize() {
    const w = this.el.clientWidth, h = this.el.clientHeight;
    if (!w || !h) return;
    this.w = w; this.h = h;
    this.renderer.setPixelRatio(this.ratio);
    this.renderer.setSize(w, h, false);
    const cam = this.camera, i = this.inset, p = V();
    cam.aspect = w / h; cam.updateProjectionMatrix();
    for (let n = 0; n < 14; n++) {
      this.aim(this.az, this.elv);
      let x0 = 9, x1 = -9, y0 = 9, y1 = -9;
      for (const q of this.points) {
        p.copy(q).project(cam);
        x0 = min(x0, p.x); x1 = max(x1, p.x); y0 = min(y0, p.y); y1 = max(y1, p.y);
      }
      const half = this.distance * Math.tan(cam.fov * PI / 360);
      const right = V().setFromMatrixColumn(cam.matrixWorld, 0), up = V().setFromMatrixColumn(cam.matrixWorld, 1);
      this.target.addScaledVector(right, ((x0 + x1) / 2 - (i.l - i.r)) * half * cam.aspect);
      this.target.addScaledVector(up, ((y0 + y1) / 2 - (i.b - i.t)) * half);
      this.distance *= max((x1 - x0) / (2 * (1 - i.l - i.r)), (y1 - y0) / (2 * (1 - i.t - i.b)));
    }
    cam.near = max(.5, this.distance * .3); cam.far = this.distance * 3; cam.updateProjectionMatrix();
  }

  // HTML text pinned to a point in the scene
  tag(text, at, align = 'center') {
    const s = document.createElement('span');
    s.className = 'tag3d'; s.textContent = text;
    this.el.append(s);
    const t = { s, at, x: { left: 0, center: -50, right: -100 }[align], show: 1 };
    this.tags.push(t);
    return t;
  }

  ground(y, opacity, size = 90) {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(size, size), new THREE.ShadowMaterial({ color: new THREE.Color(this.bg).multiplyScalar(.12), opacity }));
    m.rotation.x = -PI / 2; m.position.y = y; m.receiveShadow = true;
    this.scene.add(m);
    return m;
  }

  // The dark, soft shadow where something rests on the ground
  contact(w, d, y, opacity, round = false) {
    const map = texture(256, 256, (g) => {
      g.fillStyle = '#000'; g.fillRect(0, 0, 256, 256); g.filter = 'blur(20px)'; g.fillStyle = '#fff'; g.beginPath();
      if (round) g.arc(128, 128, 70, 0, 7); else g.rect(48, 48, 160, 160);
      g.fill();
    });
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w * 1.6, d * 1.6), new THREE.MeshBasicMaterial({
      color: new THREE.Color(this.bg).multiplyScalar(.1), alphaMap: map, transparent: true, opacity, depthWrite: false, toneMapped: false }));
    m.rotation.x = -PI / 2; m.position.y = y;
    this.scene.add(m);
    return m;
  }

  mesh(geo, mat, parent = this.scene) {
    const m = new THREE.Mesh(geo, mat);
    m.castShadow = m.receiveShadow = true;
    parent.add(m);
    return m;
  }

  instances(geo, mat, count, parent = this.scene) {
    const m = new THREE.InstancedMesh(geo, mat, count);
    m.castShadow = m.receiveShadow = true;
    m.frustumCulled = false; // the instances move, so their bounds do too
    parent.add(m);
    return m;
  }

  render(t) {
    const p = this.pointer;
    p.px += (p.x - p.px) * .06; p.py += (p.y - p.py) * .06;
    this.aim(this.az + (sin(t * .22) * .07 + p.px * .1) * this.sway, this.elv + (sin(t * .17) * .02 - p.py * .05) * this.sway);
    this.renderer.render(this.scene, this.camera);
    const q = V();
    for (const g of this.tags) {
      q.copy(g.at).project(this.camera);
      g.s.style.transform = `translate(${((q.x + 1) / 2 * this.w).toFixed(1)}px,${((1 - q.y) / 2 * this.h).toFixed(1)}px) translate(${g.x}%,-50%)`;
      g.s.style.opacity = g.show;
    }
  }

  ray(e) {
    const b = this.el.getBoundingClientRect();
    const r = this.caster || (this.caster = new THREE.Raycaster());
    r.setFromCamera(new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2), this.camera);
    return r;
  }
}

/* ── Screener: a pin board ─────────────────────────────────────────────────── */

const usd = v => '$' + Number(v).toLocaleString('en-US', { maximumFractionDigits: v < 100 ? 2 : 0 });

function pins(stage, companies) {
  const n = companies.length;
  const cols = stage.small ? 22 : 27, rows = Math.ceil(n / cols), TALL = 6.2, DEEP = 1.3;
  const sorted = companies.slice().sort((a, b) => a.v - b.v);
  const listed = companies.slice().sort((a, b) => a.name.localeCompare(b.name));
  const at = i => [floor(i / rows) - (cols - 1) / 2, (i % rows) - (rows - 1) / 2];
  const height = c => c.v >= 0 ? .12 + c.v * TALL : -.12 + c.v * DEEP;

  const scratches = texture(512, 512, (g, w, h) => {
    const r = random(7); g.fillStyle = '#808080'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 2600; i++) { g.fillStyle = `rgba(${r() > .5 ? '255,255,255' : '0,0,0'},${r() * .1})`; g.fillRect(r() * w - 60, r() * h, 60 + r() * 260, 1); }
  }, { repeat: [.12, .12] });
  const plate = new THREE.MeshPhysicalMaterial({ color: '#1c2bbd', metalness: .85, roughness: .5, roughnessMap: scratches, bumpMap: scratches, bumpScale: .25, clearcoat: .25, clearcoatRoughness: .4 });
  const steel = new THREE.MeshStandardMaterial({ color: '#f2f4f7', metalness: 1, roughness: .24, envMapIntensity: 1.25 });

  // The plate is one square tile with a hole in it, repeated
  const square = new THREE.Shape([[-.5, -.5], [.5, -.5], [.5, .5], [-.5, .5]].map(p => new THREE.Vector2(...p)));
  square.holes.push(new THREE.Path().absarc(0, 0, .385, 0, PI * 2, true));
  const tile = new THREE.ExtrudeGeometry(square, { depth: 1.5, bevelEnabled: false, curveSegments: 14 });
  tile.rotateX(-PI / 2); tile.translate(0, -1.5, 0);
  const tiles = stage.instances(tile, plate, cols * rows);
  tiles.castShadow = false;
  const rim = toCreasedNormals(new THREE.LatheGeometry([[.36, -.05], [.36, .02], [.385, .05], [.42, .05], [.445, .02], [.445, -.02]].reverse().map(p => new THREE.Vector2(...p)), 24), .5);
  const rims = stage.instances(rim, new THREE.MeshStandardMaterial({ color: '#9aa6ff', metalness: 1, roughness: .28 }), cols * rows);
  rims.castShadow = false;
  const m = new THREE.Matrix4();
  for (let i = 0; i < cols * rows; i++) { const [x, z] = at(i); tiles.setMatrixAt(i, m.makeTranslation(x, 0, z)); rims.setMatrixAt(i, m); }

  // Frame around the plate, and a floor that keeps the holes dark
  const W = cols / 2, D = rows / 2, E = .55;
  for (const [w, d, x, z] of [[cols + E * 2, E, 0, D + E / 2], [cols + E * 2, E, 0, -D - E / 2], [E, rows + .02, W + E / 2, 0], [E, rows + .02, -W - E / 2, 0]]) {
    stage.mesh(new RoundedBoxGeometry(w, 1.95, d, 4, .12), plate).position.set(x, -.75, z);
  }
  const floorMesh = stage.mesh(new THREE.PlaneGeometry(cols, rows), new THREE.MeshBasicMaterial({ color: '#050828' }));
  floorMesh.rotation.x = -PI / 2; floorMesh.position.y = -1.49; floorMesh.castShadow = false;

  const shaft = new THREE.CylinderGeometry(.325, .325, 1, 22, 1, true); shaft.translate(0, .5, 0);
  const dome = new THREE.SphereGeometry(.325, 22, 9, 0, PI * 2, 0, PI / 2); dome.scale(1, .62, 1);
  const shafts = stage.instances(shaft, steel, n), domes = stage.instances(dome, steel, n);
  const plain = new THREE.Color('#ffffff'), picked = new THREE.Color('#ffb400').multiplyScalar(1.7);
  for (let i = 0; i < n; i++) { shafts.setColorAt(i, plain); domes.setColorAt(i, plain); }

  stage.ground(-1.75, .55);
  stage.contact(cols + 2, rows + 2, -1.74, .75);
  const pts = [];
  for (const x of [-W - E, W + E]) for (const z of [-D - E, D + E]) pts.push(V(x, -1.7, z), V(x, x > 0 ? TALL : .3, z));
  stage.frame(pts, stage.small ? { l: .04, r: .05, t: .04, b: .05 } : { l: .09, r: .04, t: .07, b: .15 });

  const LOOP = 21, now = new Float32Array(n);
  let order = listed, hot = -1;
  const scale = V(1, 1, 1), turn = new THREE.Quaternion(), pos = V();
  function paint(i) {
    if (hot === i) return;
    if (hot >= 0) { shafts.setColorAt(hot, plain); domes.setColorAt(hot, plain); }
    hot = i;
    if (hot >= 0) { shafts.setColorAt(hot, picked); domes.setColorAt(hot, picked); }
    shafts.instanceColor.needsUpdate = domes.instanceColor.needsUpdate = true;
  }
  return {
    still: 14,
    update(t) {
      t %= LOOP;
      const was = order;
      order = t < 6 ? listed : sorted;
      if (was !== order) paint(-1);
      for (let i = 0; i < n; i++) {
        const [x, z] = at(i);
        const ripple = sqrt(x * x + z * z) / W;
        let h = lerp(.12, height(listed[i]), spring((t - .4 - ripple * .9) / 1.6));
        h = lerp(h, height(sorted[i]), spring((t - 5.2 - (x + W) / cols * 2.2) / 1.7));
        h = lerp(h, .12, smooth((t - LOOP + 1.7 - (1 - (x + W) / cols) * .7) / .9));
        now[i] = h;
        scale.set(1, h + 1.45, 1);
        shafts.setMatrixAt(i, m.compose(pos.set(x, -1.45, z), turn, scale));
        domes.setMatrixAt(i, m.makeTranslation(x, h, z));
      }
      shafts.instanceMatrix.needsUpdate = domes.instanceMatrix.needsUpdate = true;
    },
    hover(e) {
      // Walk along the ray by hand: cheaper than testing every triangle of every pin
      const ray = stage.ray(e).ray;
      let best = -1, near = 1e9;
      for (let i = 0; i < n; i++) {
        const [x, z] = at(i);
        const ox = ray.origin.x - x, oz = ray.origin.z - z, dx = ray.direction.x, dz = ray.direction.z;
        const a = dx * dx + dz * dz, b = ox * dx + oz * dz, c = ox * ox + oz * oz - .2, q = b * b - a * c;
        if (q < 0) continue;
        const s0 = (-b - sqrt(q)) / a, s1 = (-b + sqrt(q)) / a, top = max(now[i], 0) + .1;
        const y0 = ray.origin.y + ray.direction.y * s0, y1 = ray.origin.y + ray.direction.y * s1;
        if (y1 <= top && y0 >= -.2 && s0 < near) { near = s0; best = i; }
      }
      paint(best);
      if (best < 0) return null;
      const s = order[best];
      return `${s.name}: the model says ${usd(s.value)}, the share price is ${usd(s.price)}.`;
    },
    leave() { paint(-1); }
  };
}

/* ── Calculator: twenty years of coins ─────────────────────────────────────── */

function coins(stage) {
  const R = .5, H = .22, PER = 12, GAP = 1.13;
  const p = [[0, .36], [.395, .36], [.42, .5], [.475, .5], [.5, .4], [.5, -.4], [.475, -.5], [.42, -.5], [.395, -.36], [0, -.36]];
  const coin = toCreasedNormals(new THREE.LatheGeometry(p.map(([x, y]) => new THREE.Vector2(x * R / .5, y * H)).reverse(), stage.small ? 28 : 40), .5);
  // Around the coin is x, along its profile is y: a milled edge in the middle, beads near each rim
  const relief = texture(2048, 180, (g, w, h) => {
    g.fillStyle = '#777'; g.fillRect(0, 0, w, h);
    const step = h / 9;
    for (let i = 0; i < 100; i++) { const x = i * w / 100; g.fillStyle = '#fff'; g.fillRect(x, step * 4, w / 200, step); }
    for (let i = 0; i < 48; i++) for (const y of [step * .86, h - step * .86]) { g.fillStyle = '#fff'; g.beginPath(); g.ellipse((i + .5) * w / 48, y, 13, 1.7, 0, 0, 7); g.fill(); }
  });
  const wear = texture(256, 256, (g, w, h) => {
    const r = random(11); g.fillStyle = '#8c8c8c'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 700; i++) { g.fillStyle = `rgba(${r() > .5 ? '255,255,255' : '0,0,0'},.09)`; g.beginPath(); g.arc(r() * w, r() * h, r() * 9, 0, 7); g.fill(); }
  }, { repeat: [3, 2] });
  const copper = new THREE.MeshStandardMaterial({ color: '#d08a66', metalness: 1, roughness: .5, roughnessMap: wear, bumpMap: relief, bumpScale: .8 });
  const glass = new THREE.MeshPhysicalMaterial({ color: '#f4fbff', roughness: .1, metalness: 0, transmission: .72, thickness: .4, ior: 1.5, envMapIntensity: 1.7, clearcoat: 1, clearcoatRoughness: .04 });

  const r = random(23), all = [];
  let cash = 1, worth = 1, tallest = 0;
  for (let y = 0; y < 20; y++) {
    cash *= y < 5 ? 1.12 : y < 10 ? 1.06 : 1.04; worth /= 1.07;
    const total = round(cash * PER), kept = round(cash * worth * PER);
    const u = (y - 9.5) / 9.5, x = (y - 9.5) * GAP, z = u * u * 2.2;
    let lean = 0, leanZ = 0;
    for (let j = 0; j < total; j++) {
      lean = clamp(lean + (r() - .5) * .035, -.07, .07); leanZ = clamp(leanZ + (r() - .5) * .035, -.07, .07);
      all.push({ y, j, x: x + lean, z: z + leanZ, spin: r() * 6.28, h: (j + .5) * H, over: j - kept, shade: .82 + r() * .3 });
    }
    tallest = max(tallest, total * H);
  }
  const copperMesh = stage.instances(coin, copper, all.length), glassMesh = stage.instances(coin, glass, all.length);
  glassMesh.castShadow = false;
  const c = new THREE.Color();
  all.forEach((k, i) => copperMesh.setColorAt(i, c.set('#ffffff').multiplyScalar(k.shade)));
  stage.key.shadow.intensity = .85;
  stage.ground(0, .5);
  for (let y = 0; y < 20; y++) { const u = (y - 9.5) / 9.5, b = stage.contact(1.5, 1.5, .012 + y * .0004, .6, true); b.position.x = (y - 9.5) * GAP; b.position.z = u * u * 2.2; }

  stage.tag('Year 1', V(-9.9 * GAP, -.1, 2.2 + 1.5), 'left');
  stage.tag('Year 20', V(9.5 * GAP, -.1, 2.2 + 1.5));
  stage.frame([V(-11.4, 0, 4), V(11.4, 0, 4.4), V(-11.4, 2, 2), V(11.4, tallest, 2.2), V(3, tallest * .8, 0)], stage.small ? { l: .03, r: .03, t: .1, b: .06 } : { l: .07, r: .04, t: .1, b: .15 });

  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), q2 = new THREE.Quaternion(), e = new THREE.Euler(), axis = V(1, 0, 0), pos = V(), one = V(1, 1, 1), none = V(0, 0, 0);
  const DROP = 5, LOOP = 17;
  return {
    still: DROP + 8,
    // One pass drops the coins in; after that they alternate between future cash and its worth today
    update(t) {
      const cycle = t < DROP ? -1 : (t - DROP) % LOOP;
      let clear = 0;
      all.forEach((k, i) => {
        let y = k.h, flip = 0, tilt = 0;
        const fall = (t - k.y * .13 - k.j * .03) / .5;
        if (fall < 1) { const d = 1 - clamp(fall); y += (1 - clamp(fall) ** 2) * 11; tilt = d * .5; }
        else if (fall < 1.5) y += abs(sin((fall - 1) * 2 * PI)) * .1 * (1.5 - fall) * 2;
        if (k.over >= 0 && cycle >= 0) {
          const wait = k.y * .11 + k.over * .012;
          const out = clamp((cycle - 1.5 - wait) / .9), back = clamp((cycle - 12.5 - wait) / .9);
          flip = smooth(out) - smooth(back);
          y += (sin(out * PI) + sin(back * PI)) * (.35 + k.over * H * .55);
        }
        const isGlass = flip > .5;
        q.setFromEuler(e.set(tilt, k.spin, tilt * .6));
        q2.setFromAxisAngle(axis, flip * PI); q.premultiply(q2);
        const hidden = fall <= 0;
        m.compose(pos.set(k.x, y, k.z), q, hidden || isGlass ? none : one); copperMesh.setMatrixAt(i, m);
        if (!hidden && isGlass) glassMesh.setMatrixAt(clear++, m.compose(pos, q, one));
      });
      glassMesh.count = clear; glassMesh.visible = clear > 0;
      copperMesh.instanceMatrix.needsUpdate = glassMesh.instanceMatrix.needsUpdate = true;
      stage.caption(cycle > 2.6 && cycle < 13.6
        ? 'The copper that’s left is what that cash is worth today. The glass is the discount for having to wait.'
        : 'Twenty years of a company’s cash, growing 12% a year at first, then 6%, then 4%.');
    }
  };
}

/* ── Scanner: five wax candles ─────────────────────────────────────────────── */

function candles(stage) {
  // Open, high, low and close, in chart units
  const bars = [
    { name: 'Mother', o: 1.3, h: 4.4, l: 1.0, c: 4.0 },
    { name: 'Inside', o: 2.2, h: 3.25, l: 2.0, c: 2.95 },
    { name: 'Spring', o: 2.5, h: 2.85, l: .2, c: .6 },
    { name: 'Confirm', o: .9, h: 3.6, l: .6, c: 3.35 },
    { name: 'Continue', o: 3.2, h: 4.8, l: 2.85, c: 4.55 }
  ];
  const R = .42, STEP = 1.42, WALL = -1.15, UPPER = .35;
  const X = i => (i - 2) * STEP;

  const mottled = texture(256, 512, (g, w, h) => {
    const r = random(5); g.fillStyle = '#808080'; g.fillRect(0, 0, w, h); g.filter = 'blur(6px)';
    for (let i = 0; i < 420; i++) { g.fillStyle = `rgba(${r() > .5 ? '255,255,255' : '0,0,0'},.14)`; g.beginPath(); g.ellipse(r() * w, r() * h, 4 + r() * 16, 8 + r() * 40, 0, 0, 7); g.fill(); }
  }, { repeat: [1, 1] });
  const cotton = new THREE.MeshStandardMaterial({ color: '#efe3cf', roughness: .95 });
  const char = new THREE.MeshStandardMaterial({ color: '#1c1412', roughness: 1 });
  const brass = new THREE.MeshStandardMaterial({ color: '#d8a545', metalness: 1, roughness: .24 });

  const flameMaterial = seed => new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, toneMapped: false,
    uniforms: { time: { value: 0 }, size: { value: 0 }, seed: { value: seed } },
    vertexShader: `varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }`,
    fragmentShader: `
      varying vec2 vUv; uniform float time, size, seed;
      void main() {
        float y = vUv.y / max(size, .001), t = time + seed * 9.;
        float x = (vUv.x - .5) * 2.;
        x += (sin(t * 5.1 - y * 3.2) * .06 + sin(t * 11.7 - y * 6.) * .03) * y * y;
        if (y > 1. || size < .02) discard;
        float w = .36 * pow(max(sin(3.14159 * pow(y, .52)), 0.), 1.15) * mix(1., .72, y) * sqrt(size);
        float d = abs(x) / max(w, .001);
        float body = 1. - smoothstep(.55, 1., d);
        float heart = (1. - smoothstep(0., .8, d)) * smoothstep(.12, .4, y) * (1. - smoothstep(.6, 1., y));
        vec3 c = mix(vec3(1., .42, .05), vec3(1., .77, .25), body);
        c = mix(c, vec3(1., .98, .84), heart);
        c = mix(vec3(.25, .38, 1.), c, smoothstep(.02, .24, y));
        float a = body * mix(.55, 1., smoothstep(.05, .3, y)) * (1. - smoothstep(.86, 1., y) * .5);
        gl_FragColor = vec4(c, a);
        #include <colorspace_fragment>
      }`
  });
  const halo = texture(256, 256, g => {
    const f = g.createRadialGradient(128, 128, 0, 128, 128, 128);
    f.addColorStop(0, 'rgba(255,214,120,.95)'); f.addColorStop(.25, 'rgba(255,196,110,.5)'); f.addColorStop(.6, 'rgba(255,184,120,.14)'); f.addColorStop(1, 'rgba(255,180,130,0)');
    g.fillStyle = f; g.fillRect(0, 0, 256, 256);
  }, { srgb: true });

  const made = bars.map((b, i) => {
    const down = b.c < b.o, wax = down ? '#b3122c' : '#f7ead2';
    const group = new THREE.Group(); group.position.x = X(i); stage.scene.add(group);
    // Built around y = 0; the top half is then moved to the top of the body, the bottom half to the bottom
    const prof = [[0, -.0], [R * .72, -.0], [R * .9, .025], [R * .98, .08], [R, .16], [R, .2], [R, -.2 + 1], [R, -.14 + 1], [R * .985, -.05 + 1], [R * .93, .0 + 1], [R * .84, .005 + 1], [R * .7, -.05 + 1], [R * .35, -.085 + 1], [0, -.09 + 1]];
    const geo = new THREE.LatheGeometry(prof.map(([x, y]) => new THREE.Vector2(x, y)), 48);
    const from = geo.attributes.position.array.slice();
    const glow = { top: { value: 0 }, lit: { value: 0 }, tint: { value: new THREE.Color(down ? '#ff3a1c' : '#ffb255') } };
    const mat = new THREE.MeshPhysicalMaterial({ color: wax, roughness: .46, bumpMap: mottled, bumpScale: .7, clearcoat: .35, clearcoatRoughness: .38, sheen: .35, sheenRoughness: .5, sheenColor: new THREE.Color(wax) });
    // Light from the flame soaks into the top of the wax
    mat.onBeforeCompile = s => {
      Object.assign(s.uniforms, { uTop: glow.top, uLit: glow.lit, uTint: glow.tint });
      s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying float vHeight;').replace('#include <begin_vertex>', '#include <begin_vertex>\nvHeight = position.y;');
      s.fragmentShader = s.fragmentShader.replace('#include <common>', '#include <common>\nvarying float vHeight; uniform float uTop, uLit; uniform vec3 uTint;')
        .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += uTint * uLit * exp(-max(uTop - vHeight, 0.) * 2.6) * .85;');
    };
    const body = stage.mesh(geo, mat, group);
    const cord = new THREE.CylinderGeometry(.032, .032, 1, 10); cord.translate(0, .5, 0);
    const upper = stage.mesh(cord, cotton, group), lower = stage.mesh(cord, cotton, group), tip = stage.mesh(cord, char, group);
    const flame = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.15), flameMaterial(i + 1));
    flame.geometry.translate(0, .5, 0); flame.renderOrder = 3; group.add(flame);
    const lamp = new THREE.PointLight('#ffb35c', 0, 5, 1.6); group.add(lamp);
    const spot = new THREE.Mesh(new THREE.PlaneGeometry(3.8, 3.8), new THREE.MeshBasicMaterial({ map: halo, transparent: true, depthWrite: false, toneMapped: false, opacity: 0 }));
    spot.position.z = WALL + .02 + i * .002; group.add(spot);
    // Drips run down from the rim while the candle burns
    const r = random(31 + i * 17), drips = [];
    for (let k = 0; k < 6; k++) {
      const a = r() * 6.28, size = .035 + r() * .03, long = .2 + r() * .62;
      const run = stage.mesh(new THREE.CylinderGeometry(size, size * 1.05, 1, 10), mat, group); run.geometry.translate(0, -.5, 0);
      const bead = stage.mesh(new THREE.SphereGeometry(size * 1.35, 12, 10), mat, group);
      drips.push({ run, bead, long, x: cos(a) * R * .985, z: sin(a) * R * .985, wait: r() * 3 });
    }
    const tag = stage.tag(b.name, V(X(i), -.62, 0));
    const path = down ? [b.o, b.h, b.l, b.c] : [b.o, b.l, b.h, b.c];
    return { b, i, group, geo, from, glow, body, upper, lower, tip, flame, lamp, spot, drips, tag, path, last: '' };
  });

  // The mother bar's low, as a brass rail. The spring dips under it and comes back.
  const rail = new THREE.CylinderGeometry(.04, .04, STEP * 5.1, 16); rail.rotateZ(PI / 2);
  stage.mesh(rail, brass).position.set(0, bars[0].l, WALL + .5);
  for (const s of [-1, 1]) {
    const post = new THREE.CylinderGeometry(.05, .05, .5, 14); post.rotateX(PI / 2);
    stage.mesh(post, brass).position.set(s * STEP * 2.45, bars[0].l, WALL + .25);
    stage.mesh(new THREE.SphereGeometry(.085, 20, 14), brass).position.set(s * STEP * 2.55, bars[0].l, WALL + .5);
    const rose = new THREE.CylinderGeometry(.15, .17, .06, 28); rose.rotateX(PI / 2);
    stage.mesh(rose, brass).position.set(s * STEP * 2.45, bars[0].l, WALL + .03);
  }
  const wall = new THREE.Mesh(new THREE.PlaneGeometry(40, 30), new THREE.ShadowMaterial({ color: '#6d1f3a', opacity: .36 }));
  wall.position.z = WALL; wall.receiveShadow = true; stage.scene.add(wall);
  stage.frame([V(-3.75, -.75, 0), V(3.75, -.75, 0), V(-3.75, 5, 0), V(3.75, 5.75, 0)], { l: .08, r: .06, t: .05, b: .04 });

  const EACH = 1.35, BURN = .5 + 5 * EACH, LOOP = BURN + 12;
  function shape(c, k, t, lit) {
    const g = c.group;
    g.visible = k > 0;
    c.tag.show = smooth(k * 5);
    if (!g.visible) return;
    const at = clamp(k) * 3, leg = min(2, floor(at));
    const price = lerp(c.path[leg], c.path[leg + 1], smooth(at - leg));
    const seen = c.path.slice(0, leg + 1).concat(price);
    const hi = max(...seen), lo = min(...seen), top = max(c.b.o, price, lo + .1), bot = min(c.b.o, price, top - .1);
    const sig = top.toFixed(3) + bot.toFixed(3);
    if (sig !== c.last) {
      c.last = sig;
      const p = c.geo.attributes.position, tall = top - bot, squash = min(1, tall / .42);
      for (let i = 0; i < p.count; i++) { const y = c.from[i * 3 + 1]; p.setY(i, y > .5 ? top + (y - 1) * squash : bot + y * squash); }
      p.needsUpdate = true; c.geo.computeVertexNormals();
      // Close the seam that computing normals leaves where the lathe meets itself
      const nn = c.geo.attributes.normal, rows = 14, end = 48 * rows;
      for (let j = 0; j < rows; j++) { const x = nn.getX(j) + nn.getX(end + j), y = nn.getY(j) + nn.getY(end + j), z = nn.getZ(j) + nn.getZ(end + j), l = Math.hypot(x, y, z) || 1; nn.setXYZ(j, x / l, y / l, z / l); nn.setXYZ(end + j, x / l, y / l, z / l); }
      c.geo.boundingSphere = null;
    }
    const wickTop = max(hi, top + .16);
    c.upper.position.y = top - .12; c.upper.scale.y = wickTop - top + .12;
    c.tip.position.y = wickTop - .13; c.tip.scale.set(1.12, .16, 1.12);
    c.lower.position.y = lo; c.lower.scale.y = max(.001, bot - lo + .05);
    const flick = 1 + sin(t * 9 + c.b.o * 7) * .035 + sin(t * 23 + c.b.h * 5) * .025;
    const f = c.flame.material.uniforms;
    f.time.value = t; f.size.value = lit * flick * .9;
    c.flame.position.set(0, wickTop - .1, .02);
    c.flame.quaternion.copy(stage.camera.quaternion);
    c.lamp.position.set(0, wickTop + .3, .35); c.lamp.intensity = lit * flick * 3.4;
    const eye = stage.camera.position, away = (WALL - .02) / (eye.z - .02);
    c.spot.position.x = (eye.x - X(c.i)) * away; c.spot.position.y = wickTop + .3 + (eye.y - wickTop - .3) * away; c.spot.material.opacity = lit * flick * .85;
    c.glow.top.value = top; c.glow.lit.value = lit * flick * exp(-(wickTop - top) * .9);
  }
  return {
    still: BURN + 6,
    update(t) {
      t %= LOOP;
      const end = LOOP - 1.4;
      made.forEach((c, i) => {
        const k = t > end ? 1 - smooth((t - end - (4 - i) * .13) / .6) : (t - .4 - i * EACH) / (EACH * .95);
        const lit = smooth((t - .4 - (i + 1) * EACH) / .7) * (1 - smooth((t - end + .9) / .5));
        shape(c, k, t, lit);
        const top = max(c.b.o, c.b.c), burning = t - (i + 1) * EACH;
        for (const d of c.drips) {
          const g = smooth((burning - d.wait) / 7) * (t > end ? 0 : 1);
          d.run.visible = d.bead.visible = g > .01 && c.group.visible;
          d.run.position.set(d.x, top - .03, d.z); d.run.scale.y = max(.001, d.long * g);
          d.bead.position.set(d.x, top - .03 - d.long * g, d.z); d.bead.scale.set(1, 1.35, 1);
        }
      });
    }
  };
}

/* ── Skew map: marbles on a tilting tray ───────────────────────────────────── */

function marbles(stage, rows) {
  const n = rows.length, R = .27, W = 8.2, D = stage.small ? 6.6 : 5.6, r = random(3);
  const most = f => max(...rows.map(k => abs(k[f]))) || 1, mr = most('r1m'), ms = most('skew');
  // Square-root scale across, so one stock's huge month does not squash the rest together
  const zero = D * .55;
  const aimX = k => (W - R * 1.6) * Math.sign(k.r1m) * sqrt(abs(k.r1m) / mr);
  const aimZ = k => zero - k.skew / ms * (k.skew > 0 ? D + zero - R * 1.8 : 1) - (k.skew < 0 ? k.skew / ms * (D - zero) * 1.2 : 0);

  const tray = new THREE.Group(); stage.scene.add(tray);
  const felt = texture(512, 512, (g, w, h) => {
    const q = random(9), im = g.createImageData(w, h);
    for (let i = 0; i < im.data.length; i += 4) { const v = 105 + q() * 90; im.data[i] = im.data[i + 1] = im.data[i + 2] = v; im.data[i + 3] = 255; }
    g.putImageData(im, 0, 0);
    for (let i = 0; i < 2600; i++) { g.strokeStyle = `rgba(${q() > .5 ? '255,255,255' : '0,0,0'},.16)`; g.beginPath(); const x = q() * w, y = q() * h; g.moveTo(x, y); g.lineTo(x + q() * 12 - 6, y + q() * 12 - 6); g.stroke(); }
  }, { repeat: [4, 3] });
  const cloth = new THREE.MeshPhysicalMaterial({ color: '#0c5a45', roughness: 1, bumpMap: felt, bumpScale: 1.2, map: felt, sheen: .3, sheenRoughness: .7, sheenColor: new THREE.Color('#1f7a60') });
  const grain = texture(1024, 256, (g, w, h) => {
    const q = random(13); g.fillStyle = '#5a321b'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 300; i++) {
      const y = q() * h, amp = 2 + q() * 7, ph = q() * 6; g.strokeStyle = `rgba(${q() > .42 ? '38,18,8' : '176,112,64'},${.06 + q() * .24})`; g.lineWidth = .6 + q() * 2.4; g.beginPath();
      for (let x = 0; x <= w; x += 16) g.lineTo(x, y + sin(x / 170 + ph) * amp); g.stroke();
    }
  }, { srgb: true, repeat: [.12, .5] });
  const walnut = new THREE.MeshPhysicalMaterial({ map: grain, roughness: .42, clearcoat: .6, clearcoatRoughness: .18 });
  const brass = new THREE.MeshStandardMaterial({ color: '#d8ab54', metalness: 1, roughness: .3 });

  const bed = stage.mesh(new THREE.BoxGeometry(W * 2 + .3, .3, D * 2 + .3), cloth, tray); bed.position.y = -.15; bed.castShadow = false;
  const T = .62, HIGH = 1.0;
  for (const [w, d, x, z] of [[W * 2 + T * 2, T, 0, D + T / 2], [W * 2 + T * 2, T, 0, -D - T / 2]]) stage.mesh(new RoundedBoxGeometry(w, HIGH, d, 5, .14), walnut, tray).position.set(x, .05, z);
  for (const x of [-W - T / 2, W + T / 2]) { const s = stage.mesh(new RoundedBoxGeometry(D * 2 + .04, HIGH - .02, T, 5, .14), walnut, tray); s.rotation.y = PI / 2; s.position.set(x, .05, 0); }
  const inlay = (w, d, x, z) => { const s = stage.mesh(new THREE.BoxGeometry(w, .03, d), brass, tray); s.position.set(x, .004, z); s.castShadow = false; };
  inlay(W * 2, .06, 0, zero); inlay(.06, D * 2, 0, 0);

  // Clear glass with a twist of colour inside, so you can see each marble roll. On a small
  // screen the twist is a speck, so the marbles are solid colour there.
  const glass = new THREE.MeshPhysicalMaterial(stage.small
    ? { color: '#ffffff', roughness: .25, clearcoat: 1, clearcoatRoughness: .03 }
    : { color: '#ffffff', roughness: .03, transmission: 1, thickness: R * .9, ior: 1.42, envMapIntensity: .8 });
  const shell = stage.instances(new THREE.SphereGeometry(R, 28, 20), glass, n, tray);
  shell.renderOrder = 2;
  const vane = (() => {
    const g = new THREE.PlaneGeometry(1, 1, 8, 18), p = g.attributes.position;
    for (let i = 0; i < p.count; i++) {
      const u = p.getY(i) * 2, w = sqrt(max(0, 1 - u * u)) * .8 * R, a = u * 2.1, x = p.getX(i) * 2 * w;
      p.setXYZ(i, x * cos(a), u * R * .84, x * sin(a));
    }
    g.computeVertexNormals(); return g;
  })();
  const inside = new THREE.MeshStandardMaterial({ roughness: .4, side: THREE.DoubleSide });
  const vanes = [0, 1].map(() => { const v = stage.instances(vane, inside, n, tray); v.castShadow = false; v.visible = !stage.small; return v; });
  // One colour per group: fear, hedged rally, contrarian bid, chase
  const inks = ['#ff4a32', '#19d3a2', '#ffb300', '#3f8cff'].map(c => new THREE.Color(c)), white = new THREE.Color('#ffffff');
  rows.forEach((k, i) => { const c = inks[(k.skew < 0 ? 2 : 0) + (k.r1m < 0 ? 0 : 1)]; shell.setColorAt(i, stage.small ? c : white); vanes[0].setColorAt(i, c); vanes[1].setColorAt(i, new THREE.Color().lerpColors(c, white, i % 3 * .3)); });
  stage.key.shadow.intensity = .72;
  const pick = new THREE.Mesh(new THREE.TorusGeometry(R * 1.75, .05, 12, 40), new THREE.MeshStandardMaterial({ color: '#ffffff', emissive: '#ffffff', emissiveIntensity: .5 }));
  pick.rotation.x = PI / 2; pick.visible = false; tray.add(pick);

  const balls = rows.map(k => ({ tx: aimX(k), tz: aimZ(k), x: 0, z: 0, vx: 0, vz: 0, q: new THREE.Quaternion().setFromEuler(new THREE.Euler(r() * 6, r() * 6, r() * 6)) }));
  for (const b of balls) { b.x = b.tx; b.z = b.tz; }

  stage.ground(-.55, .6);
  stage.contact(W * 2 + 2.4, D * 2 + 2.4, -.54, .8);
  const L = .35;
  const corners = [stage.tag('Fear', V(-W, 1.0, -D - T - L), 'left'), stage.tag('Hedged rally', V(W, 1.0, -D - T - L), 'right'),
    stage.tag('Contrarian bid', V(-W, -.5, D + T + L + .35), 'left'), stage.tag('Chase', V(W, -.5, D + T + L + .35), 'right')];
  const pts = [];
  for (const x of [-W - T, W + T]) for (const z of [-D - T - .6, D + T + .9]) pts.push(V(x, -.5, z), V(x, .9, z));
  stage.frame(pts, stage.small ? { l: .05, r: .05, t: .09, b: .08 } : { l: .09, r: .05, t: .09, b: .15 });

  const axis = V(), dq = new THREE.Quaternion(), half = new THREE.Quaternion().setFromAxisAngle(V(0, 1, 0), PI / 2);
  // hold 0..1 pulls every marble to its place; gx, gz is the pull of the tilted tray
  function step(dt, hold, gx, gz) {
    for (const b of balls) {
      const px = b.x, pz = b.z, k = hold * 26, drag = exp(-dt * lerp(.55, 8.5, hold));
      b.vx = (b.vx + (gx + (b.tx - b.x) * k) * dt) * drag; b.vz = (b.vz + (gz + (b.tz - b.z) * k) * dt) * drag;
      b.x += b.vx * dt; b.z += b.vz * dt;
      if (abs(b.x) > W - R) { b.x = clamp(b.x, R - W, W - R); b.vx *= -.35; }
      if (abs(b.z) > D - R) { b.z = clamp(b.z, R - D, D - R); b.vz *= -.35; }
      b.px = px; b.pz = pz;
    }
    const apart = R * 2;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const a = balls[i], b = balls[j], x = b.x - a.x, z = b.z - a.z, s = x * x + z * z;
      if (s >= apart * apart) continue;
      const l = sqrt(s) || .001, nx = s ? x / l : 1, nz = z / l, push = (apart - l) * .5;
      a.x -= nx * push; a.z -= nz * push; b.x += nx * push; b.z += nz * push;
      const v = (b.vx - a.vx) * nx + (b.vz - a.vz) * nz;
      if (v < 0) { const u = v * .72; a.vx += nx * u; a.vz += nz * u; b.vx -= nx * u; b.vz -= nz * u; }
    }
    // Being nudged by a neighbour must not carry a settled marble into another group
    if (hold > .95) for (const b of balls) {
      b.x = b.tx < 0 ? min(b.x, -.08) : max(b.x, .08);
      b.z = b.tz < zero ? min(b.z, zero - .08) : max(b.z, zero + .08);
    }
    for (const b of balls) {
      const x = b.x - b.px, z = b.z - b.pz, l = Math.hypot(x, z);
      if (l > 1e-4) b.q.premultiply(dq.setFromAxisAngle(axis.set(z / l, 0, -x / l), l / R)).normalize();
    }
  }
  for (let i = 0; i < 240; i++) step(1 / 60, 1, 0, 0); // start settled

  const LOOP = 17, m = new THREE.Matrix4(), one = V(1, 1, 1), pos = V();
  let last = 0, hot = -1;
  return {
    still: 0,
    update(t) {
      let dt = min(.05, max(0, t - last)); last = t;
      const c = t % LOOP;
      // Tip it left, swing it round, then level it and let the marbles find their places
      const on = smooth((c - 1.2) / 1.2) * (1 - smooth((c - 6.6) / 1.2)), a = 2.6 + (c - 1.2) * 1.15;
      const tx = cos(a) * on, tz = sin(a) * on, hold = c < 1.6 ? 1 : smooth((c - 7) / 2.4);
      while (dt > 1e-5) { const h = min(dt, 1 / 90); step(h, hold, tx * 15, tz * 13); dt -= h; }
      tray.rotation.set(tz * .13, 0, -tx * .11);
      tray.position.y = on * .85;
      for (const g of corners) g.show = 1 - on;
      balls.forEach((b, i) => {
        m.compose(pos.set(b.x, R, b.z), b.q, one);
        shell.setMatrixAt(i, m); vanes[0].setMatrixAt(i, m);
        vanes[1].setMatrixAt(i, m.compose(pos, dq.copy(b.q).multiply(half), one));
      });
      shell.instanceMatrix.needsUpdate = vanes[0].instanceMatrix.needsUpdate = vanes[1].instanceMatrix.needsUpdate = true;
      pick.visible = hot >= 0;
      if (hot >= 0) pick.position.set(balls[hot].x, .08, balls[hot].z);
    },
    hover(e) {
      const ray = stage.ray(e).ray.clone().applyMatrix4(tray.matrixWorld.clone().invert());
      const s = (R - ray.origin.y) / ray.direction.y, x = ray.origin.x + ray.direction.x * s, z = ray.origin.z + ray.direction.z * s;
      hot = -1;
      if (abs(x) > W + 1 || abs(z) > D + 1) return null;
      let near = 1e9;
      balls.forEach((b, i) => { const d = (b.x - x) ** 2 + (b.z - z) ** 2; if (d < near) { near = d; hot = i; } });
      const k = rows[hot];
      return `${k.t}: ${k.r1m < 0 ? 'down' : 'up'} ${abs(k.r1m).toFixed(1)}% this month, ${k.skew < 0 ? 'upside' : 'downside'} costs more`;
    },
    leave() { hot = -1; }
  };
}

/* ── Running them ──────────────────────────────────────────────────────────── */

const scenes = {
  screener: [pins, { bg: '#2337e0', az: -24, el: 37, light: [-9, 13, 7] }],
  calculator: [coins, { bg: '#ffc21a', az: 27, el: 17, light: [-9, 12, 9] }],
  scanner: [candles, { bg: '#f8b9c9', az: -13, el: 7, fov: 22, light: [-6, 9, 11], ambient: .8 }],
  skew: [marbles, { bg: '#0b4a3b', az: -14, el: 47, light: [-7, 13, 3] }]
};

// Replaces the flat chart in `el` with its 3D scene. Throws, leaving the chart, if the
// browser has no WebGL or the data did not load.
export const live = {};
export async function start(el, name, dataPromise) {
  const data = await dataPromise;
  const [build, look] = scenes[name];
  const stage = new Stage(el, look);
  const { renderer, section } = stage;
  const caption = section.querySelector('.key');
  let said = caption ? caption.textContent : '', pointed = false;
  const say = text => { if (caption && caption.textContent !== text) caption.textContent = text; };
  stage.caption = text => { said = text; if (!pointed) say(text); };

  const scene = build(stage, data);
  if (caption && caption.dataset.live) stage.caption(caption.dataset.live);
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  let playing = !calm.matches, t = playing ? 0 : scene.still, seen = false, then = 0, frame = 0, slow = 0;

  section.classList.add('live3d');
  el.prepend(renderer.domElement);
  stage.resize();
  scene.update(t);
  await renderer.compileAsync(stage.scene, stage.camera);

  const button = document.createElement('button');
  button.type = 'button'; button.className = 'motion';
  const label = () => { button.textContent = playing ? 'Pause' : 'Play'; button.setAttribute('aria-label', (playing ? 'Pause' : 'Play') + ' the animation'); };
  label();
  button.addEventListener('click', () => { playing = !playing; label(); wake(); });
  section.append(button);

  function draw(at) {
    frame = 0;
    if (!seen || !section.isConnected) return;
    const gap = then ? (at - then) / 1000 : 0; then = at;
    if (playing) {
      t += min(gap, .05);
      // A machine that cannot keep up gets fewer pixels rather than a jerky picture
      slow = gap > .04 && gap < .3 ? slow + 1 : max(0, slow - .5);
      if (slow > 45 && stage.ratio > 1) { stage.ratio = max(1, stage.ratio * .75); slow = 0; stage.resize(); }
    }
    scene.update(t);
    stage.render(t);
    if (playing || abs(stage.pointer.x - stage.pointer.px) + abs(stage.pointer.y - stage.pointer.py) > .002) wake(); else then = 0;
  }
  function wake() { if (!frame && seen) frame = requestAnimationFrame(draw); }

  new ResizeObserver(() => { stage.resize(); wake(); }).observe(el);
  new IntersectionObserver(([x]) => { seen = x.isIntersecting; then = 0; wake(); }, { rootMargin: '80px' }).observe(el);

  const point = e => {
    const b = el.getBoundingClientRect();
    if (!calm.matches) { stage.pointer.x = (e.clientX - b.left) / b.width * 2 - 1; stage.pointer.y = (e.clientY - b.top) / b.height * 2 - 1; }
    if (scene.hover) { const text = scene.hover(e); pointed = !!text; say(text || said); }
    wake();
  };
  el.addEventListener('pointermove', point);
  el.addEventListener('pointerdown', point);
  el.addEventListener('pointerleave', () => { stage.pointer.x = stage.pointer.y = 0; pointed = false; say(said); if (scene.leave) scene.leave(); wake(); });

  // For looking at one moment of the animation from the console
  return live[name] = { stage, scene, seek(s) { playing = false; label(); if (s < t) { t = 0; scene.update(0); } while (t < s) { t = min(s, t + .03); scene.update(t); } stage.render(t); } };
}
