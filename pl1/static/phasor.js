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
// Only the numeric standard and its acquisition settings can be held across
// two imports in this page. Never put a measurement in the period preferences.
let heldReference = null;
const periodLabel = c => ({
  provisional:'UNCONFIRMED', device_default:'device '+c.device_slot, record:'record, not laser',
  manual:'manual T', manual_period_ns:'manual T', manual_repetition_mhz:'manual f',
})[c.period_source];
const coverageLabel = c => ({
  integer:'整周期窗', near_integer:'接近整周期，仍有偏差', non_integer:'非整周期窗',
  partial:'不足一个周期', record_span:'按记录跨度投影，非激发周期',
})[c.coverage_status];
const referenceKey = (c, channel) => [channel,c.period_ns,c.harmonic,c.dt_ns,c.start,c.stop].join('/');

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
  const g0 = packet.g_uncorrected ? unpack(packet.g_uncorrected, n) : null;
  const s0 = packet.s_uncorrected ? unpack(packet.s_uncorrected, n) : null;
  const native = unpack(equivalent ? packet.lifetime_ns : packet.count, n);
  let xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity, maxNative = 0;
  let sumG = 0, sumS = 0, outside = 0;
  for (let i = 0; i < n; i++) {
    if (Number.isFinite(native[i])) maxNative = Math.max(maxNative, native[i]);
    if (!Number.isFinite(g[i]) || !Number.isFinite(s[i])) continue;
    sumG += g[i]; sumS += s[i];
    if (s[i] < -1e-12 || Math.hypot(g[i] - .5, s[i]) > .5 + 1e-12) outside++;
    xmin = Math.min(xmin, g[i]); xmax = Math.max(xmax, g[i]);
    ymin = Math.min(ymin, s[i]); ymax = Math.max(ymax, s[i]);
  }
  return {width, height, g, s, g0, s0, native, equivalent, maxNative, n, xmin, xmax, ymin, ymax,
          meanG:sumG / packet.valid, meanS:sumS / packet.valid, outside,
          valid: packet.valid, config: packet.config};
}

// Preserve equal x/y units in both overview and data zoom. Include all
// eligible observations, even those beyond the ideal reference arc.
function viewport(data, zoom, focus) {
  let {xmin, xmax, ymin, ymax} = data;
  if (focus && data.valid) {
    // Explicit display-only crop; the masks and CSV retain every pixel.
    const bounds = key => {
      const sorted = data[key].filter(Number.isFinite).sort();
      const edge = Math.floor(.01 * sorted.length);
      return [sorted[edge], sorted[sorted.length - 1 - edge]];
    };
    [xmin, xmax] = bounds('g'); [ymin, ymax] = bounds('s');
  } else if (!zoom || !data.valid) {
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
  let max = 0, shown = 0;
  for (let i = 0; i < data.n; i++) {
    if (!Number.isFinite(data.g[i]) || !Number.isFinite(data.s[i])) continue;
    const x = Math.floor((v.x(data.g[i]) - P.x) / P.w * cols);
    const y = Math.floor((v.y(data.s[i]) - P.y) / P.h * rows);
    if (x >= 0 && x < cols && y >= 0 && y < rows) {
      max = Math.max(max, ++cells[y*cols + x]); shown++;
    }
  }
  const rgb = raster(cols, rows, dst => {
    for (let i = 0; i < cells.length; i++) {
      if (!cells[i]) continue;
      const color = densityColor(max > 1 ? Math.log(cells[i]) / Math.log(max) : 0);
      dst.set(color, 4 * i);
      dst[4 * i + 3] = 255;
    }
  });
  return {rgb, cols, rows, max, cells, shown};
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

function plotBase(view, grid, zoom, data) {
  const {equivalent, config:c} = data;
  const title = equivalent ? 'Lifetime TIFF  /  Equivalent g, s'
    : c.irf_corrected ? 'TDFlim  /  Reference corrected' : 'TDFlim  /  Uncalibrated';
  let body = `<defs><clipPath id="ph-clip"><rect x="${P.x}" y="${P.y}" width="${P.w}" height="${P.h}"/></clipPath></defs>`;
  body += label(P.x, 25, title, 16, ink, 'start', 650);
  body += label(P.x + P.w, 25, equivalent ? 'Single lifetime model  ·  not measured' : 'Blue arc: ideal single exponential only', 12, '#33759f', 'end');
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
  if (!zoom && view.k > 350 && (equivalent || c.irf_corrected)) {
    // Lifetime ticks belong to the *ideal* ruler only. Do not label raw
    // uncalibrated, phase-shifted observations as lifetimes.
    for (const u of [.25, .5, 1, 2, 4]) {
      const g = 1 / (1 + u*u), s = u*g, tau = u*c.period_ns/(2*Math.PI*c.harmonic);
      const dist = (radius, v) => .5 + (v - .5)*radius;
      body += line(view.x(g),view.y(s),view.x(dist(.975,g)),view.y(.975*s),'#4582ab',1.3);
      body += label(view.x(dist(.865,g)),view.y(.865*s)+4,Number(tau.toPrecision(3))+' ns',11,'#487491','middle');
    }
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
  const clipped = data.valid - grid.shown;
  body += label(P.x+P.w, 429, `In view: ${countFmt(grid.shown)} / ${countFmt(data.valid)} px` +
    (clipped ? `  ·  ${countFmt(clipped)} outside view` : ''), 12, clipped ? '#a95418' : faint, 'end');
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

function saveCsv(data, mask, gates, channel, series, frame) {
  const cfg = data.config;
  // All columns are numbers or fixed labels. Do not export the host filename.
  const fields = ['source','method','measured','period_ns','period_source','device_slot',
    'period_warning','repetition_mhz','harmonic','frequency_mhz'];
  const params = [cfg.source,cfg.method,+cfg.measured,cfg.period_ns,cfg.period_source,cfg.device_slot,
    cfg.period_source==='provisional' ? 'UNCONFIRMED' : cfg.period_source==='record' ? 'NOT_EXCITATION' : '',
    cfg.repetition_mhz,cfg.harmonic,cfg.frequency_mhz];
  if (!data.equivalent) {
    if(frame){
      fields.push('frame_1based','frame_count');
      params.push(frame.number,frame.count);
    }
    const ref = cfg.reference;
    fields.push('channel_1based','series_1based','dt_ns','start_bin','stop_exclusive',
      't0_ns','origin_source','min_net','background_per_bin','window_ns','coverage_cycles',
      'coverage_status','background_warning','set_start','set_stop_exclusive','occupied_start','occupied_stop_exclusive',
      'irf_corrected','reference_g','reference_s','reference_tau_ns','factor_real','factor_imag');
    params.push(channel,series,cfg.dt_ns,cfg.start,cfg.stop,cfg.origin_ns,cfg.origin_source,
      cfg.min_counts,cfg.background,cfg.window_ns,cfg.coverage_cycles,cfg.coverage_status,
      cfg.background_warning ? 'CHECK_ZERO_EDGES' : '',
      cfg.active_bins?.[0],cfg.active_bins?.[1],cfg.occupied_span?.[0],cfg.occupied_span?.[1],
      +cfg.irf_corrected,ref?.g,ref?.s,ref?.tau_ns,ref?.factor_real,ref?.factor_imag);
  }
  fields.push(...LETTERS.flatMap(l=>[l+'_g',l+'_s',l+'_radius']));
  const fixed = [...params,...gates.flatMap(a => a ? [a.g,a.s,a.r] : ['','',''])].join(',');
  const original = data.equivalent ? 'source_lifetime_ns' : 'raw_window_counts';
  const rawFields = data.g0 ? 'g_uncorrected,s_uncorrected,' : '';
  const chunks = ['x,y,'+original+',valid,g,s,gate_A,gate_B,gate_C,'+rawFields+fields.join(',')+'\r\n'];
  let rows = [];
  for (let i=0; i<data.n; i++) {
    const ok = Number.isFinite(data.g[i]) && Number.isFinite(data.s[i]);
    const m = mask.bits[i];
    rows.push([i % data.width, Math.floor(i/data.width),Number.isFinite(data.native[i]) ? data.native[i] : '', +ok, ok ? data.g[i] : '',
      ok ? data.s[i] : '', m & 1, (m>>1)&1, (m>>2)&1,
      ...(data.g0 ? [ok ? data.g0[i] : '',ok ? data.s0[i] : ''] : []), fixed].join(',') + '\r\n');
    if (rows.length === 4096) { chunks.push(new Blob(rows)); rows = []; }
  }
  chunks.push(rows.join(''));
  download(new Blob(chunks, {type:'text/csv;charset=utf-8'}), data.equivalent ? 'lifetime_equivalent.csv' : `ch${channel}_t${series}${frame?'_frame'+frame.number:''}.csv`);
}

function saveImage(svg, data, channel, series, png, scope, gates, view, grid, focus, zoom, frame) {
  const density=scope==='density',w=density?694:W,h=H+(density?62:42);
  const version = (data.equivalent?'lifetime_equivalent':'ch' + channel + '_t' + series + (frame?'_frame'+frame.number:'')) + (density?'_gs':'');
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
  const period = `T ${num(c.period_ns)} ns (${periodLabel(c)})  ·  h ${c.harmonic}  ·  ${num(c.frequency_mhz)} MHz`;
  const ref = c.reference;
  const support = c.active_bins ? `SET [${c.active_bins})`
    : c.occupied_span ? `observed [${c.occupied_span})${c.background_warning?' · CHECK ZERO EDGES':''}` : '';
  const lines=data.equivalent ? [period,
    'Lifetime TIFF (ns)  ·  theoretical single exponential  ·  not measured',
  ] : [
    `${period}  ·  Ch ${channel} / Series ${series}${frame?' / Frame '+frame.number+'/'+frame.count:''}  ·  Δt ${num(c.dt_ns)} ns`,
    `[${c.start}, ${c.stop})  ·  ${num(c.coverage_cycles)} T (${c.coverage_status})  ·  t₀ ${num(c.origin_ns)} ns (${c.origin_source})  ·  b ${num(c.background)}/bin  ·  net ≥ ${num(c.min_counts)}`,
    ref ? `Reference ratio: g ${num(ref.g)}, s ${num(ref.s)}, τ ${num(ref.tau_ns)} ns  ·  continuous approximation`
        : 'No IRF correction' + (support ? '  ·  '+support : ''),
  ];
  const meta=document.createElementNS('http://www.w3.org/2000/svg','metadata');
  const display = {view:focus?'central':zoom?'all_data':'overview',cols:grid.cols,rows:grid.rows,
    valid:data.valid,shown:grid.shown,max_per_cell:grid.max,weight:'one_pixel',scale:'log',
    bounds:[view.g(P.x),view.g(P.x+P.w),view.s(P.y+P.h),view.s(P.y)]};
  meta.textContent=JSON.stringify({...(data.equivalent?{}:{channel,series}),
    ...(frame?{frame_1based:frame.number,frame_count:frame.count}:{}),scope,gates,config:c,display});
  copy.prepend(meta);
  const captions=density || data.equivalent ? lines : [lines[0]+'  ·  '+lines[2], lines[1]];
  copy.insertAdjacentHTML('beforeend',`<rect x="0" y="${H}" width="${w}" height="${h-H}" fill="white"/>`+
    captions.map((text,j)=>label(P.x,H+15+j*18,text,Math.min(12.5,(w-P.x-16)/(.62*text.length)),
      !j && c.period_source==='provisional' ? '#a35114' : ink)).join(''));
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
  <div class="ph-path">
    ${equivalent ? `<p><b>每个像素只有一个寿命值，所以只能画出一段弧。</b>要看实测点云，请先导出这里的结果，再打开同次 TDFlim → 选通道 → 实验性功能 → FLIM 相量图。</p>
      <button class="button" id="ph-open-raw">改用原始 TDFlim</button>`
    : `<p><b>按原始光子计数投影。</b>每个合格像素一票，不使用拟合寿命。峰道中心仅是近似峰位对齐，并非 IRF 校准。比较样品前请统一零点并核对参考。</p>`}
  </div>
  <form id="ph-settings" autocomplete="off" novalidate>
    <div class="ph-fields ${equivalent?'ph-tiff':'ph-trace'}">
      <label><span id="ph-period-label">激发周期 T / ns</span><input id="ph-period" type="number" min="1e-12" max="1e18" step="any"></label>
      <label><span id="ph-freq-label">重复频率 f / MHz</span><input id="ph-frequency" type="number" min="1e-15" max="1e15" step="any"></label>
      <label>谐波 h<input id="ph-h" type="number" min="1" max="256" value="1" required></label>
      ${equivalent ? '' : `
      <label>零点 t₀ / ns<input id="ph-origin" type="number" step="any" required></label>
      <label>净光子下限<input id="ph-min" type="number" min="0" value="50" step="any" required></label>
      <label>背景 / bin<input id="ph-bg" type="number" min="0" value="0" step="any" required></label>
      <label>起始 bin<input id="ph-start" type="number" min="0" value="0" required></label>
      <label>结束（不含）<input id="ph-stop" type="number" min="3" required></label>`}
      <button id="ph-run" class="button primary">计算相量</button>
    </div>
    <div class="ph-bar ph-presets">
      <select id="ph-device" aria-label="设备编号，手动选择">
        ${[1,2,3,4].map(i=>`<option value="${i}">设备 ${i}</option>`).join('')}
      </select>
      <span id="ph-source" role="status"></span>
      <button type="button" class="text-btn" id="ph-save" title="仅在这台电脑上保存所选设备编号和周期，供下次导入使用">核实并保存为默认</button>
      <button type="button" class="text-btn" id="ph-load" title="仅使用当前设备已保存的周期或内置暂定值">还原周期</button>
      <button type="button" class="text-btn" id="ph-forget" title="只清除所选设备保存的周期">清除该默认</button>
      <span class="grow"></span>
      ${equivalent ? '<span>修改任一项即可换算另一项 · T = 1000 / f</span>' : `
      <button type="button" class="text-btn" id="ph-record" title="按主界面快捷层重算，清除选圈：全窗、记录跨度、t₀=0、h=1、背景和下限均为 0，关闭参考校正。不改设备默认。">同步快捷 G/S</button>
      <button type="button" class="text-btn" id="ph-zero" title="设为第 0 道左边缘">记录零点</button>
      <button type="button" class="text-btn" id="ph-peak" title="用全图求和峰道的中心作相位零点，不是仪器校正">峰道中心</button>
      <button type="button" class="text-btn" id="ph-setup" aria-expanded="false">参考校正 ▾</button>`}
    </div>
    ${equivalent ? '' : `<div id="ph-reference" hidden>
      <div class="ph-bar">
        <label class="ph-check"><input type="checkbox" id="ph-correct">启用单频校正</label>
        <span id="ph-pooled"></span><span class="grow"></span>
        <button type="button" class="button" id="ph-hold" title="仅暂存本页的数值和设置，不保存文件或名称。请确认当前是标准样品。">将本图暂存为标准</button>
        <button type="button" class="button" id="ph-recall">填入暂存标准</button>
        <button type="button" class="text-btn" id="ph-discard">清除暂存</button>
      </div>
      <fieldset class="ph-fields" id="ph-ref-controls" disabled hidden>
        <label>实测标准 g<input id="ph-ref-g" type="number" step="any" min="-1" max="1" required></label>
        <label>实测标准 s<input id="ph-ref-s" type="number" step="any" min="-1" max="1" required></label>
        <label>已知 τ / ns（IRF 填 0）<input id="ph-ref-tau" type="number" step="any" min="0" required></label>
        <label class="ph-check"><input id="ph-confirm" type="checkbox" required>已核对真实周期、通道、谐波、道宽、积分窗和记录零点一致</label>
      </fieldset>
      <p id="ph-cal-note"></p>
    </div>`}
  </form>
  <div class="ph-bar ph-top">
    <span id="ph-count"></span><span id="ph-info" role="status"></span>
    <span class="grow"></span><span id="ph-stat"></span>
  </div>
  <div id="ph-coverage" hidden></div>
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
        <option value="6">疏</option><option value="4" selected>中</option><option value="2.5">密</option><option value="1">细</option>
      </select></label>
      <button id="ph-zoom" class="button" aria-pressed="false">放大点云</button>
      <button id="ph-focus" class="button" aria-pressed="false" title="按 g、s 各自第 1–99 百分位加留白，显示范围外的点仍参加选圈及 CSV 导出">聚焦主体</button>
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
    : `<b>蓝弧仅是理想单指数参考。</b>时间偏移、截窗、背景、混合衰减与仪器响应均可使点偏离。参考校正仅做单频复数比值换算；峰位对齐不能代替它。选圈不判定物质或寿命。`}
  </div>
</div>`;

export function openPhasor({modal, post, workspace, openRaw}) {
  const equivalent = workspace?.tiff_kind==='lifetime' && !workspace.phasor_block;
  if (!equivalent && (!workspace?.n || !workspace.dt)) {
    modal('FLIM 相量图', '<p>请打开带衰减曲线的 TDFlim，或将未归一化的 ns 寿命 TIFF 作为单指数等效投影。</p>');
    return;
  }
  modal(equivalent?'寿命 TIFF · 单指数等效相量':'FLIM 相量图 · 圈选回投', panel(equivalent), true);
  const root = document.getElementById('ph-studio');
  const by = key => root.querySelector('#ph-' + key);
  const channel = (workspace.meta?.channel_ids?.[workspace.channel] ?? workspace.channel) + 1;
  const series = (workspace.meta?.series ?? 0) + 1;
  const frame = workspace.meta?.frame_count>1 ?
      {number:workspace.meta.frame+1,count:workspace.meta.frame_count} : null;
  const peakBin=workspace.raw_peak??workspace.peak;
  const hasPeak=Number.isInteger(peakBin)&&peakBin>=0&&workspace.total>0;
  const peak = hasPeak ? (peakBin+.5)*workspace.dt : 0;
  const svg = by('graphic');
  const sourceEpoch = workspace.epoch;
  let data, view, grid, mask, selected = 0, zoom = false, focus = false, pending = false, modified = false;
  let gates = [null, null, null], drag = null, illustrated = false;
  let marker = -1, saving = false, periodMode = 'preset', peakAligned = hasPeak;
  let settings = workspace.phasor_defaults, savedOrigin, boundKey = null;
  const device = () => Number(by('device').value);
  const saved = () => settings.periods[device()-1];
  const value = key => by(key).valueAsNumber;
  const enteredPeriod = () => periodMode === 'frequency' ? 1000/value('frequency') : value('period');
  const record = workspace.n * workspace.dt;
  by('device').value = settings.active;

  function alert(message = '') {
    by('alert').textContent = message;
    by('alert').hidden = !message;
  }
  function validPeriod() {
    return ['period','frequency'].every(id => validNumber(by(id).value) && by(id).validity.valid);
  }
  function displayPeriod(period, mode) {
    periodMode = mode;
    by('period').value = period;
    by('frequency').value = Number((1000/period).toPrecision(13));
  }
  function restore() {
    displayPeriod(saved() ?? settings.fallback_ns, 'preset');
  }
  function syncDefault() {
    const rec = periodMode === 'record', preset = periodMode === 'preset';
    by('period-label').textContent = rec ? '记录跨度 / ns' : '激发周期 T / ns';
    by('freq-label').textContent = rec ? '傅里叶基频 / MHz' : '重复频率 f / MHz';
    const note = by('source');
    note.className = 'pill '+ (rec || preset && !saved() ? 'warm' : preset ? 'ok' : '');
    note.textContent = rec ? '记录跨度 ≠ 激发周期' : !preset ? '本次输入 · 未保存'
      : saved() ? '已保存的周期' : '暂定值 · 请核实激发频率';
    by('device').disabled = saving;
    by('save').disabled = pending || saving || rec || !validPeriod() || Boolean(settings.warning);
    by('save').textContent = saving ? '保存中…' : '核实并保存为默认';
    by('save').hidden = Boolean(preset && saved() && device() === settings.active);
    by('load').hidden = preset;
    by('forget').hidden = !saved();
    by('load').disabled = by('forget').disabled = saving;
  }
  function syncReference() {
    const on = by('correct').checked, c = data?.config;
    const pooled = c?.pooled_uncorrected_t0_zero;
    const block = c?.period_source==='provisional' ? '校正前须核实周期，手动输入或保存为默认。' : c?.calibration_block;
    by('hold').disabled = pending || modified || on || !pooled || Boolean(block);
    by('recall').disabled = by('discard').disabled = !heldReference;
    by('pooled').textContent = pooled && !modified
      ? `合格像素合并 · 未校正 t₀=0：g ${num(pooled.g)}　s ${num(pooled.s)}` : '';
    by('cal-note').textContent = (block && !modified ? block+' ' : '') +
      (on ? '校正锁定记录零点，参考坐标也须以记录起点计算。实测 IRF 的已知寿命填 0。'
          : '先打开同条件标准样品并暂存合并坐标，再打开待测数据填入；也可手动输入。暂存不写入设备默认，刷新即清除。');
  }
  function synced() {
    for (const id of ['png','svg','csv']) by(id).disabled = pending || saving || modified || !data;
    by('stage').classList.toggle('ph-stale', modified || pending);
    by('run').disabled = pending || saving;
    syncDefault();
    if (!equivalent) syncReference();
  }
  function dirty(event) {
    if (!equivalent && event?.target !== by('confirm')) by('confirm').checked = false;
    modified = true;
    by('coverage').hidden = true;
    by('stat').textContent = by('count').textContent = by('info').textContent = '';
    synced();
    alert(data?'参数已更改，点击「计算相量」刷新。重算后需按新坐标重新圈选。':'');
  }
  by('settings').addEventListener('input', dirty);
  for (const key of ['period','frequency']) {
    by(key).oninput = () => {
      periodMode = key;
      const v = value(key);
      by(key==='period'?'frequency':'period').value = Number.isFinite(v) && v > 0
        ? Number((1000/v).toPrecision(13)) : '';
    };
  }
  by('device').onchange = by('load').onclick = () => { restore(); dirty(); };
  async function changeDefault(action) {
    if (saving || pending || (action==='save' && (!validPeriod() || periodMode==='record'))) return;
    const slot = device(), period = enteredPeriod(), mode = periodMode;
    saving = true; synced();
    try {
      const update = {epoch:sourceEpoch, action, slot};
      if (action==='save') update.period_ns = period;
      settings = workspace.phasor_defaults = await post('phasor-defaults',update);
      if (!root.isConnected) return;
      if (settings.warning) throw new Error(settings.warning);
      if (device() === slot && periodMode===mode && enteredPeriod()===period) restore();
      dirty();
    } catch (ex) { alert(ex.message); }
    finally { saving = false; synced(); }
  }
  by('save').onclick = () => changeDefault('save');
  by('forget').onclick = () => changeDefault('clear');
  restore();
  if (equivalent) {
    by('open-raw').onclick = () => openRaw();
  } else {
    const [lo,hi] = workspace.meta?.active_bins || [0, workspace.n];
    by('origin').value = peak;
    by('origin').oninput = () => { peakAligned=false; };
    by('start').max = workspace.n - 3;
    by('stop').max = workspace.n;
    by('start').value = lo; by('stop').value = hi;
    by('peak').disabled = !hasPeak;
    by('zero').onclick = () => { by('origin').value = 0; peakAligned=false; dirty(); };
    by('peak').onclick = () => { by('origin').value = peak; peakAligned=true; dirty(); };
    by('record').onclick = () => {
      if (pending || saving) return;
      if (by('correct').checked) enableReference(false);
      displayPeriod(record,'record');
      peakAligned=false;
      by('origin').value = by('min').value = by('bg').value = by('start').value = 0;
      by('h').value = 1; by('stop').value = workspace.n;
      dirty(); project();
    };
    by('setup').onclick = () => {
      const visible = by('reference').hidden;
      by('reference').hidden = !visible;
      by('setup').setAttribute('aria-expanded', String(visible));
      by('setup').textContent = (by('correct').checked?'校正已启用':'参考校正') + (visible?' ▴':' ▾');
    };
    function enableReference(on) {
      by('correct').checked = on;
      by('ref-controls').disabled = by('ref-controls').hidden = !on;
      by('peak').disabled = on || !hasPeak;
      by('zero').disabled = by('origin').readOnly = on;
      by('setup').textContent = on ? '校正已启用 ▴' : '参考校正 ▴';
      if (on) {
        savedOrigin = {value:by('origin').value, aligned:peakAligned};
        by('origin').value = 0; peakAligned=false;
      } else {
        by('origin').value = savedOrigin.value; peakAligned=savedOrigin.aligned;
      }
      dirty();
    }
    by('correct').onchange = () => enableReference(by('correct').checked);
    by('hold').onclick = () => {
      const c = data.config;
      const {g,s} = c.pooled_uncorrected_t0_zero;
      if (Math.hypot(g,s)<.001 || Math.hypot(g,s)>1+1e-9) {
        alert('实测参考调制度超出有效范围，请核查净光子和背景。'); return;
      }
      heldReference = {key:referenceKey(c,channel),g,s};
      syncReference();
      by('cal-note').textContent = '已暂存标准的未校正坐标（t₀=0）。打开待测 TDFlim 后，选择相同通道和时窗，点击「填入暂存标准」。';
    };
    by('discard').onclick = () => { heldReference = null; syncReference(); };
    const currentKey = () => referenceKey({period_ns:enteredPeriod(),harmonic:value('h'),dt_ns:workspace.dt,
      start:value('start'),stop:value('stop')},channel);
    for (const key of ['ref-g','ref-s']) by(key).oninput = () => { boundKey = null; };
    by('recall').onclick = () => {
      if (!heldReference || heldReference.key!==currentKey() || periodMode==='record') {
        alert('周期、通道、谐波、道宽或积分窗与暂存标准不一致，未填入。'); return;
      }
      if (!by('correct').checked) enableReference(true);
      boundKey = heldReference.key;
      by('ref-g').value = heldReference.g;
      by('ref-s').value = heldReference.s;
      by('ref-tau').value = '';
      by('ref-tau').focus();
      dirty();
    };
  }

  function redrawPlot() {
    view = viewport(data, zoom, focus);
    grid = density(data, view, Number(by('res').value));
    by('plot').innerHTML = plotBase(view, grid, zoom || focus, data);
    by('zoom').textContent = zoom ? '还原全景' : '放大点云';
    by('zoom').setAttribute('aria-pressed', String(zoom));
    by('focus').textContent = focus ? '还原全景' : '聚焦主体';
    by('focus').setAttribute('aria-pressed', String(focus));
    by('focus').disabled = data.valid < 100;
    by('zoom').disabled = !data.valid;
  }
  function markPixel(i) {
    marker = i;
    if (i < 0) { by('marker').replaceChildren(); return; }
    const x = (i % data.width + 0.5) / data.width, y = (Math.floor(i / data.width)+0.5) / data.height;
    const ring = (cx,cy) => `<circle cx="${cx}" cy="${cy}" r="5" stroke="#142249" fill="none" stroke-width="3"/><circle cx="${cx}" cy="${cy}" r="5" stroke="white" fill="none" stroke-width="1.4"/>`;
    let body = '';
    const p = {x:view.x(data.g[i]),y:view.y(data.s[i])};
    if (inside(p,P)) body += ring(p.x,p.y);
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
    zoom = !zoom; focus = false;
    redrawPlot(); syncGateInputs(); markPixel(marker);
  };
  by('focus').onclick = () => {
    focus = !focus; zoom = false;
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
        if (format==='csv') saveCsv(data,mask,gates,channel,series,frame);
        else await saveImage(svg,data,channel,series,format==='png',by('scope').value,gates,view,grid,focus,zoom,frame);
      } catch (ex) { alert(ex.message); }
    };
  }

  function phaseStatus(c) {
    by('count').textContent = (equivalent?'寿命等效':`Ch ${channel}`+(frame?' · 帧 '+frame.number:''))+`　${countFmt(data.valid)} / ${countFmt(data.n)} px`;
    if (equivalent) {
      by('info').textContent = `T ${num(c.period_ns)} ns · f ${num(c.repetition_mhz)} MHz · h × f = ${num(c.frequency_mhz)} MHz · 非实测相量`;
    } else {
      const origin = c.origin_source==='peak_center' ? `峰道 ${c.peak_bin} 中心` : (c.origin_ns===0 ? '记录起点' : '手动');
      by('info').textContent = `${c.irf_corrected?'已做单频参考校正':'未校正'} · ${num(c.frequency_mhz)} MHz · ${origin} t₀=${num(c.origin_ns)} ns`;
      const hints = [`记录 ${num(record)} ns`,
        `积分窗 ${num(c.window_ns)} ns = ${num(c.coverage_cycles)} T（${coverageLabel(c)}）`];
      if (c.active_bins) hints.push(`SET 接收区 [${c.active_bins.join(', ')})`);
      else if (c.occupied_span) {
        const [a,b] = c.occupied_span;
        hints.push(`有计数范围 [${a}, ${b}) 跨 ${num((b-a)*c.dt_ns)} ns，零边未证实为填充，未自动裁剪`);
      }
      if (c.calibration_block) hints.push('仅作投影');
      if (c.background_warning) hints.unshift('存在疑似填充，建议核对采集窗：背景也会从全零道扣除。');
      const area = by('coverage');
      area.textContent = hints.join(' · ');
      area.classList.toggle('ph-warn',Boolean(c.calibration_block));
      area.classList.toggle('ph-background-warning',c.background_warning);
      area.hidden = false;
    }
    by('stat').textContent = !data.valid ? '' : `像素均值 (${num(data.meanG)}, ${num(data.meanS)})` +
      (equivalent ? '' : ` · 理想半圆外 ${countFmt(data.outside)} px`);
  }
  async function project() {
    if (pending || saving) return;
    const correcting = !equivalent && by('correct').checked;
    if (!validPeriod()) {
      alert('请先填写激发周期或重复频率，任选一项，另一项会联动换算。');
      by('period').focus(); return;
    }
    if (correcting && by('reference').hidden && !by('settings').checkValidity()) by('setup').click();
    if (!by('settings').reportValidity()) return;
    const params = {harmonic:value('h')};
    const request = {epoch:sourceEpoch,params};
    if (periodMode==='preset') request.period_slot = device();
    if (periodMode==='frequency') params.repetition_mhz=value('frequency');
    else if (periodMode!=='record') params.period_ns=value('period');
    if (!equivalent) {
      request.align_peak = peakAligned;
      Object.assign(params, {origin_ns:value('origin'), min_counts:value('min'),
        background:value('bg'), start:value('start'), stop:value('stop')});
      if (correcting) {
        if (boundKey && boundKey!==referenceKey({...params,period_ns:enteredPeriod(),dt_ns:workspace.dt},channel)) {
          alert('当前采样设置与暂存标准不一致，请重新核对。'); return;
        }
        params.reference = {g:value('ref-g'),s:value('ref-s'),tau_ns:value('ref-tau'),confirmed:by('confirm').checked};
      }
    }
    modified=false; pending=true; synced(); alert();
    by('info').textContent = equivalent?'正在计算单指数等效坐标…':'正在投影原始衰减曲线…';
    try {
      const packet = await post('phasor', request);
      if (!root.isConnected || modified) return;
      data = decode(packet);
      phaseStatus(data.config);
      if (settings.warning) alert(settings.warning);
      if (!data.valid) alert(equivalent?'没有正的有限寿命值，请核对源图及单位。':'没有达到要求的像素。请核对积分范围、背景与净光子下限。');
      by('suggest').disabled = !data.valid;
      by('stage').hidden = false;
      selected = 0; marker = -1; drag = null; zoom = focus = false;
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
  project();
}
