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
export const isCategory = key => key === 'status' || key === 'valid';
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
  return payload;
}

export function autoRange(m, mode = 'auto') {
  const h = m.histogram;
  if (m.normalized) return [0,1];
  if (isCategory(m.key)) return [0,m.key==='status'?7:1];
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
export function applyStyle(m, style, palettes) {
  const [h,w]=m.shape, cmap=style?.cmap || m.palette, mode=style?.mode || 'auto';
  const [lo,hi]=mode==='manual' ? [style.vmin,style.vmax] : autoRange(m,mode);
  m.view={cmap,mode,vmin:lo,vmax:hi,normalized:m.normalized};
  m.lut=palettes[cmap].rgb;
  const bitmap=document.createElement('canvas');
  bitmap.width=w; bitmap.height=h;
  const c=bitmap.getContext('2d'), pixels=c.createImageData(w,h);
  let below=0, above=0;
  for(let i=0;i<m.data.length;i++) {
    const v=m.data[i], k=i*4;
    if(!Number.isFinite(v)) continue;
    if(v<lo) below++; if(v>hi) above++;
    const color=m.lut[colorIndex(v,lo,hi)];
    pixels.data[k]=color[0]; pixels.data[k+1]=color[1];
    pixels.data[k+2]=color[2]; pixels.data[k+3]=255;
  }
  c.putImageData(pixels,0,0); m.bitmap=bitmap; m.clipped=below+above;
}

function tickIndices(start, n, plotPixels, target) {
  const count=Math.max(1,Math.min(n,6,Math.floor(plotPixels/target)+1));
  const values=[];
  for(let i=0;i<count;i++) values.push(start+Math.round(i*(n-1)/Math.max(1,count-1)));
  return values;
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
  const box=clipROI||roi;
  const r=state.radius||0;
  if(box || r) {
    const [x0,y0,x1,y1]=box||[x-r,y-r,x+r,y+r];
    const xL=mx(x0)-xp/2, yT=my(y0)-yp/2;
    const rw=(x1-x0+1)*xp, rh=(y1-y0+1)*yp;
    c.strokeStyle='#1b264caa';c.lineWidth=3;c.strokeRect(xL,yT,rw,rh);
    c.strokeStyle='#fff';c.lineWidth=1.4;c.strokeRect(xL,yT,rw,rh);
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
      txt(c,i,cbX+cbW+6,y0+step/2);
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
function curveLine(c, xs, ys, xf, yf, color, width) {
  c.beginPath();c.strokeStyle=color;c.lineWidth=width;
  let first=true;
  for(let j=0;j<xs.length;j++) {
    if(!Number.isFinite(ys[j])) {first=true;continue;}
    const x=xf(xs[j]),y=yf(ys[j]);
    if(first) {c.moveTo(x,y);first=false;} else c.lineTo(x,y);
  }
  c.stroke();
}

export function drawTrace(canvas,state,dragWindow=null) {
  const {c,w,h}=canvas2d(canvas);
  const trace=state.trace;
  if(!trace||w<180||h<80)return null;
  const {dt,n}=state.ws, duration=n*dt;
  const cfg=trace.settings, logarithmic=state.yscale==='log';
  const l=45,r=w-18, top=13, bottom=h-22;
  const split=Math.floor(top+(bottom-top)*.69);
  const rt=split+Math.min(10,(bottom-top)*.055), residualY=(bottom+rt)/2;
  const xf=t=>l+t*(r-l)/duration;
  // Rebin outer trace separately on each side so no pre-peak count
  // contaminates a fitted group. Drop no short groups and never log-fit.
  const outside=(a,b)=>{
    const t=[], v=[];
    for(let i=a;i<b;i+=cfg.rebin) {
      const stop=Math.min(i+cfg.rebin,b);
      let sum=0; for(let k=i;k<stop;k++)sum+=trace.raw[k];
      t.push((i+(stop-i-1)/2)*dt); v.push(sum);
    }
    return {t,v};
  };
  const pre=outside(0,cfg.start),post=outside(cfg.stop,n);
  const peak=Math.max(1,maxFinite(pre.v),maxFinite(post.v),maxFinite(trace.obs),maxFinite(trace.model));
  const maximum=logarithmic?Math.ceil(Math.log10(peak)*2)/2+.15:niceTop(peak*1.04);
  const minimum=logarithmic?-1:0;
  const yf=v=>split-(clamp(logarithmic?Math.log10(Math.max(.1,v)):v,minimum,maximum)-minimum)/(maximum-minimum)*(split-top);
  const [t1,t2]=dragWindow||[cfg.start,cfg.stop];
  const left=xf(t1*dt), right=xf(t2*dt);
  c.fillStyle='#f5f7fc';c.fillRect(l,top,left-l,bottom-top);c.fillRect(right,top,r-right,bottom-top);
  const yticks=[];
  if(logarithmic) {
    const stride=Math.max(1,Math.ceil((maximum-minimum)/Math.max(3,Math.floor((split-top)/20))));
    for(let k=minimum;k<=maximum;k+=stride)yticks.push(10**k);
  } else {
    for(let k=0;k<=4;k++)yticks.push(maximum*k/4);
  }
  for(const v of yticks){
    const y=yf(v);line(c,l,y,r,y,grid);txt(c,num(v,3),l-7,y,'right');
  }
  const nticks=Math.max(3,Math.min(7,Math.floor((r-l)/72)));
  const rawStep=duration/nticks,order=10**Math.floor(Math.log10(rawStep));
  const stride=[1,2,2.5,4,5,8,10].find(v=>v>=rawStep/order)*order;
  for(let k=0;k<=duration+1e-7;k+=stride) {
    const x=xf(k);line(c,x,top,x,bottom,grid);
    if(x<r-26)txt(c,num(k),x,bottom+13,'center');
  }
  txt(c,'ns',r,bottom+13,'right');
  line(c,l,split,r,split,axis);
  line(c,l,top,l,split,axis);
  line(c,l,residualY,r,residualY,axis);
  txt(c,'Δ',l-9,residualY,'right');
  const drawPoints=(times,values,color)=>{
    const radius=clamp((r-l)/Math.max(10,n/cfg.rebin)*.62,.85,2.5);
    for(let j=0;j<times.length;j++){
      const value=values[j];
      if(value===0&&logarithmic)continue;
      circle(c,xf(times[j]),yf(value),radius,color);
    }
  };
  drawPoints(pre.t,pre.v,'#9eabc5');drawPoints(post.t,post.v,'#9eabc5');
  drawPoints(trace.time,trace.obs,measurement);
  if(trace.components?.length>1){
    const colors=['#397a91','#8458ba','#399861'];
    c.save();c.setLineDash([3,3]);
    trace.components.forEach((values,i)=>{
      const visible=values.map(v=>logarithmic&&v<.1?null:v);
      curveLine(c,trace.time,visible,xf,yf,colors[i],1.1);
    });
    c.restore();
  }
  curveLine(c,trace.time,trace.model,xf,yf,model,2);
  let range=0;for(const v of trace.residual)if(Number.isFinite(v))range=Math.max(range,Math.abs(v));
  const rf=v=>residualY-v/(range||1)*(bottom-rt)*.47;
  curveLine(c,trace.time,trace.residual,xf,rf,residual,1.1);
  if(bottom-rt>29 && range>0) {
    txt(c,num(range,2),l-9,rt,'right');txt(c,'−'+num(range,2),l-9,bottom,'right');
  }
  for(const x of [left,right]) {
    c.save();c.setLineDash([4,3]);line(c,x,top,x,bottom,'#788adb',1.2);c.restore();
    if(trace.source==='map')continue;
    c.fillStyle='#5369db'; c.beginPath(); c.moveTo(x-4,top-5);
    c.lineTo(x+4,top-5);c.lineTo(x+4,top);c.lineTo(x,top+4);c.lineTo(x-4,top);
    c.closePath();c.fill();
  }
  return {l,r,top,bottom,left,right,pre,post};
}

export function drawHistogram(canvas,m,hist=null) {
  const {c,w,h}=canvas2d(canvas);
  if(!m||w<130||h<70)return null;
  hist=hist||m.histogram;
  if(!hist.n){txt(c,'当前范围没有有效像素',w/2,h/2,'center');return null;}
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
