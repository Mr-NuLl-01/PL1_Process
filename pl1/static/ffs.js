// Local experimental photon fluctuation panel. No state is shared with a FLIM fit.
const key = id => document.getElementById('ffs-' + id);
const colors = ['#304ec5','#068574','#d65d20','#8335b4'];
const ink = '#243551', mute = '#5a6b83', rule = '#dce4ef';
const tick = x => x !== 0 && (Math.abs(x)<0.001 || Math.abs(x)>9999)
  ? x.toExponential(1) : String(Number(x.toPrecision(3)));
const ns = 'http://www.w3.org/2000/svg';
function add(parent,name,attrs={},label) {
  const el = document.createElementNS(ns,name);
  for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
  if(label!=null)el.textContent=label;
  if(parent)parent.append(el);
  return el;
}
function label(svg,x,y,txt,align='middle',fill=mute,size=13) {
  return add(svg,'text',{x,y,'text-anchor':align,fill,'font-size':size},txt);
}
function line(svg,x1,y1,x2,y2,stroke=rule) {
  add(svg,'line',{x1,y1,x2,y2,stroke,'stroke-width':1});
}
function chart(p,demo) {
  const s=add(null,'svg',{xmlns:ns,viewBox:'0 0 720 348',width:720,height:348,
    'font-family':'Segoe UI, Microsoft YaHei UI, sans-serif',role:'img','aria-label':p.name});
  add(s,'rect',{x:0,y:0,width:720,height:348,fill:'#fff'});
  label(s,16,26,(demo?'[DEMO]  ':'')+p.name,'start',ink,16).setAttribute('font-weight','600');
  if(p.kind==='grid')drawGrid(s,p);else drawLines(s,p);
  return s;
}

function drawLines(s,p) {
  const L=93,R=676,T=60,B=289,w=R-L,h=B-T,rows=p.rows;
  const log=p.logX?Math.log10:x=>x, inv=p.logX?x=>10**x:x=>x;
  const bar=p.kind==='bars', n=p.curves;
  const offset=bar ? .5 : 0;
  const xmin=log(rows[0][0])-offset,xmax=log(rows.at(-1)[0])+offset;
  let lo=0,hi=0;
  for(const row of rows)for(let j=1;j<=n;j++){
    lo=Math.min(lo,row[j]);hi=Math.max(hi,row[j]);
  }
  if(lo===hi)hi=1;
  const margin=(hi-lo)*.05;
  hi+=margin;if(lo<0)lo-=margin;
  const x=v=>L+w*(log(v)-xmin)/(xmax-xmin),y=v=>B-h*(v-lo)/(hi-lo);
  label(s,L,T-9,p.yTitle,'start',ink);
  label(s,(L+R)/2,335,p.xTitle+(p.logX?'   ·   log₁₀':''),'middle',ink);
  for(let i=0;i<6;i++){
    const X=L+w*i/5,Y=B-h*i/5;
    line(s,L,Y,R,Y);line(s,X,T,X,B);
    label(s,L-11,Y+4,tick(lo+(hi-lo)*i/5),'end');
    label(s,X,B+22,tick(inv(xmin+(xmax-xmin)*i/5)));
  }
  line(s,L,y(0),R,y(0),'#a3b2cb');
  for(let j=0;j<n;j++) {
    const color=colors[j], legend=R-86*(n-j);
    add(s,'rect',{x:legend,y:15,width:12,height:12,rx:3,fill:color});
    label(s,legend+18,26,p.columns[j+1],'start',ink);
    const points=rows.map(r=>[x(r[0]).toFixed(3),y(r[j+1]).toFixed(3)]);
    const d=bar?points.map(([u,v])=>'M'+u+' '+B+'V'+v).join(''):'M'+points.join('L');
    add(s,'path',{d,fill:'none',stroke:color,'stroke-linejoin':'round',
      'stroke-width':bar?Math.max(.6,.8*w/(xmax-xmin)):2});
  }
}

// Grid values are rasterized once per plot. Text, axes and legend remain vectors.
function drawGrid(s,p){
  const matrix=p.values,h=matrix.length,w=matrix[0].length;
  const carpet=p.key==='carpet', rics=p.key==='rics';
  const scale=Math.min(488/w,228/h);
  const W=carpet?470:w*scale,H=carpet?228:h*scale;
  const L=111+(488-W)/2, T=55+(228-H)/2;
  const c=document.createElement('canvas');c.width=w;c.height=h;
  const ctx=c.getContext('2d'), buffer=ctx.createImageData(w,h);
  let lo=Infinity,hi=-Infinity;
  for(const row of matrix)for(const v of row)if(v!=null){lo=Math.min(lo,v);hi=Math.max(hi,v);}
  if(!Number.isFinite(lo)){label(s,360,180,'无有效值，未填零。');return;}
  const diverge=carpet||rics;
  if(diverge){hi=Math.max(-lo,hi);lo=-hi;}
  const palette=diverge?[[47,67,171],[246,247,249],[200,56,29]]:
    [[27,30,89],[32,94,161],[27,163,161],[135,213,135],[252,217,93]];
  const rgb=t=>{
    const u=t*(palette.length-1),i=Math.max(0,Math.min(palette.length-2,Math.floor(u)));
    return palette[i].map((v,k)=>Math.round(v+(u-i)*(palette[i+1][k]-v)));
  };
  for(let j=0;j<h;j++)for(let i=0;i<w;i++){
    const v=matrix[j][i];
    buffer.data.set([...(v==null?[170,176,184]:rgb(hi>lo?(v-lo)/(hi-lo):.5)),255],4*(w*j+i));
  }
  ctx.putImageData(buffer,0,0);
  add(s,'image',{x:L,y:T,width:W,height:H,preserveAspectRatio:'none',
    href:c.toDataURL('image/png'),'image-rendering':'pixelated'});
  label(s,32,45,p.columns[1],'start',ink);
  label(s,L+W/2,335,p.columns[0],'middle',ink);
  for(const axis of ['x','y']){
    const max=axis==='x'?w:h,extent=axis==='x'?W:H;
    const count=Math.max(1,Math.min(max,Math.floor(extent/(axis==='x'?67:36))));
    for(let i=0;i<count;i++){
      const id=Math.round(i*(max-1)/Math.max(1,count-1)),pos=(id+.5)/max;
      if(axis==='x')label(s,L+W*pos,T+H+20,String(id));
      else label(s,L-10,T+H*pos+4,carpet?tick(p.axis_y[id]):String(id),'end');
    }
  }
  label(s,617,45,p.columns[2],'start',ink);
  const ramp=add(add(s,'defs'),'linearGradient',{id:'ffs-ramp',x1:0,x2:0,y1:0,y2:1});
  palette.forEach((_,i)=>{
    const t=i/(palette.length-1);
    add(ramp,'stop',{offset:t,'stop-color':'rgb('+rgb(hi>lo?1-t:.5).join(',')+')'});
  });
  add(s,'rect',{x:618,y:55,width:13,height:228,fill:'url(#ffs-ramp)'});
  for(const t of [0,.5,1])label(s,638,60+228*t,tick(hi+(lo-hi)*t),'start');
  if(carpet)label(s,698,335,'lag index ↓','end',mute,12);
}

function download(data,mime,name) {
  const url=URL.createObjectURL(new Blob([data],{type:mime}));
  const a=document.createElement('a');a.download=name;a.href=url;
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}
function csv(p) {
  const columns=[...p.columns],lines=[];
  if(p.key==='rics')columns.push('lag_s','pairs');
  if(p.key==='carpet')columns.push('lag_lines','pairs');
  lines.push(columns.join(','));
  if(p.kind==='grid'){
    p.values.forEach((row,y)=>row.forEach((v,x)=>{
      const record=[x,p.axis_y?.[y]??y,v];
      if(p.key==='rics')record.push(x*p.pixel_s+y*p.line_s,p.frames*(p.width-x)*(p.height-y));
      if(p.key==='carpet')record.push(p.lag_lines[y],p.scans-p.lag_lines[y]);
      lines.push(record.join(','));
    }));
  }else for(const row of p.rows)lines.push(row.join(','));
  return '\ufeff'+lines.join('\r\n')+'\r\n';
}

const descriptions={
  trace:'CSV 表头 time_s,ch1 或 time_s,ch1,ch2。每行一个连续等宽计数窗，第一列是起始时间（秒），至少 32 窗。合并后自动更新窗宽和 PCH。',
  line:'CSV 表头 time_s,x0,x1,…。仅同向重复扫描同一条线；每行一次扫描，首列为行起点时间（秒），随后为各位置计数，至少 32 行。',
  stack:'单通道多页 TIFF，一页一帧，同一区域连续采集至少 8 帧。请输入相邻帧起始时刻之差。不能使用 Z 堆栈、彩色图、平均图或寿命图。',
  raster:'单通道多页计数 TIFF，至少 8 帧同向逐行扫描。周期均指相邻起始时刻之差，行和帧周期含回扫。不要导入双向或隔行扫描。'
};
function field(id,name,placeholder) {
  return '<label>'+name+'<input id="ffs-'+id+'" type="number" min="0" step="any" placeholder="'+placeholder+'"></label>';
}

export function openFFS({modal,post}){
  modal('荧光波动光谱 · FFS',`
    <div id="ffs-panel">
      <div class="hint" style="margin-bottom:10px">实验性 · 使用独立的宏时间记录。单张 FLIM 的衰减时间道不是采集时序，当前图像不会被当作 FFS 输入。</div>
      <select id="ffs-mode" aria-label="采集模式">
        <option value="trace">连续点计数　FCS / FCCS / PCH</option>
        <option value="line">重复线扫描　Scanning FCS</option>
        <option value="stack">时间图像栈　N&amp;B</option>
        <option value="raster">单向栅格扫描　RICS + N&amp;B</option>
      </select>
      <div class="note" id="ffs-schema"></div>
      <div id="ffs-inputs" style="display:grid;align-items:end;gap:8px;grid-template-columns:repeat(3,minmax(0,1fr))">
      <label id="ffs-bin-wrap">合并窗数<input id="ffs-bin" type="number" min="1" max="4096" step="1" value="1"></label>
      ${field('frame','帧周期 / ms','必填')}
      ${field('line','行周期 / ms','含回扫')}
      ${field('pixel','像素周期 / µs','非寿命时间道')}
      </div>
      <div class="dual" style="margin-top:12px;gap:8px">
        <button class="button" id="ffs-pick">选择文件</button>
        <input hidden id="ffs-file" type="file">
        <span class="hint grow" id="ffs-name" style="overflow:hidden;white-space:nowrap;text-overflow:ellipsis"></span>
        <button class="button" id="ffs-demo">查看合成示例</button>
        <button class="button primary" id="ffs-run">分析文件</button>
      </div>
      <label class="toggle" style="margin-top:10px"><input type="checkbox" id="ffs-check">确认是等间隔原始光子计数，多通道同步，未平均或归一化</label>
      <div id="ffs-msg" role="status" class="dialog-error"></div>
      <div id="ffs-output" hidden>
        <div id="ffs-info" class="note"></div>
        <div class="dual" style="gap:8px">
          <select id="ffs-view" aria-label="结果图层"></select>
          <button class="button" id="ffs-csv">CSV</button>
          <button class="button" id="ffs-svg">SVG</button>
          <button class="button" id="ffs-json">全部 JSON</button>
        </div>
        <div id="ffs-chart" style="margin-top:8px;aspect-ratio:720/348"></div>
        <div id="ffs-warnings" class="hint"></div>
      </div>
      <div class="hint" style="margin-top:10px">仅输出观测统计量，不推断扩散系数、分子浓度或结合状态。详见 docs/ffs.md。</div>
    </div>`,true);
  const root=key('panel'), get=id=>root.querySelector('#ffs-'+id);
  let result=null, seq=0;
  const current=()=>result.plots[Number(get('view').value)];
  const filename=()=>'FFS_'+(result.demo?'DEMO_':'')+current().key;
  function clear(){
    seq++;result=null;get('output').hidden=true;get('msg').textContent='';
    get('run').disabled=false;get('demo').disabled=false;
  }
  function configure(){
    clear();
    const mode=get('mode').value;
    get('schema').textContent=descriptions[mode];
    get('bin-wrap').hidden=mode!=='trace';
    for(const id of ['line','pixel','frame'])get(id).parentNode.hidden=!(
       mode==='raster'||(mode==='stack'&&id==='frame'));
    get('file').accept=['line','trace'].includes(mode)?'.csv':'.tif,.tiff';
    get('file').value='';get('check').checked=false;
    get('name').textContent='本机文件 · ≤ 64 MiB';
  }
  function render(){
    get('chart').replaceChildren(chart(current(),result.demo));
  }
  async function run(demo){
    clear();
    const mark=seq;
    try{
      const mode=get('mode').value,file=get('file').files[0];
      const spec={mode,demo};
      if(!demo){
        if(!file||!file.size||file.size>64*1024*1024)throw Error('请选择不超过 64 MiB 的非空文件。');
        if(!get('check').checked)throw Error('分析前请先确认时序和计数类型。');
        spec.confirmed=true;
        if(mode==='trace')spec.bin_factor=Number(get('bin').value);
        if(mode==='stack'||mode==='raster')spec.frame_s=Number(get('frame').value)*1e-3;
        if(mode==='raster'){
          spec.line_s=Number(get('line').value)*1e-3;
          spec.pixel_s=Number(get('pixel').value)*1e-6;
        }
      }
      get('run').disabled=get('demo').disabled=true;
      get('msg').textContent='正在计算…';
      const data=await post('ffs',{},{
        body:demo?new Blob([]):file,
        headers:{'X-PL-Spec':encodeURIComponent(JSON.stringify(spec))}
      });
      if(mark!==seq||!root.isConnected)return;
      result=data;
      get('view').replaceChildren(...result.plots.map((p,i)=>new Option(p.name,i)));
      get('info').textContent=(demo?'合成演示 · 固定参数，不使用所选文件或输入值':'本机计数文件')+
        '　'+result.info.join('  /  ');
      get('warnings').textContent=result.warnings.join(' ')+' 灰色或空白单元无有效值。';
      get('msg').textContent='';
      get('output').hidden=false;
      render();
      get('output').scrollIntoView({block:'nearest'});
    }catch(e){
      if(mark===seq)get('msg').textContent=e.message;
    }finally{
      if(mark===seq)get('run').disabled=get('demo').disabled=false;
    }
  }
  get('pick').onclick=()=>get('file').click();
  get('file').onchange=()=>{
    clear();get('check').checked=false;
    get('name').textContent=get('file').files[0]?.name||'本机文件 · ≤ 64 MiB';
  };
  get('inputs').oninput=get('check').onchange=clear;
  get('mode').onchange=configure;
  get('view').onchange=render;
  get('demo').onclick=()=>run(true);get('run').onclick=()=>run(false);
  get('csv').onclick=()=>download(csv(current()),'text/csv;charset=utf-8',filename()+'.csv');
  get('svg').onclick=()=>download(new XMLSerializer().serializeToString(get('chart').firstChild),
    'image/svg+xml',filename()+'.svg');
  get('json').onclick=()=>download(JSON.stringify(result),'application/json',
       'FFS_'+(result.demo?'DEMO_':'')+result.mode+'.json');
  configure();
}
