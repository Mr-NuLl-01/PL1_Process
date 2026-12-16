// Data stay quantitative until the final color lookup. All charts use native
// sample bins; only the bitmap is magnified, always nearest-neighbour.
export const clamp = (x, low, high) => Math.max(low, Math.min(high, x));
export const num = (x, digits = 4) => {
  if (!Number.isFinite(x)) return '—';
  if (x === 0) return '0';
  return Math.abs(x) >= 1e6 || Math.abs(x) < .001
    ? x.toExponential(Math.max(digits - 2, 1))
    : String(+x.toPrecision(digits));
};
export const int = value => Number.isFinite(value) ? value.toLocaleString('en-US') : '—';
const categories = new Map([['status',11],['requested_status',11],['status_1',11],['status_2',11],['valid',1],['used_components',3]]);
categories.set('converged',1);
categories.set('evaluation_only',1);
categories.set('candidate_mask',1);
categories.set('candidate_included',1);
categories.set('last_iteration_mask',1);
categories.set('reliability',2);
export const isCategory = key => categories.has(key);
const fonts = '"Cascadia Mono",Consolas,"Noto Sans Mono",monospace';
const muted = '#63728b', grid = '#e9eef5', axis = '#c7d0de', ink = '#304059';
const measurement = '#4365db', model = '#e46730', residual = '#697dbf';

function canvas2d(canvas) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const scale = Math.min(3, Math.max(1, devicePixelRatio || 1));
  const bw = Math.round(w * scale), bh = Math.round(h * scale);
  if (canvas.width !== bw || canvas.height !== bh) {canvas.width = bw; canvas.height = bh;}
  const c = canvas.getContext('2d');
  c.setTransform(scale, 0, 0, scale, 0, 0);
  c.clearRect(0, 0, w, h);
  c.font = (w > 480 ? '11px ' : '10.5px ') + fonts;
  c.textBaseline = 'middle'; c.textAlign = 'left';
  c.lineJoin = 'round'; c.lineCap = 'round'; c.lineWidth = 1;
  return {c, w, h};
}

function line(c, x1, y1, x2, y2, color, width = 1) {
  c.beginPath(); c.strokeStyle=color; c.lineWidth=width;
  c.moveTo(x1, y1); c.lineTo(x2, y2); c.stroke();
}
function txt(c, value, x, y, align='left', color=muted) {
  c.textAlign=align; c.fillStyle=color; c.fillText(value, x, y);
}
function circle(c,x,y,r,color) {
  c.beginPath(); c.arc(x,y,r,0,2*Math.PI); c.fillStyle=color; c.fill();
}

export function decodeMap(payload) {
  const str = atob(payload.data);
  const bytes = new Uint8Array(str.length);
  for (let i=0;i<str.length;i++) bytes[i] = str.charCodeAt(i);
  payload.data = new Float64Array(bytes.buffer);
  for(const key of ['order_bits','candidate_mask','last_iteration_mask'])if(payload[key]){
    const bits=atob(payload[key]);
    payload[key]=new Uint8Array(bits.length);
    for(let i=0;i<bits.length;i++)payload[key][i]=bits.charCodeAt(i);
  }
  return payload;
}

export function autoRange(m, mode = 'auto') {
  const h = m.histogram;
  if (m.normalized) return [0,1];
  if (isCategory(m.key)) return [0,categories.get(m.key)];
  if (!h.n) return [0,1];
  if (mode==='auto' && (m.key==='phasor_g'||m.key==='phasor_s')) return [-1,1];
  let lo=h.p01, hi=h.p99;
  if (mode==='full' || lo===hi) {lo=h.min; hi=h.max;}
  if (m.key.startsWith('delta__') && mode==='auto') {
    const mag=Math.max(Math.abs(lo),Math.abs(hi))||.5;
    return [-mag,mag];
  }
  if (lo === hi) {
    const pad=Math.max(.5,Math.abs(lo)*.01); lo-=pad; hi+=pad;
  }
  return [lo,hi];
}
function colorIndex(v, lo, hi) {return Math.round(clamp((v-lo)/(hi-lo),0,1)*255);}
function rgb(color) {return 'rgb('+color.join(',')+')';}
export function gradient(colors) {
  return 'linear-gradient(to right,'+colors.filter((_,i)=>i%15===0).map(rgb).join(',')+')';
}
export function paletteLut(cmap,palettes){
  const reverse=cmap.startsWith('reverse:'), key=reverse?cmap.slice(8):cmap;
  let lut=Object.hasOwn(palettes,key)?palettes[key].rgb:null;
  if(/^custom:[a-f\d]{6}(?:,[a-f\d]{6}){1,11}$/i.test(key)){
    const stops=key.slice(7).split(',').map(hex=>[0,2,4].map(i=>parseInt(hex.slice(i,i+2),16)));
    lut=Array.from({length:256},(_,i)=>{
      const pos=i*(stops.length-1)/255,j=Math.min(Math.floor(pos),stops.length-2);
      return stops[j].map((v,k)=>Math.round(v+(stops[j+1][k]-v)*(pos-j)));
    });
  }
  if(!lut)throw new Error('色板无效，请选择已有色板或 2–12 个十六进制颜色。');
  return reverse?[...lut].reverse():lut;
}
export function applyStyle(m, style, palettes) {
  const [h,w]=m.shape, cmap=style?.cmap || m.palette, mode=style?.mode || 'auto';
  const [lo,hi]=mode==='manual' ? [style.vmin,style.vmax] : autoRange(m,mode);
  m.view={cmap,mode,vmin:lo,vmax:hi,normalized:m.normalized};
  m.lut=paletteLut(cmap,palettes);
  const bitmap=document.createElement('canvas');
  bitmap.width=w; bitmap.height=h;
  const c=bitmap.getContext('2d'), pixels=c.createImageData(w,h);
  let below=0, above=0, omitted=0;
  for(let i=0;i<m.data.length;i++) {
    const v=m.data[i], k=i*4;
    if(!Number.isFinite(v)) {
      // A valid lower-order fit has no term here. Cream denotes absence
      // in this view only; failed fits retain the checkerboard underneath.
      if(!m.candidate_mask?.[i]&&m.order_bits&&(m.order_bits[i]&3)){
        pixels.data.set([255,242,212,255],k);omitted++;
      }
      continue;
    }
    if(v<lo) below++; if(v>hi) above++;
    const color=m.lut[colorIndex(v,lo,hi)];
    pixels.data[k]=color[0]; pixels.data[k+1]=color[1];
    pixels.data[k+2]=color[2]; pixels.data[k+3]=255;
  }
  c.putImageData(pixels,0,0); m.bitmap=bitmap; m.clipped=below+above; m.omitted=omitted;
}

function tickIndices(start, n, plotPixels, target) {
  const count=Math.max(1,Math.min(n,6,Math.floor(plotPixels/target)+1));
  const values=[];
  for(let i=0;i<count;i++) values.push(start+Math.round(i*(n-1)/Math.max(1,count-1)));
  return values;
}

export function markableMap(m,ws) {
  const key=m.key.replace(/^delta__/,'');
  return !!ws.fit?.metrics?.includes(key) && !isCategory(key) && key!=='warning_flags';
}

// Paint a separate, pixel-aligned overlay. Its mask can include rejected
// candidates omitted from the numerical map and is independent of the LUT.
function candidateOverlay(m, state) {
  if (!state.markPoor || !m.candidate_mask || !markableMap(m,state.ws)) return null;
  const color=/^#[0-9a-f]{6}$/i.test(state.badColor) ? state.badColor : '#ff2d87';
  if (m.overlay?.color===color && m.overlay.mask===m.candidate_mask) return m.overlay.canvas;
  const [h,w]=m.shape;
  const canvas=document.createElement('canvas');
  canvas.width=w; canvas.height=h;
  const ctx=canvas.getContext('2d'), image=ctx.createImageData(w,h);
  const rgba=[1,3,5].map(i=>parseInt(color.slice(i,i+2),16));
  rgba.push(255);
  for(let i=0;i<m.candidate_mask.length;i++){
    if(m.candidate_mask[i]) image.data.set(rgba,4*i);
  }
  ctx.putImageData(image,0,0);
  m.overlay={canvas,mask:m.candidate_mask,color};
  return canvas;
}

export function drawMap(canvas, m, state, clipROI=null) {
  const {c,w,h}=canvas2d(canvas);
  if(!m||!w||!h)return null;
  const {width:nx,height:ny,meta}=state.ws, {x,y,roi}=state.point;
  const [dx,dy]=meta.pixel_size_um||[1,1];
  const {vmin:lo,vmax:hi}=m.view;
  const zoom=state.zoom;
  const [vx,vy,vx1,vy1]=state.viewport||[0,0,nx-1,ny-1];
  const countX=Math.max(1,Math.ceil((vx1-vx+1)/zoom)), countY=Math.max(1,Math.ceil((vy1-vy+1)/zoom));
  const cx=state.focus?.x??x, cy=state.focus?.y??y;
  const sx=clamp(Math.round(cx-(countX-1)/2),vx,vx1-countX+1);
  const sy=clamp(Math.round(cy-(countY-1)/2),vy,vy1-countY+1);
  const scale=Math.max(.01,Math.min((w-119)/(countX*dx),(h-36)/(countY*dy)));
  const pw=Math.max(1,Math.floor(countX*dx*scale));
  const ph=Math.max(1,Math.floor(countY*dy*scale));
  const left=Math.floor(40+(w-119-pw)/2), top=Math.floor(9+(h-36-ph)/2);
  const right=left+pw, bottom=top+ph, xp=pw/countX, yp=ph/countY;
  const mx=k=>left+(k-sx+.5)*xp, my=k=>top+(k-sy+.5)*yp;
  c.save(); c.beginPath(); c.rect(left,top,pw,ph); c.clip();
  if(m.histogram.n_invalid) {
    for(let i=0;i<ph;i+=6)for(let j=0;j<pw;j+=6) {
      c.fillStyle=((i/6+j/6)%2===0)?'#eff3f8':'#d5dce7';
      c.fillRect(left+j,top+i,6,6);
    }
  }
  c.imageSmoothingEnabled=false;
  c.drawImage(m.bitmap,sx,sy,countX,countY,left,top,pw,ph);
  const overlay=candidateOverlay(m,state);
  if (overlay) c.drawImage(overlay,sx,sy,countX,countY,left,top,pw,ph);
  const box=clipROI||roi;
  const r=state.radius||0;
  if(box || r) {
    const [x0,y0,x1,y1]=box||[Math.max(0,x-r),Math.max(0,y-r),Math.min(nx-1,x+r),Math.min(ny-1,y+r)];
    const xL=mx(x0)-xp/2, yT=my(y0)-yp/2;
    const rw=(x1-x0+1)*xp, rh=(y1-y0+1)*yp;
    if(box){
      c.save();
      c.beginPath();c.rect(left,top,pw,ph);c.rect(xL,yT,rw,rh);
      c.fillStyle=clipROI?'#09163275':'#09163256';c.fill('evenodd');
      c.fillStyle=clipROI?'#43dede29':'#47e1e11a';c.fillRect(xL,yT,rw,rh);
      for(const [color,stroke] of [['#101b3a',5],['#fff',3.25],['#008c90',1.4]]){
        c.strokeStyle=color;c.lineWidth=stroke;c.strokeRect(xL,yT,rw,rh);
      }
      if(Math.min(rw,rh)>12){
        for(const px of [xL,xL+rw])for(const py of [yT,yT+rh]){
          c.fillStyle='#fff';c.fillRect(px-3.5,py-3.5,7,7);
          c.strokeStyle='#14384e';c.lineWidth=1.4;c.strokeRect(px-3.5,py-3.5,7,7);
        }
      }
      c.restore();
    }else{
      c.strokeStyle='#112242d9';c.lineWidth=3.5;c.strokeRect(xL,yT,rw,rh);
      c.strokeStyle='#fff';c.lineWidth=1.5;c.strokeRect(xL,yT,rw,rh);
    }
  }
  if(!box) {
    const a=mx(x), b=my(y);
    for (const [color,size] of [['#0d1c3bb5',3.8],['white',1.5]]) {
      c.beginPath(); c.strokeStyle=color; c.lineWidth=size; c.arc(a,b,5.5,0,Math.PI*2); c.stroke();
      for(const sign of [-1,1]) {
        line(c,a+sign*5.5,b,a+sign*12,b,color,size);
        line(c,a,b+sign*5.5,a,b+sign*12,color,size);
      }
    }
  }
  c.restore();
  for(const k of tickIndices(sx,countX,pw,61)) {
    const px=mx(k);line(c,px,bottom+1,px,bottom+5,axis);
    txt(c,num(k*dx,4),px,bottom+15,'center');
  }
  for(const k of tickIndices(sy,countY,ph,47)) {
    const py=my(k);line(c,left-5,py,left-1,py,axis);
    txt(c,num(k*dy,4),left-9,py,'right');
  }
  const cbX=right+17, cbW=11;
  if(isCategory(m.key)) {
    const split=hi+1, step=ph/split;
    for(let i=0;i<split;i++) {
      const y0=top+(hi-i)*step;
      c.fillStyle=rgb(m.lut[colorIndex(i,lo,hi)]);
      c.fillRect(cbX,y0,cbW,Math.max(1,step-1));
      const label=m.key==='reliability'?['无效','复核','未警示'][i]:
        m.key==='converged'?['未收敛','已收敛'][i]:null;
      txt(c,label==null?i:`${i} ${label}`,cbX+cbW+6,y0+step/2);
    }
  } else {
    for(let i=0;i<256;i++) {
      c.fillStyle=rgb(m.lut[255-i]);c.fillRect(cbX,top+i*ph/256,cbW,ph/256+.6);
    }
    const maxTick=ph>=245?5:ph>=138?4:2;
    let digits=4, values=Array.from({length:maxTick+1},(_,i)=>hi-i*(hi-lo)/maxTick);
    while(digits<8 && new Set(values.map(v=>num(v,digits))).size<values.length) digits++;
    values.forEach((v,i)=>{
      const t=top+i*ph/maxTick;
      line(c,cbX+cbW+1,t,cbX+cbW+4,t,axis);
      txt(c,num(v,digits),cbX+cbW+8,t);
    });
    const current=m.data[y*nx+x];
    if(Number.isFinite(current)&&!roi) {
      const pos=top+ph*clamp((hi-current)/(hi-lo),0,1);
      c.beginPath();c.moveTo(cbX-1,pos);c.lineTo(cbX-7,pos-4);c.lineTo(cbX-7,pos+4);c.closePath();
      c.fillStyle=ink;c.fill();
    }
  }
  return {left,top,right,bottom,sx,sy,countX,countY,xp,yp};
}

export function mapPoint(geo,x,y,slip=false) {
  if(!geo)return null;
  const {left,top,right,bottom,sx,sy,countX,countY,xp,yp}=geo;
  if(!slip && (x<left||y<top||x>=right||y>=bottom)) return null;
  return {x:sx+clamp(Math.floor((x-left)/xp),0,countX-1),
          y:sy+clamp(Math.floor((y-top)/yp),0,countY-1)};
}
function maxFinite(a) {
  let max=0; for(const v of a) if(Number.isFinite(v)) max=Math.max(max,v); return max;
}
function niceTop(v) {
  if(!v || v<0) return 1;
  const base=10**Math.floor(Math.log10(v));
  return Math.ceil(v*2/base)*base/2;
}
// A rejected, finite solution is displayed only on explicit authorization
// by the solver. A boundary/degeneracy code alone is never a reconstruction.
export function candidateOf(trace){
  const v=trace?.values,c=trace?.candidate;
  return v&&!v.valid&&c?.available&&[4,5].includes(v.status)?c:null;
}
// Same return semantics as results.trace_state; a native final iterate
// can have status 4, 5 or 6 without a separate candidate record.
export function lastIterationOf(trace){
  const v=trace?.values;
  if(!v?.valid)return !!candidateOf(trace)?.last_iteration;
  return trace.settings?.engine!=='iss' && v.converged===false && !v.evaluation_only;
}
export const hasModel=trace=>!!(trace?.model?.some(v=>v!==null&&Number.isFinite(v)) || candidateOf(trace));

// Anchor observations at ADC zero, independent of gate, dark interval and
// viewport. Only the explicit fit-audit view follows the solver's groups.
// Integrate predictions over precisely the measured support or omit them.
export function traceDisplay(trace, active, width, view={}) {
  const cfg=trace.settings, n=trace.raw.length;
  const from=view.from??0, to=view.to??n;
  const mode=trace.iss?.curve_available?'fit':view.mode||'auto', audit=mode==='fit';
  const unit=mode==='native'?1:audit?cfg.rebin:view.grid??cfg.rebin;
  const native=unit===1, rate=view.rate===true, density=(to-from)/unit;
  const dense=density>Math.min(220,Math.max(96,width/2));
  const target=clamp(Math.floor(width/7),36,100);
  const block=mode==='auto'&&dense ? 2**Math.ceil(Math.log2(density/target)) :
    mode==='mean4'?4:mode==='mean16'?16:1;
  const [lo,hi]=active||[0,n];
  const regions=audit?[lo,cfg.start,cfg.stop,hi]:[lo,hi];
  const groups=[], bins=[], stems=[];
  const modelAvailable=hasModel(trace);
  const sum=(a,i,stop)=>{
    let total=0;
    for(let k=i;k<stop;k++){
      if(!Number.isFinite(a[k]))return null;
      total+=a[k];
    }
    return total;
  };
  const convert=(v,u)=>!Number.isFinite(v)?null:rate?v/u:v;
  const kind=view.residual||'raw';
  const residuals=modelAvailable?(trace.residuals?.[kind]??(kind==='raw'?trace.residual:[])):[];
  for(let j=0;j<residuals.length;j++){
    const i=cfg.start+j*cfg.rebin, stop=Math.min(i+cfg.rebin,cfg.stop), x=(i+stop-1)/2;
    if(x<from||x>=to||!Number.isFinite(residuals[j]))continue;
    stems.push({i,stop,x,residual:kind==='raw'?convert(residuals[j],stop-i):residuals[j]});
  }
  for(let j=1;j<regions.length;j++){
    const a=regions[j-1],b=regions[j];
    if(b<=a||b<=from||a>=to)continue;
    let group=null;
    const anchor=audit?cfg.start:0;
    for(let left=anchor+Math.floor((a-anchor)/unit)*unit;left<b;left+=unit){
      const i=Math.max(a,left), stop=Math.min(b,left+unit), u=stop-i, x=(i+stop-1)/2;
      if(stop<=from||i>=to)continue;
      const fit=i>=cfg.start&&stop<=cfg.stop;
      const dark=cfg.background_start!=null&&i>=cfg.background_start&&stop<=cfg.background_stop;
      const role=fit?'fit':dark?'dark':'outside';
      let y=sum(trace.raw,i,stop),mu=null,parts=[];
      if(fit&&audit&&modelAvailable){
        const id=(i-cfg.start)/unit;
        mu=trace.model[id];parts=trace.components.map(v=>v[id]);
      }else if(fit&&modelAvailable){
        mu=sum(trace.native_model,i,stop);
        parts=trace.native_components.map(v=>sum(v,i,stop));
      }
      y=convert(y,u);mu=convert(mu,u);parts=parts.map(v=>convert(v,u));
      const bg=(fit||dark)&&modelAvailable?convert(trace.values.background*u,u):null;
      const bin={i,stop,x,y,u,role,mu,bg,parts};
      bins.push(bin);
      const bucket=Math.floor((left-anchor)/(unit*block));
      if(!group||group.bucket!==bucket||group.u!==u){
        group={i,stop,u,role,size:0,y:0,mu,bg,parts:[...parts],zeros:0,bucket};
        groups.push(group);
      }else if(group.role!==role){
        // A display mean spanning a gate remains fixed. It has no model
        // comparison since some observations lie outside the fitted span.
        group.role='mixed';group.mu=group.bg=null;group.parts=[];
      }else if(mu!==null&&group.mu!==null){
        group.mu+=mu;
        parts.forEach((part,p)=>{if(part!=null)group.parts[p]+=part;});
      }
      group.stop=stop;group.y+=y;group.zeros+=Number(y===0);group.size++;
    }
  }
  for(const g of groups){
    g.x=(g.i+g.stop-1)/2;g.y/=g.size;
    if(g.mu!==null){
      g.mu/=g.size;
      g.parts=g.parts.map(v=>v==null?null:v/g.size);
      g.residual=g.y-g.mu;
    }
  }
  return {groups,bins,stems,from,to,block,unit,native,rate,kind,audit};
}

// B is per native time channel over the selected spatial support, whereas
// the editor always stores the rate per native channel PER PIXEL. Never
// multiply by the display-averaging block, or by a nominal ROI diameter.
const baseColor='#008477';
function backgroundRate(trace,pixels) {
  if(trace.total===0||!(pixels>0))return null;
  if(hasModel(trace))return trace.values.background;
  // A bad fit has no estimated rate. An explicit constraint remains editable.
  return trace.settings.background==null?null:trace.settings.background*pixels;
}

// Draw the two small vertical drag targets outside the data rectangle.
function traceHandle(c,x,y,text,color,enabled,active) {
  c.save();
  c.beginPath();c.roundRect(x,y-8,36,16,5);
  c.fillStyle=active?color:'#fff';c.fill();
  c.lineWidth=1;c.strokeStyle=active?color:color+'7f';c.stroke();
  c.font='bold 11px '+fonts;
  const fg=active?'#fff':color;
  txt(c,text,x+(enabled?11:18),y+.3,'center',fg);
  if(enabled){
    for(const s of [-1,1]){
      line(c,x+24,y+2*s,x+27.5,y+5*s,fg,1.4);
      line(c,x+27.5,y+5*s,x+31,y+2*s,fg,1.4);
    }
  }
  c.restore();
}

export function drawTrace(canvas,state,dragWindow=null,view={}) {
  const {c,w,h}=canvas2d(canvas);
  const trace=state.trace;
  if(!trace||w<180||h<80)return null;
  const {dt,n}=state.ws,logarithmic=(view.scale||state.yscale)==='log';
  const cfg=trace.settings;
  const editable=state.traceSource!=='map'&&trace.source!=='map'&&!state.job;
  const l=w>800?61:54,r=w-45,top=17,bottom=h-21;
  const series=traceDisplay(trace,state.ws.meta?.active_bins,r-l,{...state.traceView,...view});
  const {groups,bins,stems,from,to,block,unit,rate}=series;
  const domain=to-from,duration=domain*dt,scale=(r-l)/domain;
  const xf=i=>l+(i-from)*scale;
  const dense=block>1,band=logarithmic||dense;
  // A separate strip for exact zero observations keeps log(0) off the
  // continuous axis. The residual zero line resizes the two plots only.
  const gap=band?(h<130?19:26):9,room=bottom-top-gap;
  const minSplit=top+Math.min(42,room*.48);
  const maxSplit=bottom-gap-Math.min(28,room*.30);
  const split=clamp(Math.round(top+room*(view.splitRatio??state.traceSplit??.69)),minSplit,maxSplit);
  const rt=split+gap,residualY=(bottom+rt)/2,zeroY=logarithmic?split+gap/2:split;
  const pixels=trace.background_check.pixels;
  const exposure=rate?1:unit;
  const b=backgroundRate(trace,pixels),full=b==null?null:b*exposure;
  const measuredPeak=maxFinite(bins.map(g=>g.y));
  const peak=Math.max(measuredPeak,maxFinite(bins.map(g=>g.mu)),full||0,1.e-9);
  const maximum=logarithmic?Math.ceil(Math.log10(Math.max(1,peak))*2)/2+.15:niceTop((peak<1.e-8?1:peak)*1.06);
  // Include every positive model prediction and all short-group points.
  // Do not extend, clamp, floor or flatten an exponential on the log axis.
  let least=full>0?Math.max(.02,full*.2):.02;
  if(logarithmic){
    if(full>0)least=Math.min(least,full);
    for(const g of bins){
      for(const v of [g.y,g.mu,g.bg])if(v>0&&v<least)least=v;
    }
    if(dense)for(const g of groups)if(g.y>0&&g.y<least)least=g.y;
  }
  const minimum=logarithmic?Math.floor(Math.log10(least)-.1):0;
  const yf=v=>split-((logarithmic?Math.log10(v):v)-minimum)/(maximum-minimum)*(split-top);
  const [t1,t2]=dragWindow||[cfg.start,cfg.stop];
  const left=xf(t1),right=xf(t2);
  const shade=(a,z,color)=>{
    const x=clamp(xf(a),l,r),x2=clamp(xf(z),l,r);
    c.fillStyle=color;c.fillRect(x,top,x2-x,bottom-top);
  };
  shade(0,t1,'#e7ebf4');shade(t2,n,'#e7ebf4');
  if(dragWindow)shade(t1,t2,'#e7f4ff');
  if(cfg.background_start!=null)shade(cfg.background_start,cfg.background_stop,'#dcf5ef');
  const [a,z]=state.ws.meta?.active_bins||[0,n];
  shade(0,a,'#e8ecf4');shade(z,n,'#e8ecf4');
  yLabel(rate||unit===1?'计数/道':'计数/组',6);
  const tickSpace=Math.max(1,Math.floor((split-top)/18));
  const yticks=[];
  if(logarithmic){
    const step=Math.max(1,Math.ceil((maximum-minimum)/tickSpace));
    for(let k=Math.floor(maximum);k>=minimum;k-=step)if(10**k>0)yticks.push(10**k);
  }else{
    const ticks=clamp(tickSpace,1,4);
    for(let k=0;k<=ticks;k++)yticks.push(maximum*k/ticks);
  }
  function yLabel(text,y){
    c.textAlign='right';c.fillStyle=muted;c.fillText(text,l-7,y,l-8);
  }
  for(const v of yticks){
    const y=yf(v);line(c,l,y,r,y,grid);
    yLabel(v&&v<.001?v.toExponential(0):num(v,3),y);
  }
  const nticks=clamp(Math.floor((r-l)/80),2,16);
  const rawStep=duration/nticks,order=10**Math.floor(Math.log10(rawStep));
  const stride=[1,2,2.5,4,5,8,10].find(v=>v>=rawStep/order)*order;
  const tickStart=Math.ceil(from*dt/stride-1e-9);
  let lastLabel=-Infinity;
  for(let j=tickStart;j<=tickStart+nticks+1;j++){
    const x=xf(j*stride/dt);if(x>r+.01)break;
    line(c,x,top,x,bottom,grid);
    const label=num(j*stride,7),half=c.measureText(label).width/2;
    const cx=Math.min(x,w-23-half);
    if(cx-half>lastLabel+5){
      txt(c,label,cx,bottom+13,'center');
      lastLabel=cx+half;
    }
  }
  txt(c,'ns',w-5,bottom+13,'right');
  line(c,l,split,r,split,axis);line(c,l,top,l,split,axis);
  const delta={raw:rate?'Δ/bin':'Δ',pearson:'Pear.',deviance:'Dev.',device:'WLS'};
  line(c,l,residualY,r,residualY,axis);txt(c,delta[series.kind],l-9,residualY,'right');
  const tone=role=>role==='fit'?measurement:role==='dark'?'#078777':'#99a8c0';
  if(band){
    // These marks come from the unaveraged groups, even for a block view.
    const zy=split+gap/2;
    txt(c,'0 行',l-7,zy,'right','#66788e');
    c.fillStyle='#f0f3f8';c.fillRect(l,zy-3,r-l,6);
    c.save();c.globalAlpha=.79;
    for(const v of bins)if(v.y===0){
      const x=xf(v.x);
      line(c,x,zy-2.4,x,zy+2.4,tone(v.role),clamp(scale*(v.stop-v.i)*.46,.55,2.5));
    }
    c.restore();
  }
  c.save();c.beginPath();c.rect(l-1,top-2,r-l+2,split-top+4);c.clip();
  // Always draw *all* unsmoothed observations, including isolated maxima.
  // A short stroke marks the mean only as an additional density cue.
  for(const g of bins){
    if(logarithmic&&g.y===0)continue;
    circle(c,xf(g.x),yf(g.y),clamp(scale*g.u*.44,1.05,dense?1.55:2.5),tone(g.role));
  }
  if(dense)for(const g of groups){
    if(g.size<2||(logarithmic&&g.y===0))continue;
    const x=xf(g.x),y=yf(g.y),hw=clamp((g.stop-g.i)*scale*.39,1.2,22);
    line(c,x-hw,y,x+hw,y,'#183575',1.4);
  }
  function seriesLine(color,stroke,component=-1,dash=[]){
    // Never connect a short terminal group to a full one: those two
    // expectations are integrated over different exposure times.
    c.save();c.lineWidth=stroke;c.strokeStyle=color;c.setLineDash(dash);
    let last=null,length=0;
    function flush(){
      if(length>1)c.stroke();
      else if(last)circle(c,last.x,last.y,stroke+.3,color);
      last=null;length=0;
    }
    for(const g of bins){
      const v=component>=0?g.parts[component]:g.mu;
      if(!Number.isFinite(v)||(logarithmic&&v<=0)){flush();continue;}
      const x=xf(g.x),y=yf(v);
      if(last&&last.stop===g.i&&last.u===g.u&&last.role===g.role){
        c.lineTo(x,y);
      }else{
        flush();c.beginPath();c.moveTo(x,y);
      }
      length++;last={x,y,stop:g.stop,u:g.u,role:g.role};
    }
    flush();c.restore();
  }
  // A drag preview is a constraint, not a new solution. Fade the previous
  // fit until the point has actually been refitted.
  const changing=view.previewB!=null||dragWindow;
  if(changing)c.globalAlpha=.35;
  const used=candidateOf(trace)?.components??trace.values.used_components??trace.components.length;
  if(used>1)
    ['#397a91','#8458ba','#ae7285'].slice(0,used)
      .forEach((color,i)=>seriesLine(color,1.15,i,[3,3]));
  seriesLine(model,2);
  c.restore();

  // B is a rate. The movable horizontal guide is always for one complete
  // displayed unit; isolated circles show any shorter actual exposures.
  const startX=clamp(xf(a),l,r),endX=clamp(xf(z),l,r);
  // Keep the background in the model, coordinate limits and readout even
  // when its guide is hidden. A hidden guide has no hit-test geometry.
  const showBackground=(view.showBackground??state.traceView?.showBackground)!==false;
  let baseline=null,background=null;
  if(full!=null&&Number.isFinite(full)&&startX<endX){
    const value=view.previewB??full;
    const y=value===0?zeroY:yf(value);
    background={y,value,perPixel:value/exposure/pixels,pixels,startX,endX,exposure};
  }
  if(showBackground&&background){
    baseline=background;
    const {y,value}=background;
    const guide=(x,x2,alpha)=>{
      if(x2<=x)return;
      c.globalAlpha=alpha;
      line(c,x,y,x2,y,baseColor,view.previewB==null?1.5:2);
    };
    c.save();c.setLineDash([5,4]);
    guide(startX,endX,.44);
    guide(Math.max(left,l),Math.min(right,r),1);
    if(cfg.background_start!=null&&!changing)
      guide(Math.max(l,xf(cfg.background_start)),Math.min(r,xf(cfg.background_stop)),1);
    c.restore();
    traceHandle(c,r+5,y,value===0?'B=0':'B',baseColor,editable,view.previewB!=null);
  }
  let range=0;
  for(const g of stems)range=Math.max(range,Math.abs(g.residual));
  const rf=v=>residualY-v/(range||1)*(bottom-rt)*.44;
  // Stems encode measured residuals without implying between-bin data.
  c.save();c.globalAlpha=changing ? .28 : dense ? .94 : .72;
  for(const g of stems){
    const x=xf(g.x),y=rf(g.residual);
    const sw=clamp((g.stop-g.i)*scale*.53,.6,dense?4:2);
    line(c,x,residualY,x,y,g.residual<0?'#9873b8':residual,sw);
  }
  c.restore();
  if(bottom-rt>34&&range>0){
    yLabel(num(range,2),rt);yLabel('−'+num(range,2),bottom);
  }
  traceHandle(c,r+5,residualY,'Δ','#697d9d',true,view.splitRatio!=null);
  if(view.marker!=null&&view.marker>=from&&view.marker<to){
    const x=xf(view.marker);
    c.save();c.setLineDash([2,4]);line(c,x,top,x,split,'#923cb2',1.4);c.restore();
    c.beginPath();c.moveTo(x-4,top-6);c.lineTo(x+4,top-6);c.lineTo(x,top+1);
    c.fillStyle='#923cb2';c.fill();
  }
  for(const x of [left,right]) {
    if(x<l||x>r)continue;
    c.save();c.globalAlpha=dragWindow?1:.72;line(c,x,top,x,bottom,'#ffffff',3.5);
    line(c,x,top,x,bottom,'#5266c9',dragWindow?2.8:1.6);c.restore();
    if(!editable)continue;
    c.fillStyle='#5369db';
    for(const [y,d] of [[top,1],[bottom,-1]]){
      c.beginPath();c.moveTo(x-4.5,y-d*5);c.lineTo(x+4.5,y-d*5);
      c.lineTo(x+4.5,y);c.lineTo(x,y+4*d);c.lineTo(x-4.5,y);
      c.closePath();c.fill();
    }
  }
  // A gate stroke may be wider than several ADC samples. Make maxima
  // readable even when the selected gate passes directly through them.
  if(measuredPeak>0)for(const g of bins){
    if(g.y===measuredPeak&&g.x>=from&&g.x<to)circle(c,xf(g.x),yf(g.y),2.2,measurement);
  }
  if(!changing&&unit>1){
    for(const g of bins)if(g.u!==unit){
      if(g.mu>0)circle(c,xf(g.x),yf(g.mu),2.3,model);
      if(showBackground&&g.bg>0){
        c.beginPath();c.arc(xf(g.x),yf(g.bg),3.2,0,2*Math.PI);
        c.strokeStyle=baseColor;c.lineWidth=1.25;c.stroke();
      }
    }
  }
  return {l,r,top,bottom,left,right,minimum,maximum,split,room,minSplit,maxSplit,
    residualY,baseline,background,logarithmic,editable,...series};
}

export function drawHistogram(canvas,m,hist=null) {
  const {c,w,h}=canvas2d(canvas);
  if(!m||w<130||h<70)return null;
  hist=hist||m.histogram;
  if(!hist.n){
    txt(c,m.omitted&&!m.histogram.n?'此分量未被选中，见实际阶数图':'当前范围没有有效像素',w/2,h/2,'center');
    return null;
  }
  const {counts,edges}=hist, values=hist.values||counts;
  const peak=hist.ymax||niceTop(maxFinite(values));
  const l=45,r=w-23,top=14,bottom=h-24, unit=(r-l)/counts.length;
  const {vmin:lo,vmax:hi}=m.view;
  const min=edges[0],max=edges.at(-1);
  const xf=v=>l+(r-l)*(v-min)/(max-min);
  for(let i=0;i<=3;i++){
    const t=peak*i/3,y=bottom-(bottom-top)*i/3;
    txt(c,num(hist.ymode&&hist.ymode!=='count'?t:Math.round(t),4),l-8,y,'right');
    line(c,l,y,r,y,grid);
  }
  const convert=(v)=>{
    const a=hist.source_min,b=hist.source_max;
    if(hist.normalized==null||m.normalized===hist.normalized||!Number.isFinite(b-a))return v;
    if(hist.normalized)return a+(b-a)*v; // hist normalized -> map original
    return a===b?0:(v-a)/(b-a);
  };
  c.save();c.beginPath();c.rect(l,top,r-l,bottom-top);c.clip();
  for(let i=0;i<counts.length;i++) {
    const center=(edges[i]+edges[i+1])/2;
    const value=isCategory(m.key)?Math.round(center):convert(center);
    const height=(bottom-top)*values[i]/peak;
    if(!height)continue;
    c.fillStyle=rgb(m.lut[colorIndex(value,lo,hi)]);
    c.fillRect(l+i*unit,bottom-Math.max(.8,height),Math.max(.5,unit-(unit>=3?.75:.1)),Math.max(.8,height));
  }
  const median=xf(hist.median);
  c.setLineDash([3,3]); line(c,median,top,median,bottom,'#3e4b62',1.1);c.restore();
  line(c,l,bottom,r,bottom,axis);
  const ticks=w<330?3:4;
  for(let i=0;i<=ticks;i++){
    const v=min+(max-min)*i/ticks;
    txt(c,num(v,3),xf(v),bottom+14,'center');
  }
  return {l,r,top,bottom,unit};
}
