/* FLIM phasors. Each eligible pixel contributes one vote to the density.
 * All selections use raw coordinates, never rasterized screen positions. */
const W = 1152, H = 446;
const P = { x: 60, y: 49, w: 596, h: 316 };
const LETTERS = ['A', 'B', 'C'];
const COLORS = ['#f53d63', '#00ac83', '#3774fa'];
const FONT = 'Segoe UI,Microsoft YaHei UI,Noto Sans CJK SC,sans-serif';
const ink = '#15264a', faint = '#677c95';
const num = value => Number(value.toPrecision(6)).toString();
const countFmt = count => count.toLocaleString('en-US');
const validNumber = value => value !== '' && Number.isFinite(Number(value));
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

function unpack(encoded, expected) {
  const raw = atob(encoded);
  if (raw.length !== expected * 8) throw new Error('相量数组长度不一致。');
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  if (new Uint8Array(new Uint16Array([1]).buffer)[0]) return new Float64Array(bytes.buffer);
  const v = new DataView(bytes.buffer);
  return Float64Array.from({length: expected}, (_, i) => v.getFloat64(i * 8, true));
}

function decode(packet) {
  const [height, width] = packet.shape;
  const n = width * height;
  const equivalent = packet.config.method === 'monoexponential_equivalent';
  const g = unpack(packet.g, n), s = unpack(packet.s, n);
  const native = unpack(equivalent ? packet.lifetime_ns : packet.count, n);
  let xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity, maxNative = 0;
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(native[i])) maxNative = Math.max(maxNative, native[i]);
    if (!Number.isFinite(g[i]) || !Number.isFinite(s[i])) continue;
    xmin = Math.min(xmin, g[i]); xmax = Math.max(xmax, g[i]);
    ymin = Math.min(ymin, s[i]); ymax = Math.max(ymax, s[i]);
  }
  return {width, height, g, s, native, equivalent, maxNative, n, xmin, xmax, ymin, ymax,
          valid: packet.valid, config: packet.config};
}

// Preserve equal x/y units in both overview and data zoom. Include all
// eligible observations, even those beyond the ideal reference arc.
function viewport(data, zoom) {
  let {xmin, xmax, ymin, ymax} = data;
  if (!zoom || !data.valid) {
    xmin = Math.min(xmin, 0); xmax = Math.max(xmax, 1);
    ymin = Math.min(ymin, 0); ymax = Math.max(ymax, 0.5);
  }
  const k = Math.min(P.w / Math.max(0.02, xmax - xmin),
                     P.h / Math.max(0.02, ymax - ymin)) * 0.89;
  const cx = (xmin + xmax) / 2, cy = (ymin + ymax) / 2;
  return {
    k, cx, cy,
    x: g => P.x + P.w / 2 + k * (g - cx), y: s => P.y + P.h / 2 - k * (s - cy),
    g: x => cx + (x - P.x - P.w / 2) / k, s: y => cy - (y - P.y - P.h / 2) / k,
  };
}

function raster(width, height, fill) {
  const canvas = document.createElement('canvas');
  canvas.width = width; canvas.height = height;
  const ctx = canvas.getContext('2d');
  const frame = ctx.createImageData(width, height);
  fill(frame.data);
  ctx.putImageData(frame, 0, 0);
  return canvas.toDataURL('image/png');
}

const ramp = [
  [49, 41, 135], [57, 79, 197], [46, 143, 224], [17, 174, 181],
  [73, 200, 134], [177, 221, 86], [251, 215, 59], [238, 109, 45],
];
function densityColor(q) {
  const u = clamp(q, 0, 1) * (ramp.length - 1), a = Math.floor(u), b = Math.ceil(u);
  return ramp[a].map((item, i) => Math.round(item + (u - a) * (ramp[b][i] - item)));
}

function density(data, v, step) {
  const cols = Math.round(P.w / step), rows = Math.round(P.h / step);
  const cells = new Uint32Array(cols * rows);
  let max = 0;
  for (let i = 0; i < data.n; i++) {
    if (!Number.isFinite(data.g[i]) || !Number.isFinite(data.s[i])) continue;
    const x = Math.floor((v.x(data.g[i]) - P.x) / P.w * cols);
    const y = Math.floor((v.y(data.s[i]) - P.y) / P.h * rows);
    if (x >= 0 && x < cols && y >= 0 && y < rows) max = Math.max(max, ++cells[y*cols + x]);
  }
  const rgb = raster(cols, rows, dst => {
    for (let i = 0; i < cells.length; i++) {
      if (!cells[i]) continue;
      const color = densityColor(max > 1 ? Math.log(cells[i]) / Math.log(max) : 0);
      dst.set(color, 4 * i);
      dst[4 * i + 3] = 255;
    }
  });
  return {rgb, cols, rows, max, cells};
}

function label(x, y, content, size = 13, color = faint, anchor = 'start', weight = 500) {
  return `<text x="${x}" y="${y}" font-size="${size}" font-weight="${weight}" fill="${color}" text-anchor="${anchor}">${content}</text>`;
}
function line(x1, y1, x2, y2, color, width = 1) {
  return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${color}" stroke-width="${width}"/>`;
}
function rasterTag(box, url) {
  return `<image x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" preserveAspectRatio="none" style="image-rendering:pixelated" href="${url}"/>`;
}

function ticks(min, max, n) {
  const size = (max - min) / n;
  const base = 10 ** Math.floor(Math.log10(size));
  const step = [1, 2, 2.5, 5, 10].find(q => q * base >= size) * base;
  if (!(step > 0)) return [];
  const start = Math.ceil(min / step), stop = Math.floor(max / step);
  return Array.from({length: Math.max(0, stop - start + 1)}, (_, i) => (i + start) * step);
}

function plotBase(view, grid, zoom, equivalent) {
  let body = `<defs><clipPath id="ph-clip"><rect x="${P.x}" y="${P.y}" width="${P.w}" height="${P.h}"/></clipPath></defs>`;
  body += label(P.x, 25, equivalent ? 'Lifetime TIFF  /  Equivalent g, s' : 'FLIM  /  Phasor density', 16, ink, 'start', 650);
  body += label(P.x + P.w, 25, equivalent ? 'Monoexponential model  ·  not measured' : 'Ideal monoexponential reference', 12, '#4582ab', 'end');
  body += `<rect x="${P.x}" y="${P.y}" width="${P.w}" height="${P.h}" fill="#f7faff" stroke="#cbd8ea"/>`;
  for (const val of ticks(view.g(P.x), view.g(P.x + P.w), 7)) {
    const px = view.x(val);
    body += line(px, P.y, px, P.y + P.h, val === 0 ? '#93a7c1' : '#e1e9f3');
    body += label(px, P.y + P.h + 18, num(val), 12, faint, 'middle');
  }
  for (const val of ticks(view.s(P.y + P.h), view.s(P.y), 5)) {
    const py = view.y(val);
    body += line(P.x, py, P.x + P.w, py, val === 0 ? '#93a7c1' : '#e1e9f3');
    body += label(P.x - 9, py + 4, num(val), 12, faint, 'end');
  }
  body += label(19, P.y - 14, 's', 17, ink, 'middle', 600);
  body += label(P.x + P.w + 15, P.y + P.h + 4, 'g', 17, ink, 'middle', 600);
  body += `<g clip-path="url(#ph-clip)"><path d="M${view.x(0)} ${view.y(0)} A${view.k/2} ${view.k/2} 0 0 1 ${view.x(1)} ${view.y(0)}" fill="none" stroke="#60a6d1" stroke-width="1.8"/>`;
  if (!zoom && view.k > 275) {
    body += label(view.x(.48), view.y(0) - 12, 'Longer  ←  τ  →  Shorter', 12, '#507f9f', 'middle');
    body += label(view.x(1) - 5, view.y(0) - 12, 'τ = 0', 12, '#507f9f', 'end');
  }
  body += rasterTag(P, grid.rgb) + '</g>';
  const sampleSize = grid.max > 1 ? 100 : 1;
  for (let i = 0; i < sampleSize; i++) {
    const color = densityColor(i / Math.max(1, sampleSize - 1));
    body += `<rect x="${P.x + 2 * i}" y="402" width="${sampleSize > 1 ? 2.1 : 12}" height="9" fill="rgb(${color.join(',')})"/>`;
  }
  body += label(P.x, 427, grid.max ? '1' : '0', 12);
  if (grid.max > 1) body += label(P.x + 200, 427, countFmt(grid.max), 12, faint, 'end');
  body += label(P.x + P.w, 411, `Pixels / cell  ·  ${grid.cols} × ${grid.rows}  ·  log density`, 13, ink, 'end');
  return body;
}

function imageBox(data, outer) {
  const k = Math.min(outer.w / data.width, outer.h / data.height);
  const w = k * data.width, h = k * data.height;
  return {x: outer.x + (outer.w - w) / 2, y: outer.y + (outer.h - h) / 2, w, h};
}
const topBoxes = [{x:694, y:49, w:209, h:180}, {x:919, y:49, w:209, h:180}];
const smallBoxes = LETTERS.map((_, i) => ({x:694 + 149*i, y:279, w:136, h:112}));

function imagePanel(data, box, uri, title, id = '') {
  const bg = `<rect x="${box.x}" y="${box.y}" width="${box.w}" height="${box.h}" fill="#f0f4fa" rx="5"/>`;
  const layer = uri ? rasterTag(imageBox(data,box), uri)
                   : label(box.x+box.w/2,box.y+box.h/2+4,'No gate',13,'#96a5b9','middle');
  return `<g id="${id}">${title}${bg}${layer}</g>`;
}

const gateRGB = COLORS.map(hex => hex.match(/[0-9a-f]{2}/ig).map(c => parseInt(c,16)));
function maskData(data, gates) {
  const bits = new Uint8Array(data.n), totals = [0,0,0];
  let multiple = 0;
  for (let i=0; i<data.n; i++) {
    const x = data.g[i], y = data.s[i];
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    for (let j=0; j<3; j++) {
      const gate = gates[j];
      if (!gate || (x-gate.g)**2 + (y-gate.s)**2 > gate.r**2) continue;
      totals[j]++;
      bits[i] |= 1 << j;
    }
    if (bits[i] & (bits[i] - 1)) multiple++;
  }
  return {bits, totals, multiple};
}

function mapImage(data, mask, selection) {
  return raster(data.width, data.height, dst => {
    const gray = [228, 236, 250], overlap = [255, 214, 49];
    for (let i = 0; i < data.n; i++) {
      // Display only, never weighting the density. A lifetime TIFF has no photons.
      const native = data.native[i];
      const strength = native>0 && Number.isFinite(native) ? Math.sqrt(native / (data.maxNative || 1)) : 0;
      const bits = mask?.bits[i] || 0;
      let channel = gray, shade = strength;
      if (selection === 'overlay') {
        if (bits) {
          channel = bits & (bits-1) ? overlap : gateRGB[bits === 1 ? 0 : bits === 2 ? 1 : 2];
          shade = 0.48 + 0.52 * strength;
        } else shade *= 0.72;
      } else if (typeof selection === 'number') {
        channel = gateRGB[selection];
        shade = (bits & (1 << selection)) ? 0.26 + 0.74 * strength : 0;
      }
      const p = 4 * i;
      dst[p] = channel[0] * shade;
      dst[p+1] = channel[1] * shade;
      dst[p+2] = channel[2] * shade;
      dst[p+3] = 255;
    }
  });
}

function renderMaps(data, gates, mask) {
  let body = imagePanel(data, topBoxes[1], mapImage(data, mask, 'overlay'),
                        label(919,25,'Gate overlay',16,ink,'start',650), 'ph-overlay');
  for (let j=0; j<3; j++) {
    const uri = gates[j] ? mapImage(data, mask, j) : null;
    const box = smallBoxes[j];
    const title = label(box.x, 263, '● ' + LETTERS[j], 14, COLORS[j], 'start', 650) +
      label(box.x+box.w, 263, gates[j] ? countFmt(mask.totals[j]) + ' px' : '—', 13, ink, 'end');
    body += imagePanel(data, box, uri, title, 'ph-map-' + j);
  }
  body += label(694,412,data.equivalent ? `Lifetime  ·  √ stretch 0–${num(data.maxNative)} ns` : 'Window counts  ·  √ stretch',12);
  body += label(1128,412,'Overlap: '+countFmt(mask.multiple)+' px (yellow)',12, faint, 'end');
  return body;
}

function gateVectors(v, gates, active) {
  let body = '';
  for (let j=0; j<3; j++) {
    const a = gates[j];
    if (!a) continue;
    const x=v.x(a.g), y=v.y(a.s), r=v.k*a.r;
    const circle = `cx="${x}" cy="${y}" r="${r}"`;
    const stroke = j===active ? 2.8 : 2;
    body += `<circle ${circle} fill="none" stroke="#fff" stroke-width="${stroke + 1.8}"/>
      <circle ${circle} fill="${COLORS[j]}" fill-opacity=".085" stroke="${COLORS[j]}" stroke-width="${stroke}"/>`;
    const tx = clamp(x + r * 0.73, P.x + 10, P.x + P.w - 10);
    const ty = clamp(y - r * 0.73, P.y + 10, P.y + P.h - 10);
    if (x>=P.x && x<=P.x+P.w && y>=P.y && y<=P.y+P.h) {
      body += `<circle cx="${tx}" cy="${ty}" r="9" fill="${COLORS[j]}" stroke="white"/>`;
      body += label(tx,ty+4,LETTERS[j],12,'white','middle',700);
    }
  }
  return body;
}

function normalizeGate({g,s,r}) {
  return {g:Number(num(g)), s:Number(num(s)), r:Number(num(r))};
}

function quantileExamples(data) {
  // Explicit illustration, never a cluster classifier. G quantiles are
  // measured on the valid pixels. No claims of identifying chemical species.
  const ordered = data.g.filter(Number.isFinite).sort();
  if (!ordered.length) return [null,null,null];
  const q = p => ordered[Math.floor(p * (ordered.length-1))];
  const r = Math.max(0.006, (q(.9) - q(.1)) / 6);
  return [.15,.5,.85].map(p => {
    const g = q(p);
    const near = data.s.filter((s,i) => Math.abs(data.g[i] - g) <= r/2 && Number.isFinite(s)).sort();
    return normalizeGate({g, s:near[Math.floor(near.length/2)], r});
  });
}

function download(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'PL1_phasor_' + name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}

function saveCsv(data, mask, gates, channel, series) {
  const cfg = data.config;
  // All columns are numbers or fixed labels. Do not export the host filename.
  const fields = data.equivalent
    ? ['source','method','measured','period_ns','period_source','repetition_mhz','harmonic','frequency_mhz']
    : ['channel_1based','series_1based','dt_ns','start_bin','stop_exclusive',
       'period_ns','period_source','harmonic','t0_ns','min_net','background_per_bin','irf_corrected'];
  const params = data.equivalent
    ? [cfg.source,cfg.method,0,cfg.period_ns,cfg.period_source,cfg.repetition_mhz,cfg.harmonic,cfg.frequency_mhz]
    : [channel,series,cfg.dt_ns,cfg.start,cfg.stop,cfg.period_ns,cfg.period_source,cfg.harmonic,cfg.origin_ns,cfg.min_counts,cfg.background,0];
  fields.push(...LETTERS.flatMap(l=>[l+'_g',l+'_s',l+'_radius']));
  const fixed = [...params,...gates.flatMap(a => a ? [a.g,a.s,a.r] : ['','',''])].join(',');
  const original = data.equivalent ? 'source_lifetime_ns' : 'raw_window_counts';
  const chunks = ['x,y,'+original+',valid,g,s,gate_A,gate_B,gate_C,'+fields.join(',')+'\r\n'];
  let rows = [];
  for (let i=0; i<data.n; i++) {
    const ok = Number.isFinite(data.g[i]) && Number.isFinite(data.s[i]);
    const m = mask.bits[i];
    rows.push([i % data.width, Math.floor(i/data.width),Number.isFinite(data.native[i]) ? data.native[i] : '', +ok, ok ? data.g[i] : '',
      ok ? data.s[i] : '', m & 1, (m>>1)&1, (m>>2)&1, fixed].join(',') + '\r\n');
    if (rows.length === 4096) { chunks.push(new Blob(rows)); rows = []; }
  }
  chunks.push(rows.join(''));
  download(new Blob(chunks, {type:'text/csv;charset=utf-8'}), data.equivalent ? 'lifetime_equivalent.csv' : `ch${channel}_t${series}.csv`);
}

function saveImage(svg, data, channel, series, png, scope, gates) {
  const density=scope==='density',w=density?694:W,h=H+(density?62:42);
  const version = (data.equivalent?'lifetime_equivalent':'ch' + channel + '_t' + series) + (density?'_gs':'');
  const copy = svg.cloneNode(true);
  copy.removeAttribute('id');
  copy.setAttribute('width',w);
  copy.setAttribute('height',h);
  copy.setAttribute('viewBox', `0 0 ${w} ${h}`);
  copy.querySelector('#ph-marker').replaceChildren();
  if(density){
    for(const id of ['ph-window','ph-spatial'])copy.querySelector('#'+id).remove();
    copy.querySelector('rect').setAttribute('width',w);
    copy.setAttribute('aria-label',data.equivalent?'Equivalent phasor density from lifetime, not measured':'FLIM phasor density (g, s)');
  }
  const c=data.config;
  const lines=data.equivalent ? [
    `Lifetime TIFF (ns)  ·  ideal single exponential  ·  equivalent, not a measured phasor`,
    `T ${num(c.period_ns)} ns  ·  f ${num(c.repetition_mhz)} MHz  ·  h ${c.harmonic}  ·  h f ${num(c.frequency_mhz)} MHz`,
  ] : [
    `Ch ${channel} / Series ${series}  ·  native [${c.start}, ${c.stop})  ·  Δt ${num(c.dt_ns)} ns  ·  T ${num(c.period_ns)} ns (${c.period_source})  ·  h ${c.harmonic}`,
    `t₀ ${num(c.origin_ns)} ns  ·  b ${num(c.background)} / bin  ·  net ≥ ${num(c.min_counts)}  ·  No IRF correction`,
  ];
  const meta=document.createElementNS('http://www.w3.org/2000/svg','metadata');
  meta.textContent=JSON.stringify(data.equivalent ? {scope,gates,config:c} : {channel,series,scope,gates,config:c});
  copy.prepend(meta);
  const captions=density?lines:[lines.join('  ·  ')];
  copy.insertAdjacentHTML('beforeend',`<rect x="0" y="${H}" width="${w}" height="${h-H}" fill="white"/>`+
    captions.map((text,j)=>label(P.x,H+20+j*20,text,13,ink)).join(''));
  const blob = new Blob([new XMLSerializer().serializeToString(copy)], {type:'image/svg+xml;charset=utf-8'});
  if (!png) { download(blob, version+'.svg'); return; }
  const img = new Image(), url = URL.createObjectURL(blob);
  const canvas = document.createElement('canvas');
  canvas.width = w * 2; canvas.height = h * 2;
  return new Promise((resolve, reject) => {
    img.onload = () => {
      URL.revokeObjectURL(url);
      try {
        canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);
        canvas.toBlob(file => {
          if (!file) { reject(new Error('PNG 生成失败。')); return; }
          download(file, version+'.png');
          resolve();
        }, 'image/png');
      } catch (e) { reject(e); }
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('PNG 生成失败，请改存 SVG。')); };
    img.src = url;
  });
}

const panel = equivalent => `
<div id="ph-studio">
  <form id="ph-settings" autocomplete="off">
    ${equivalent ? `<div class="ph-fields ph-equivalent">
      <label>激发周期 T / ns<input id="ph-period" type="number" min="1e-12" max="1e18" step="any" placeholder="与频率任选一项"></label>
      <span>或</span>
      <label>重复频率 f / MHz<input id="ph-frequency" type="number" min="1e-15" max="1e15" step="any" placeholder="与周期任选一项"></label>
      <label>谐波 h<input id="ph-h" type="number" min="1" max="256" value="1" required></label>`
    : `<div class="ph-fields">
      <label>傅里叶周期 T / ns<input id="ph-period" type="number" min="1e-12" step="any"></label>
      <label>谐波 h<input id="ph-h" type="number" min="1" max="256" value="1" required></label>
      <label>零点 t₀ / ns<input id="ph-origin" type="number" step="any" required></label>
      <label>净光子下限<input id="ph-min" type="number" min="0" value="50" step="any" required></label>
      <label>背景 / bin<input id="ph-bg" type="number" min="0" value="0" step="any" required></label>
      <label>起始 bin<input id="ph-start" type="number" min="0" value="0" required></label>
      <label>结束（不含）<input id="ph-stop" type="number" min="3" required></label>`}
      <button id="ph-run" class="button primary">计算相量</button>
    </div>
  </form>
  <div class="ph-bar ph-top">
    <span id="ph-count"></span><span id="ph-info" role="status"></span>
    <span class="grow"></span>
    ${equivalent ? '' : `<button id="ph-zero" class="text-btn" title="t₀ = 0，使用记录的绝对时间道中心">记录起点</button>
    <button id="ph-peak" class="text-btn" title="t₀ = 全图峰值道的左边缘，并非仪器响应校准">峰值对齐</button>`}
  </div>
  <div id="ph-alert" role="alert" hidden></div>
  <div id="ph-stage" hidden>
    <svg id="ph-graphic" viewBox="0 0 1152 446" role="img" aria-label="${equivalent ? '等效相量密度和寿命图' : '相量密度和原始计数图'}，点击或拖动密度图圈选，点击空间图可查看像素" font-family="${FONT}">
      <rect x="0" y="0" width="1152" height="446" fill="#ffffff"/>
      <g id="ph-plot"></g>
      <g id="ph-gates" clip-path="url(#ph-clip)"></g>
      <g id="ph-window"></g>
      <g id="ph-spatial"></g>
      <g id="ph-marker"></g>
    </svg>
    <div class="ph-bar ph-toolbar">
      <div class="ph-select" role="group" aria-label="当前圆形选区">
        ${LETTERS.map((l,j)=>`<button class="ph-letter" data-gate="${j}" style="--ph-color:${COLORS[j]}" aria-pressed="false">${l}</button>`).join('')}
      </div>
      <div class="ph-controls">
        <label>g<input id="ph-g" type="number" step="any" placeholder="圆心"></label>
        <label>s<input id="ph-s" type="number" step="any" placeholder="圆心"></label>
        <label>半径<input id="ph-r" type="number" min="0.000001" step="any" value="0.04"></label>
      </div>
      <button id="ph-clear" class="text-btn" title="清除当前圆">清除此圈</button>
      <button id="ph-suggest" class="text-btn" title="以 g 的第 15、50、85 百分位及其附近 s 的中位数作为圆心，替换当前三圈；不是自动分类。">分位示例</button>
      <span class="grow"></span>
      <label class="ph-resolution">密度网格<select id="ph-res">
        <option value="4">粗</option><option value="2.5" selected>中</option><option value="1">细</option>
      </select></label>
      <button id="ph-zoom" class="button" aria-pressed="false">放大点云</button>
    </div>
    <div class="ph-bar ph-actions">
      <div class="ph-reading">
        <span id="ph-cursor">左图点击选圆心，按住拖动调半径；点击右图反查像素。</span>
        <small id="ph-summary"></small>
      </div>
      <span class="grow"></span>
      <button id="ph-csv" class="button" title="逐像素 g、s、${equivalent?'源寿命':'计数'}、三圈掩膜和参数">数据 CSV</button>
      <label class="ph-resolution">导出范围<select id="ph-scope">
        <option value="full">完整图版</option><option value="density">仅 g–s 相量图</option>
      </select></label>
      <button id="ph-svg"  class="button" title="坐标、文字和选圈为矢量；密度与图像以像素嵌入">图版 SVG</button>
      <button id="ph-png" class="button primary">图版 PNG</button>
    </div>
  </div>
  <div class="ph-help">
    ${equivalent ? `<b>等效投影，不是实测相量。</b>把原图每个有效寿命 τ 当作单指数，按 ω = 2πh / T 映射到蓝色半圆；g = 1 / (1 + (ωτ)²)，s = ωτg。
    这能圈选相近寿命，但平均寿命不能还原多指数成分。仅取原值为正且有限的像素，忽略色标与显示归一化。`
    : `<b>未校正 IRF。</b>周期留空仅按原始记录跨度投影，不推断激光频率。峰值对齐使用全图峰值道左边缘。
    蓝色半圆是理想单指数参考，截窗、噪声和仪器响应都可能使点偏离。圈选只标出像素，不判定物质或寿命。`}
  </div>
</div>`;

export function openPhasor({modal, post, workspace}) {
  const equivalent = workspace?.tiff_kind==='lifetime' && !workspace.phasor_block;
  if (!equivalent && (!workspace?.n || !workspace.dt)) {
    modal('FLIM 相量图', '<p>请打开带衰减曲线的 TDFlim，或将未归一化的 ns 寿命 TIFF 作为单指数等效投影。</p>');
    return;
  }
  modal(equivalent?'寿命 TIFF · 单指数等效相量':'FLIM 相量图 · 圈选回投', panel(equivalent), true);
  const root = document.getElementById('ph-studio');
  const by = key => root.querySelector('#ph-' + key);
  const channel = workspace.channel + 1, series = (workspace.meta?.series ?? 0) + 1;
  const peakBin=workspace.raw_peak??workspace.peak;
  const peak = Number.isInteger(peakBin)&&peakBin>=0 ? peakBin*workspace.dt : 0;
  const svg = by('graphic');
  const sourceEpoch = workspace.epoch;
  let data, view, grid, mask, selected = 0, zoom = false, pending = false, modified = false;
  let gates = [null, null, null], drag = null, illustrated = false;
  let marker = -1;
  if (equivalent) {
    by('info').textContent='请填写采集时的周期或重复频率。两者满足 T (ns) = 1000 / f (MHz)。';
    by('period').oninput=()=>{if(by('period').value!=='')by('frequency').value='';};
    by('frequency').oninput=()=>{if(by('frequency').value!=='')by('period').value='';};
    by('res').value='4';
  } else {
    by('period').placeholder = '记录 ' + num(workspace.n * workspace.dt);
    by('origin').value = peak;
    by('start').max = workspace.n - 3;
    by('stop').max = workspace.n;
    by('stop').value = workspace.n;
    by('peak').disabled = !Number.isInteger(peakBin)||peakBin<0;
    by('zero').onclick = () => { by('origin').value = 0; dirty(); };
    by('peak').onclick = () => { by('origin').value = peak; dirty(); };
  }

  function alert(message = '') {
    by('alert').textContent = message;
    by('alert').hidden = !message;
  }
  function synced() {
    for (const id of ['png','svg','csv']) by(id).disabled = pending || modified || !data;
    by('stage').classList.toggle('ph-stale', modified || pending);
    by('run').disabled = pending;
  }
  function dirty() {
    modified = true;
    synced();
    alert(data?'参数已更改，点击「计算相量」刷新。重算后需按新坐标重新圈选。':'');
  }
  by('settings').addEventListener('input', dirty);

  function redrawPlot() {
    view = viewport(data, zoom);
    grid = density(data, view, Number(by('res').value));
    by('plot').innerHTML = plotBase(view, grid, zoom, data.equivalent);
    by('zoom').textContent = zoom ? '还原全景' : '放大点云';
    by('zoom').setAttribute('aria-pressed', String(zoom));
  }
  function markPixel(i) {
    marker = i;
    if (i < 0) { by('marker').replaceChildren(); return; }
    const x = (i % data.width + 0.5) / data.width, y = (Math.floor(i / data.width)+0.5) / data.height;
    const ring = (cx,cy) => `<circle cx="${cx}" cy="${cy}" r="5" stroke="#142249" fill="none" stroke-width="3"/><circle cx="${cx}" cy="${cy}" r="5" stroke="white" fill="none" stroke-width="1.4"/>`;
    let body = '';
    if (Number.isFinite(data.g[i]) && Number.isFinite(data.s[i])) body += ring(view.x(data.g[i]),view.y(data.s[i]));
    topBoxes.forEach(tile => {
      const box = imageBox(data, tile);
      body += ring(box.x + x * box.w, box.y + y * box.h);
    });
    by('marker').innerHTML = body;
  }
  function updateGates() {
    by('gates').innerHTML = gateVectors(view, gates, selected);
    mask = maskData(data, gates);
    by('spatial').innerHTML = renderMaps(data, gates, mask);
    by('summary').textContent =
      (illustrated ? '分位示例（非分类） · ' : '') +
      LETTERS.map((l,j) => l + '  ' + countFmt(mask.totals[j]) + ' px').join('　') +
      '　重叠 ' + countFmt(mask.multiple) + ' px（黄色）';
    if (marker >= 0) inspect(marker);
    by('clear').disabled = !gates[selected];
  }
  function syncGateInputs() {
    const gate = gates[selected];
    by('g').value = gate ? num(gate.g) : '';
    by('s').value = gate ? num(gate.s) : '';
    if (gate) by('r').value = num(gate.r);
    by('clear').disabled = !gate;
    for (const button of root.querySelectorAll('[data-gate]')) {
      button.setAttribute('aria-pressed', String(Number(button.dataset.gate) === selected));
    }
    by('gates').innerHTML = gateVectors(view,gates,selected);
  }
  for (const button of root.querySelectorAll('[data-gate]')) {
    button.onclick = () => { selected = Number(button.dataset.gate); syncGateInputs(); };
  }
  by('res').onchange = redrawPlot;
  by('zoom').onclick = () => {
    zoom = !zoom;
    redrawPlot(); syncGateInputs(); markPixel(marker);
  };
  by('clear').onclick = () => {
    illustrated = false;
    gates[selected] = null;
    syncGateInputs(); updateGates();
  };
  by('suggest').onclick = () => {
    gates = quantileExamples(data);
    illustrated = true;
    syncGateInputs(); updateGates();
  };
  for (const id of ['g', 's', 'r']) {
    by(id).onchange = () => {
      const read = field => by(field).value;
      if (!validNumber(read('r')) || Number(read('r')) < 1e-6 || Number(read('r')) > 1e30) {
        alert('半径须为正数，最小 0.000001。'); by('r').value = gates[selected]?.r ?? 0.04; return;
      }
      if (!validNumber(read('g')) || !validNumber(read('s'))) {
        if (gates[selected]) syncGateInputs();
        return;
      }
      const gate = {g:Number(read('g')),s:Number(read('s')),r:Number(read('r'))};
      if (Math.abs(gate.g)>1e30 || Math.abs(gate.s)>1e30) {
        alert('圆心超出范围。'); syncGateInputs(); return;
      }
      if (!modified) alert();
      illustrated = false;
      gates[selected] = gate;
      updateGates();
    };
  }

  function where(event) {
    const point = svg.createSVGPoint();
    point.x = event.clientX; point.y = event.clientY;
    return point.matrixTransform(svg.getScreenCTM().inverse());
  }
  function inside(point, box) {
    return point.x >= box.x && point.y >= box.y && point.x < box.x+box.w && point.y < box.y+box.h;
  }
  function mapIndex(point) {
    for (const outer of [...topBoxes, ...smallBoxes.filter((_,j) => gates[j])]) {
      const box = imageBox(data, outer);
      if (!inside(point,box)) continue;
      return Math.floor((point.y - box.y) / box.h * data.height) * data.width +
             Math.floor((point.x - box.x) / box.w * data.width);
    }
    return -1;
  }
  function inspect(i) {
    const names = LETTERS.filter((_,j)=>mask.bits[i] & (1<<j));
    const value = Number.isFinite(data.g[i])
      ? `g ${num(data.g[i])}　s ${num(data.s[i])}${names.length ? '　'+names.join('+') : ''}`
      : equivalent ? '非正或无效寿命，未投影' : '低于阈值或无净计数';
    const source=equivalent ? (Number.isFinite(data.native[i]) ? 'τ '+num(data.native[i])+' ns' : 'τ —')
                            : countFmt(data.native[i])+' counts';
    by('cursor').textContent = `X ${i%data.width}　Y ${Math.floor(i/data.width)}　${source}　${value}`;
  }
  function gesture(point) {
    const g=view.g(point.x), s=view.s(point.y);
    if (Math.hypot(g-drag.g,s-drag.s) * view.k > 3) drag.r = Math.hypot(g-drag.g,s-drag.s);
    gates[selected] = normalizeGate(drag);
    syncGateInputs();
  }
  svg.addEventListener('pointerdown', event => {
    if (!data || event.button !== 0 || !event.isPrimary || pending || modified) return;
    const point=where(event);
    if (inside(point,P)) {
      svg.setPointerCapture(event.pointerId);
      drag = {g:view.g(point.x), s:view.s(point.y), r:Math.max(1e-6,Number(by('r').value)||0.04),
              prior:gates[selected]};
      markPixel(-1); gesture(point);
    } else {
      const i=mapIndex(point);
      markPixel(i); if (i>=0) inspect(i);
    }
  });
  svg.addEventListener('pointermove', event => {
    if (!data || !event.isPrimary || pending || modified) return;
    const p=where(event);
    if (drag) {
      gesture(p);
      by('cursor').textContent = `${LETTERS[selected]}　g ${num(drag.g)}　s ${num(drag.s)}　r ${num(drag.r)}`;
    } else if (inside(p,P)) {
      const col = Math.floor((p.x-P.x) * grid.cols/P.w);
      const row = Math.floor((p.y-P.y) * grid.rows/P.h);
      by('cursor').textContent = `g ${num(view.g(p.x))}　s ${num(view.s(p.y))}　当前格 ${grid.cells[row*grid.cols+col]} px · 点击圈选，拖动调半径`;
    } else {
      const i = mapIndex(p);
      if (i>=0) inspect(i);
    }
  });
  svg.addEventListener('pointerup', event => {
    if (!drag || !event.isPrimary) return;
    gesture(where(event)); drag = null; illustrated = false; updateGates();
  });
  svg.addEventListener('lostpointercapture', () => {
    if (!drag) return;
    gates[selected] = drag.prior;
    drag = null; syncGateInputs();
  });
  svg.addEventListener('pointerleave', () => {
    if (marker>=0) inspect(marker);
    else by('cursor').textContent = '左图点击选圆心，按住拖动调半径；点击右图反查像素。';
  });
  for (const format of ['png', 'svg', 'csv']) {
    by(format).onclick = async () => {
      try {
        if (!data || pending || modified || drag) return;
        if (format==='csv') saveCsv(data,mask,gates,channel,series);
        else await saveImage(svg,data,channel,series,format==='png',by('scope').value,gates);
      } catch (ex) { alert(ex.message); }
    };
  }

  async function project() {
    if (pending || !by('settings').reportValidity()) return;
    const value = key => Number(by(key).value);
    if (equivalent && by('period').value==='' && by('frequency').value==='') {
      alert('请先填写激发周期或重复频率，两项任选一项。');
      by('period').focus();
      return;
    }
    const params = equivalent ? {
      period_ns:by('period').value==='' ? null : value('period'),
      repetition_mhz:by('frequency').value==='' ? null : value('frequency'),
      harmonic:value('h'),
    } : {
      period_ns:by('period').value === '' ? null : value('period'),
      harmonic:value('h'), origin_ns:value('origin'), min_counts:value('min'),
      background:value('bg'), start:value('start'), stop:value('stop'),
    };
    modified=false; pending=true; synced(); alert();
    by('info').textContent = equivalent?'正在计算单指数等效坐标…':'正在投影原始衰减曲线…';
    try {
      const packet = await post('phasor',{epoch:sourceEpoch,params});
      if (!root.isConnected || modified) return;
      data = decode(packet);
      const c = data.config;
      by('count').textContent = (equivalent?'等效投影':`Ch ${channel}`)+`　${countFmt(data.valid)} / ${countFmt(data.n)} px`;
      by('info').textContent = equivalent
        ? `T ${num(c.period_ns)} ns · f ${num(c.repetition_mhz)} MHz · h × f = ${num(c.frequency_mhz)} MHz · 非实测相量`
        : `${c.period_source==='record'?'记录跨度':'手动周期'} ${num(c.period_ns)} ns · ${num(c.frequency_mhz)} MHz · ${c.origin_ns===peak ? '峰值对齐' : 't₀='+num(c.origin_ns)+' ns'}`;
      if (!data.valid) alert(equivalent?'没有正的有限寿命值，请核对源图及单位。':'没有达到要求的像素。请核对积分范围、背景与净光子下限。');
      by('suggest').disabled = !data.valid;
      by('stage').hidden = false;
      selected = 0; marker = -1; drag = null; zoom = false;
      illustrated = Boolean(workspace.meta?.synthetic && data.valid);
      gates = illustrated ? quantileExamples(data) : [null,null,null];
      by('r').value = '0.04';
      by('cursor').textContent = '左图点击选圆心，按住拖动调半径；点击右图反查像素。';
      by('window').innerHTML = imagePanel(data, topBoxes[0], mapImage(data,null,'raw'),
                                         label(694,25,equivalent?'Lifetime (ns)':'Window counts',16,ink,'start',650),'ph-raw');
      redrawPlot(); markPixel(-1); syncGateInputs(); updateGates();
    } catch (ex) {
      modified = true; alert(ex.message); by('info').textContent = '请检查相量参数';
    } finally {
      pending = false; synced();
    }
  }
  by('settings').onsubmit = event => { event.preventDefault(); project(); };
  if (!equivalent) project();
  else synced();
}
