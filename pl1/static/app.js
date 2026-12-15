import {
  applyStyle, autoRange, clamp, decodeMap, drawHistogram, drawMap, drawTrace,
  gradient, int, isCategory, mapPoint, num,
} from './plots.js';

const $ = id => document.getElementById(id);
const all = selector => [...document.querySelectorAll(selector)];
const on = (id, event, fn) => $(id).addEventListener(event, fn);
const click = (id, fn) => on(id, 'click', fn);
const delay = ms => new Promise(resolve => setTimeout(resolve,ms));
const htmlEscape = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;',
})[c]);
const paths = {
  layers:'M3 7l9-4 9 4-9 4-9-4Zm0 5 9 4 9-4M3 17l9 4 9-4',
  info:'M12 11v5m0-9v.4M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0',
  folder:'M3 18V6a2 2 0 0 1 2-2h4l2 3h7a2 2 0 0 1 2 2v1M3 18l3-8h16l-3 9H4a1 1 0 0 1-1-1Z',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  settings:'M9 3h6l.7 2.6 2.1 1.2 2.6-.6 2 4.5-2.1 1.8v2L22 17l-3 3.4-2.5-.9-2 1.2-.4 1.3H10l-.8-2-2.4-1.3-2.3.5-2.2-4 1.8-2v-2.5L2.3 9l2.6-4 2.6.9L9 5ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
  sliders:'M3 6h7m4 0h7M3 12h11m4 0h3M3 18h3m4 0h11M14 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m4 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m-8 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  reset:'M4 4v6h6M4 10a8 8 0 1 1 1 7', down:'m6 9 6 6 6-6',
  point:'M12 2v5m0 10v5M2 12h5m10 0h5M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 12h.1',
  play:'m7 4 13 8-13 8Z', stop:'M5 5h14v14H5z',
  area:'M4 8V4h4m4 0h2m3 0h3v4m0 4v2m0 3v3h-3m-4 0h-2m-3 0H4v-3m0-4v-2',
  compare:'M3 4h7v16H3zM14 4h7v16h-7zM6 8h1m10 8h1',
  plus:'M4 12h16M12 4v16', minus:'M4 12h16',
  grid:'M3 3h18v18H3zM9 3v18m6-18v18M3 9h18M3 15h18',
  right:'m9 5 7 7-7 7', close:'M5 5l14 14M5 19 19 5',
  help:'M9 9a3 3 0 1 1 5 2.1c-1.4 1-2 1.8-2 3M12 17h.1M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0',
  curve:'M3 3v18h18M6 6c2 14 5 9 13 11', chart:'M5 20V9m5 11V4m5 16V7m5 13v-5',
  picture:'M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M17 8a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
  export:'M4 3h11l5 5v13H4zM14 3v6h6M8 13h8m-8 4h8',
};
function icons(root=document) {
  for(const el of root.querySelectorAll('[data-icon]')) {
    el.innerHTML=`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"><path d="${paths[el.dataset.icon]}"/></svg>`;
  }
}
icons();
const app = {
  ws:null, cfg:null, meta:null, job:null, point:{x:0,y:0}, trace:null, zoom:1, focus:null,
  maps:[null,null], geo:[null,null], active:0, radius:0, select:'point', units:'bin',
  styles:{}, yscale:'log', histBins:64, frame:null, loading:false, viewport:null,
  traceSource:'live', histSettings:{}, histResult:{}, figures:{},
};
let serial=0, mapRequests=[0,0], histRequests={}, pointRequest=0, traceTimer=0, toastTimer=0, dropCount=0;
const dialog=$('dialog');
const nonce=location.hash.slice(1) || sessionStorage.getItem('pl1-session');
if (location.hash) {
  sessionStorage.setItem('pl1-session',nonce);
  history.replaceState(null,'',location.pathname);
}

async function post(action,data={},upload=null,download=false) {
  const headers={'X-PL-Session':nonce,...upload?.headers};
  if(!upload)headers['Content-Type']='application/json';
  const body=upload?.body??JSON.stringify({epoch:app.ws?.epoch,rev:app.ws?.rev,...data});
  let res;
  try {res=await fetch('/api/'+action,{method:'POST',headers,body,cache:'no-store'});}
  catch {throw new Error('与本机程序的连接已断开，请重新启动 PL1 Process。');}
  if(!res.ok) {
    const error=await res.json().catch(()=>null);
    throw new Error(error?.error||'操作未完成，请检查文件和参数。');
  }
  if(!download)return res.json();
  const name=/filename="([^"]+)"/.exec(res.headers.get('Content-Disposition')||'')?.[1]||'PL1-result';
  const blob=await res.blob();
  if(download==='blob')return {blob,name};
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);link.download=name;
  document.body.appendChild(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(link.href),90000);
  return name;
}

function say(message,bad=false) {
  const box=$('toast');box.textContent=message;box.classList.toggle('error',bad);box.hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,bad?7000:3300);
}
function error(exc) {
  if(dialog.open&&$('dialog-error'))$('dialog-error').textContent=exc.message;
  else say(exc.message,true);
}
function block(message='') {
  app.loading=Boolean(message);$('blocker').hidden=!message;
  $('blocker').querySelector('span').textContent=message;
}
function modal(title,body,wide=false) {
  $('d-title').textContent=title;
  $('d-body').innerHTML=body+'<div id="dialog-error" class="dialog-error" role="alert"></div>';
  dialog.classList.toggle('wide',wide);icons($('d-body'));
  if(!dialog.open)dialog.showModal();
  dialog.scrollTop=0;
}
function menu(id,ico,heading,hint) {
  return `<button class="menu-btn" id="${id}"><i data-icon="${ico}"></i><span><b>${htmlEscape(heading)}</b><small>${htmlEscape(hint)}</small></span></button>`;
}
function table(rows,analytic=false) {
  return `<table class="${analytic?'analytic':''}"><tbody>`+rows.map(row=>
    '<tr>'+row.map(v=>'<td>'+htmlEscape(v)+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
click('d-close',()=>dialog.close());
dialog.addEventListener('click',e=>{
  if(e.target===dialog){
    const box=dialog.getBoundingClientRect();
    if(e.clientX<box.left||e.clientX>box.right||e.clientY<box.top||e.clientY>box.bottom)dialog.close();
  }
});
function seg(id,value) {
  for(const b of $(id).querySelectorAll('button')) {
    const active=b.dataset.value===String(value);b.classList.toggle('active',active);
    b.setAttribute('aria-pressed',String(active));
  }
}
function group(id,fn) {
  $(id).onclick=e=>{
    const b=e.target.closest('button');if(!b||b.disabled)return;
    seg(id,b.dataset.value);fn(b.dataset.value);
  };
}
function options(el,values,chosen) {
  el.replaceChildren(...values.map(([v,name])=>new Option(name,v)));
  if(chosen!=null)el.value=String(chosen);
}
const styleFor=key=>app.styles[key]||{};
const layerFor=slot=>slot===0?app.ws.native[0].key:$('layer').value;
const labelFor=key=>app.ws.metrics.find(m=>m.key===key)?.label||key;
const unitFor=m=>m?.normalized?'0–1':m?.units||'';
const dirty=()=>Boolean(app.ws.fit && Object.keys(app.cfg).some(k=>app.cfg[k]!==app.ws.fit.settings[k]));
function requiresFit(key) {
  return app.ws.fit?.metrics?.includes(key?.split('__').at(-1)) || false;
}
function isStale(key){return dirty()&&requiresFit(key);}
function setActive(slot) {
  if(!app.maps[slot])slot=0;
  app.active=slot;
  seg('hist-source',slot);
  all('.map-panel').forEach(el=>el.classList.toggle('selected',+el.dataset.slot===slot));
  drawStats();
}

function drawStats() {
  const m=app.maps[app.active];
  const h=m&&(app.histResult[m.key]||m.histogram);
  app.histGeo=drawHistogram($('hist'),m,h);
  if(!h){$('hist-stats').replaceChildren();return;}
  const extra=h.ymode&&h.ymode!=='count'?
    (h.ymode==='probability'?'概率':'密度'):(h.normalized?'X · 归一化':'像素');
  $('hist-stats').innerHTML=[
    ['均值',num(h.mean)],['中位',num(h.median)],['标准差',num(h.std)],['分布',extra],
  ].map(([label,v])=>`<span>${label}<b>${v}</b></span>`).join('');
  $('hist-stats').title=`${m.label} ${h.units??unitFor(m)} · 范围内 ${int(h.n)} / ${int(h.n_total)} · 下方 ${int(h.n_under||0)} · 上方 ${int(h.n_over||0)} · 无效 ${int(h.n_invalid)}`;
}
const histSpec=(key)=>({bins:app.histBins,...app.histSettings[key]});
async function refreshHist(m) {
  if(!m)return;
  const key=m.key, epoch=app.ws.epoch, rev=app.ws.rev;
  const id=(histRequests[key]||0)+1;histRequests[key]=id;
  const h=await post('histogram',{key,normalized:m.normalized,histogram:histSpec(key)});
  if(histRequests[key]!==id||epoch!==app.ws.epoch||rev!==app.ws.rev)return;
  app.histResult[key]=h;
  if(app.maps[app.active]?.key===key)drawStats();
}
function drawMaps(box=null) {
  if(!app.ws)return;
  app.maps.forEach((m,slot)=>{
    const foot=$('foot'+slot);
    app.geo[slot]=drawMap($('map'+slot),m,app,box);
    if(!m){foot.textContent='';return;}
    const idx=app.point.y*app.ws.width+app.point.x;
    const value=m.data[idx], units=unitFor(m);
    const xy=app.ws.meta.pixel_size_um?'µm':'px';
    const textValue=m.key==='status'?app.meta.statuses[value]:num(value,5);
    const stale=isStale(m.key);
    const countText=m.histogram.n_invalid?`无效 ${int(m.histogram.n_invalid)}`:`${int(m.histogram.n)} 像素`;
    const tag=app.point.roi?'中心':'选点';
    foot.innerHTML=`<span>${tag} <b>${htmlEscape(textValue)}</b> ${htmlEscape(units)}</span>
      <span class="${stale?'alert':''}">${stale?'参数已改，请重算':countText+' · 轴 '+xy}</span>`;
    foot.title=`显示范围 ${num(m.view.vmin)} – ${num(m.view.vmax)}；色标外 ${int(m.clipped)} 像素，原值未裁剪；网格坐标从左上首像素起算。`;
    all('.map-panel')[slot].classList.toggle('stale',stale);
  });
  $('fit-view').textContent=(100*app.zoom)+'%';
  $('view-range').classList.toggle('attention',Boolean(app.viewport));
  $('zoom-out').disabled=app.zoom<=1;
  $('zoom-in').disabled=app.zoom>=8;
}
function drawDecay(window=null) {
  app.traceGeo=drawTrace($('trace'),app,window);
  const t=app.trace;
  if(!t)return;
  const v=t.values, n=t.settings.components;
  const desc=t.source==='map'?'整图原结果'+(t.settings.radius?' · 邻域':''):
    app.point.roi?'选区求和':t.settings.radius?'邻域求和':'单点';
  $('trace-desc').textContent=desc+' · '+int(t.total);
  let text;
  if(v.valid) {
    const tau=n===1?'τ':'τᵢ';
    text=`<span class="fit-tau">${tau}<b>${num(v.tau_int)} ns</b></span>`;
    if(n===1)text+=`<span>标准误 <b>${num(v.tau_se_1,3)}</b></span>`;
    else text+=`<span>τₐ <b>${num(v.tau_amp)} ns</b></span>`;
    text+=`<span>D/ν <b>${num(v.quality,3)}</b></span><span class="minor">背景 <b>${num(v.background,3)}</b></span>`;
    if(Array.from({length:n},(_,i)=>i+1).some(i=>v['tau_se_'+i]>=v['tau_'+i]))
      text+='<span class="bad">弱约束</span>';
  } else text=`<span class="bad">${htmlEscape(t.reason)}</span><span>查看拟合详情</span>`;
  $('details').innerHTML=text+'<i data-icon="right"></i>';icons($('details'));
}
function redraw() {
  if(!app.ws)return;
  drawMaps();drawDecay();drawStats();
}
new ResizeObserver(()=>{if(app.ws)requestAnimationFrame(redraw);}).observe(document.querySelector('.plots'));
window.addEventListener('resize',()=>requestAnimationFrame(redraw));

async function refreshMap(slot) {
  const request=++mapRequests[slot];
  const key=layerFor(slot), style=styleFor(key), epoch=app.ws.epoch, rev=app.ws.rev;
  const btn=all('.color-btn')[slot], fig=all('.figure-btn')[slot];
  if(!key) {
    app.maps[slot]=null;
    btn.disabled=true;fig.disabled=true;
    if(slot===1) { $('empty-map').hidden=false; $('r-unit').textContent=''; }
    drawMaps();setActive(0);return;
  }
  const result=await post('image',{key,normalized:!!style.normalized,bins:app.histBins});
  if(request!==mapRequests[slot]||epoch!==app.ws.epoch||rev!==app.ws.rev)return;
  const map=decodeMap(result);applyStyle(map,style,app.meta.palettes);
  app.maps[slot]=map;
  btn.disabled=false;fig.disabled=false;btn.querySelector('.swatch').style.background=gradient(map.lut);
  $(slot?'r-unit':'l-unit').textContent=unitFor(map);
  if(slot===1)$('empty-map').hidden=true;
  drawMaps();drawStats();
  await refreshHist(map);
}

function windowLabels() {
  const cfg=app.cfg, bin=app.units==='bin';
  for(const k of ['start','stop']) {
    const el=$(k);
    el.min=0;el.max=bin?app.ws.n:app.ws.dt*app.ws.n;
    el.step=bin?'1':'any'; el.value=bin?cfg[k]:+((cfg[k]*app.ws.dt).toFixed(7));
  }
  const a=cfg.start, b=cfg.stop;
  $('window-caption').textContent=bin
    ? `${num(a*app.ws.dt,5)}–${num(b*app.ws.dt,5)} ns`
    : `[${a}, ${b}) bin`;
  $('window-caption').title='原生道从 0 起，含起点不含终点。以 ns 输入时取最近原生道边界。';
}
function applyControls() {
  const cfg=app.cfg;
  seg('components',cfg.components);seg('units',app.units);
  $('rebin').value=cfg.rebin;$('radius').value=cfg.radius;$('backend').value=cfg.backend;
  $('min-counts').value=cfg.min_counts;$('background').value=cfg.background??'';
  $('tau-min').value=cfg.tau_min_ns??'';$('tau-max').value=cfg.tau_max_ns??'';
  $('iterations').value=cfg.max_iter;app.radius=cfg.radius;windowLabels();
}
function readControls() {
  if(!app.ws?.has_trace)return true;
  const nullable=id=>$(id).value===''?null:$(id).valueAsNumber;
  if(!$('controls').reportValidity())return false;
  const endpoint=id=>Math.round($(id).valueAsNumber/(app.units==='ns'?app.ws.dt:1));
  const cfg={...app.cfg,start:endpoint('start'),stop:endpoint('stop'),
    components:+$('components').querySelector('.active').dataset.value,
    rebin:+$('rebin').value,radius:+$('radius').value,backend:$('backend').value,
    min_counts:$('min-counts').valueAsNumber,background:nullable('background'),
    tau_min_ns:nullable('tau-min'),tau_max_ns:nullable('tau-max'),
    max_iter:$('iterations').valueAsNumber};
  app.cfg=cfg;app.radius=cfg.radius;
  windowLabels();runStatus();drawMaps();
  return true;
}
function paramsChanged() {
  if(!app.ws?.has_trace||app.loading||app.job)return;
  if(!readControls())return;
  setTraceSource('live');
  schedulePoint();
}
function runStatus() {
  const run=app.ws.fit, el=$('run-note');
  if(app.job)return;
  const n=app.ws.height*app.ws.width;
  if(!app.ws.has_trace){
    $('device').textContent='数值图工作台';$('timing').textContent=`${app.ws.meta.bit_depth} 位源文件 · 原生像素`;
    return;
  }
  el.className='run-note';
  if(dirty()) {el.textContent='新参数仅用于选点，请重新拟合全图';el.classList.add('attention');}
  else if(run) {
    el.textContent=`${int(run.valid)}/${int(n)} 有效 · ${run.seconds.toFixed(2)} s`;
    el.classList.add(run.valid===n?'good':'attention');
  } else el.textContent=`当前通道 · ${int(n)} 个像素`;
  $('device').textContent=run?'全图 '+run.backend.toUpperCase():(app.meta.cuda?'CUDA 可用':'CPU 可用');
  $('device').title=run?.note||app.meta.cuda_note;
  $('timing').textContent=`原生 ${num(app.ws.dt*1000,6)} ps/bin · ${app.ws.n} 道`;
}
function pointData(){return {point:app.point,settings:app.cfg,trace_source:app.traceSource};}
function setTraceSource(source) {
  app.traceSource=source==='map'&&app.ws?.fit&&!app.point.roi?'map':'live';
  seg('trace-source',app.traceSource);
  $('trace-source').querySelector('[data-value="map"]').disabled=!app.ws?.fit||!!app.point.roi;
}
function pointFields() {
  $('px').value=app.point.x;$('py').value=app.point.y;
  const roi=app.point.roi;
  $('area-text').hidden=!roi;
  if(roi)$('area-text').textContent=`${roi[2]-roi[0]+1} × ${roi[3]-roi[1]+1} px`;
  $('fit-point').querySelector('span').textContent=roi?'拟合选区总和':'拟合单点';
  if(!app.ws.has_trace){
    const m=app.maps[app.active]||app.maps[0], value=m?.data[app.point.y*app.ws.width+app.point.x];
    $('tiff-selection').textContent=`X ${app.point.x}, Y ${app.point.y} · ${num(value,7)} ${unitFor(m)}`;
  }
  setTraceSource(app.traceSource);
}
async function getPoint() {
  if(!app.ws?.has_trace)return;
  clearTimeout(traceTimer);
  const request=++pointRequest, epoch=app.ws.epoch;
  try {
    const result=await post('point',pointData());
    if(request!==pointRequest||epoch!==app.ws.epoch)return;
    app.trace=result;drawDecay();
  } catch(e) {
    if(request===pointRequest&&epoch===app.ws.epoch) {
      app.trace=null;drawDecay();$('details').textContent='无法拟合 · '+e.message;
      error(e);
    }
  }
}
function schedulePoint() {
  if(!app.ws?.has_trace)return;
  clearTimeout(traceTimer);pointRequest++;
  traceTimer=setTimeout(getPoint,125);
}
function move(point,immediate=false) {
  if(!app.ws)return;
  app.point=point;
  if(app.zoom>1&&app.geo[0]){
    const g=app.geo[0];
    if(point.x<g.sx||point.y<g.sy||point.x>=g.sx+g.countX||point.y>=g.sy+g.countY)
      app.focus=point;
  }
  pointFields();drawMaps();if(immediate)getPoint();else schedulePoint();
}
function updateLayerList(preferred) {
  const list=app.ws.metrics.filter(m=>m.key!==app.ws.native[0].key);
  document.body.classList.toggle('single-plane',!app.ws.has_trace&&!list.length);
  const key=[preferred,'tau_int','mean_arrival',list[0]?.key].find(k=>list.some(m=>m.key===k));
  options($('layer'),list.length?list.map(m=>[m.key,m.label]):[['','寿命图']],key);
  $('layer').disabled=!list.length;
  $('hist-source').querySelector('[data-value="1"]').disabled=!list.length;
  setTraceSource(app.traceSource);
  const comparison=app.ws.comparison;
  $('compare-status').hidden=!comparison;
  if(comparison) {
    const st=comparison, unit=app.ws.metrics.find(m=>m.key===st.key)?.units||'';
    $('compare-status').querySelector('span').textContent=`${labelFor(st.key)} − 参考 · ${int(st.n)} 共同像素 · MAE ${num(st.mae)} ${unit} · RMSE ${num(st.rmse)} · r ${num(st.pearson)}`;
    $('compare-status').title=`相同 ${int(st.exact)}；排除 ${int(st.excluded)}；平均偏差 ${num(st.bias)}。同方向逐像素比较，不缩放、不翻转。`;
  }
}
async function layerUpdate(data,preferred) {
  Object.assign(app.ws,data);updateLayerList(preferred);
  await Promise.all([refreshMap(0),refreshMap(1)]);
  if(!app.maps[app.active])setActive(0);
  runStatus();
}
function lockJob(job) {
  app.job=job;const busy=Boolean(job);
  for(const id of ['open','settings','compare','clear-reference','reset','fit-fields','fit-point','export','empty-run'])
    $(id).disabled=busy;
  $('fit-map').hidden=busy||!app.ws.has_trace;$('cancel').hidden=!busy;$('progress').hidden=!busy;
  $('cancel').disabled=false;$('progress').value=0;
  if(!busy)runStatus();
}
function reportJob(job) {
  $('progress').value=job.done*100/job.total;
  $('run-note').className='run-note';
  $('run-note').textContent=`计算中 ${Math.floor(job.done*100/job.total)}% · ${int(job.done)}/${int(job.total)}`;
}
async function poll(job) {
  let result=job;
  reportJob(job);
  try {
    while(result.stage==='running') {
      await delay(230);
      result=await post('progress',{job:job.job});
      if(app.job?.job!==job.job)return;
      reportJob(result);
    }
    if(result.stage==='done') {
      const old=layerFor(1);
      const prefer=app.ws.fit?old:'tau_int';
      await layerUpdate(result,prefer);
      if(app.traceSource==='map')await getPoint();
      if(!result.fit.valid)say('没有像素通过检查。请查看状态码图并调整窗口、模型或计数阈值。',true);
      else if(result.fit.backend==='cpu'&&app.meta.cuda&&app.cfg.backend==='auto') say(result.fit.note,true);
    } else if(result.stage==='cancelled') say('已取消，保留此前完成的图层。');
    else say(result.error,true);
  } catch(e){error(e);}
  finally {lockJob(null);}
}
async function runMap() {
  if(app.job||!app.ws.has_trace||!readControls())return;
  lockJob({job:-1});
  try {
    const job=await post('run',{settings:app.cfg});
    lockJob(job);poll(job);
  } catch(e){lockJob(null);error(e);}
}
click('cancel',async()=>{
  if(!app.job)return;
  $('cancel').disabled=true;
  try {await post('cancel',{job:app.job.job});}
  catch(e){error(e);}
});
async function activate(workspace) {
  const request=++serial;
  clearTimeout(traceTimer);pointRequest++;
  Object.assign(app,{ws:workspace,trace:null,maps:[null,null],geo:[null,null],zoom:1,
    focus:null,styles:{},figures:{},histSettings:{},histResult:{},viewport:null,traceSource:'live',active:0,point:{x:Math.floor(workspace.width/2),y:Math.floor(workspace.height/2)}});
  const ws=workspace;
  histRequests={};
  document.body.classList.toggle('tiff-mode',!ws.has_trace);
  $('tiff-controls').hidden=ws.has_trace;
  $('toast').hidden=true;
  $('hint').textContent=ws.has_trace?'单击地图选点 · 拖动曲线设置区间':'单击地图读值 · 导出设置可指定标尺';
  $('l-title').textContent=ws.has_trace?'光强':ws.native[0].label;
  $('fit-point').hidden=!ws.has_trace;$('select-mode').hidden=!ws.has_trace;
  $('filename').textContent=ws.name;$('filename').title=ws.name;
  $('synthetic').hidden=!ws.meta.synthetic;
  $('dimensions').textContent=`${ws.width} × ${ws.height} · ${ws.has_trace?ws.channels.length+' ch':'TIFF'}`;
  $('about-file').classList.toggle('attention',!!ws.meta.warnings.length);
  $('about-file').title=ws.meta.warnings.length?ws.meta.warnings.join('\n'):'查看采集信息';
  options($('channel'),ws.channels.map((label,i)=>[i,label]),ws.channel);
  $('series-label').hidden=ws.meta.series_count===1;
  $('series').max=ws.meta.series_count;$('series').value=ws.meta.series+1;
  $('px').max=ws.width-1;$('py').max=ws.height-1;
  app.cfg={...(ws.running?.settings||ws.fit?.settings||ws.defaults)};
  delete app.cfg.dt_ns;
  if(!ws.running&&!ws.fit&&ws.meta.synthetic&&ws.channels.length===2)app.cfg.components=2;
  options($('rebin'),ws.resolutions.map(({res,rebin})=>[rebin,
    `${res} 道 · ${num(ws.dt*rebin*1000,5)} ps${rebin===1?'（原生）':' / ×'+rebin}`]),app.cfg.rebin);
  $('backend').options[0].textContent=app.meta.cuda?'自动 · CUDA 可用':'自动 · CPU';
  $('backend').options[2].disabled=!app.meta.cuda;
  $('backend').title=app.meta.cuda_note;
  app.select='point';seg('select-mode','point');
  updateLayerList('tau_int');if(ws.has_trace)applyControls();pointFields();lockJob(null);
  await Promise.all([refreshMap(0),refreshMap(1),getPoint()]);
  if(request!==serial)return;
  setActive(0);pointFields();runStatus();
  if(ws.meta.warnings.length)say(ws.meta.warnings.join('；'),true);
  if(ws.running) {lockJob(ws.running);poll(ws.running);}
  else if(ws.meta.synthetic&&!ws.fit&&ws.height*ws.width*ws.n<30e6)await runMap();
}
async function switchData(promise) {
  if(app.job||app.loading)return;
  dialog.close();block('正在打开本机数据…');
  try {await activate(await promise());}
  catch(e) {
    $('channel').value=app.ws.channel;$('series').value=app.ws.meta.series+1;
    say(e.message,true);
  } finally {block();}
}
function demo(index){return switchData(()=>post('demo',{index}));}
function openDialog() {
  if(app.job||app.loading)return;
  modal('打开数据',`<button class="file-target" id="choose"><i data-icon="folder"></i><b>选择本机文件</b><small>TDFlim（可附同名 SET）或单页数值 TIFF</small></button>
    <p class="hint" style="margin-top:10px">也可以直接将文件拖进工作台。数据留在本机，原件不会被修改。切换数据前请导出需要保留的分析结果。</p>
    <h3>试用原生格式示例</h3>
    ${menu('demo0','curve','螺旋光场 · 单通道','Helix  /  单指数 · 96 × 72')}
    ${menu('demo1','layers','晶粒镶嵌 · 双通道','Mosaic  /  双指数 · 80 × 64')}`);
  click('choose',()=>$('files').click());click('demo0',()=>demo(0));click('demo1',()=>demo(1));
}
function importFiles(files) {
  if(app.job||app.loading)return say('请先完成或取消当前计算。',true);
  const list=[...files];
  if(list.length===1&&/\.tiff?$/i.test(list[0].name))return importTiff(list[0]);
  const raw=list.filter(f=>/\.(iss-)?tdflim$/i.test(f.name));
  const sets=list.filter(f=>/\.set$/i.test(f.name));
  const bad=msg=>error(new Error(msg));
  if(raw.length!==1||sets.length>1||list.length!==raw.length+sets.length)
    return bad('请选一份原始 TDFlim（可附同名 SET），或一份单页数值 TIFF。');
  if(sets.length&&sets[0].name.slice(0,-4).toLowerCase()!==raw[0].name.replace(/\.(iss-)?tdflim$/i,'').toLowerCase())
    return bad('SET 与主文件名称不一致。请核对后重选，或单独打开主文件。');
  if(!raw[0].size||sets[0]?.size===0)return bad('文件为空，请检查文件是否完整。');
  if(raw[0].size>2**31||sets[0]?.size>8*2**20)return bad('主文件上限 2 GiB，SET 上限 8 MiB。大文件请用命令行路径直接打开。');
  switchData(()=>post('upload',{},{
    headers:{'X-PL-Name':encodeURIComponent(raw[0].name),'X-PL-Set-Length':String(sets[0]?.size||0)},
    body:new Blob([raw[0],...sets],{type:'application/octet-stream'}),
  }));
}
function importTiff(file) {
  if(file.size<=0||file.size>128*2**20)return say('请检查 TIFF 完整性；导入上限为 128 MiB。',true);
  modal('导入数值 TIFF',`<p class="import-name">${htmlEscape(file.name)}</p>
    <label>将数据解释为<select id="tiff-kind"><option value="generic">通用数值 · 不猜测单位</option><option value="intensity">光强 · Intensity (a.u.)</option><option value="lifetime">寿命 · Lifetime (ns)</option></select></label>
    <p class="hint">请选择与源文件一致的单位。静态 TIFF 不含 TRPL 曲线，不会改变源文件或伪造拟合数据。当前工作台会被替换；如有未保存结果，可取消后先导出。</p>
    <div class="d-action"><button class="button primary" id="tiff-open">打开数值图</button></div>`);
  click('tiff-open',()=>{const kind=$('tiff-kind').value;return switchData(()=>post('tiff',{},{
    headers:{'X-PL-Name':encodeURIComponent(file.name),'X-PL-Kind':kind},
    body:file,
  }));});
}
click('open',openDialog);
on('files','change',e=>{if(e.target.files.length)importFiles(e.target.files);e.target.value='';});
document.addEventListener('dragenter',e=>{
  if(!e.dataTransfer.types.includes('Files'))return;
  e.preventDefault();dropCount++;if(!dialog.open)$('drop').hidden=false;
});
document.addEventListener('dragover',e=>{e.preventDefault();});
document.addEventListener('dragleave',()=>{if(--dropCount<=0){dropCount=0;$('drop').hidden=true;}});
document.addEventListener('drop',e=>{e.preventDefault();dropCount=0;$('drop').hidden=true;importFiles(e.dataTransfer.files);});
for(const id of ['channel','series'])on(id,'change',()=>{
  const channel=+$('channel').value,series=$('series').valueAsNumber-1;
  switchData(()=>post('select',{channel,series}));
});
for(const id of ['rebin','radius','backend','min-counts','start','stop','iterations','tau-min','tau-max','background'])
  on(id,'change',paramsChanged);
group('components',paramsChanged);
group('units',value=>{app.units=value;windowLabels();});
group('yscale',value=>{app.yscale=value;drawDecay();});
group('trace-source',value=>{setTraceSource(value);getPoint();});
group('hist-source',value=>setActive(+value));
group('select-mode',value=>{
  app.select=value;
  if(value==='point'&&app.point.roi)move({x:app.point.x,y:app.point.y});
  $('hint').textContent=value==='point'?'单击地图选点 · 拖动曲线设置区间':'在图上拖动选区，分析区内曲线总和';
});
on('controls','submit',e=>{e.preventDefault();paramsChanged();});
click('reset',()=>{
  app.cfg={...app.ws.defaults};applyControls();paramsChanged();
});
click('peak',()=>{
  app.cfg.start=clamp(app.ws.peak+app.cfg.rebin,0,app.ws.n-1);
  app.cfg.stop=app.ws.defaults.stop;
  windowLabels();paramsChanged();
});
click('fit-point',()=>{if(readControls()){setTraceSource('live');getPoint();}});
click('fit-map',runMap);click('empty-run',runMap);
for(const id of ['px','py'])on(id,'change',()=>{
  const x=$('px').valueAsNumber,y=$('py').valueAsNumber;
  if(!$('px').checkValidity()||!$('py').checkValidity()||![x,y].every(Number.isInteger)){
    pointFields();return say('像素坐标需为图内的整数，从 0 开始。',true);
  }
  move({x,y},true);
});
on('layer','change',async()=>{
  try {await refreshMap(1);setActive(1);}
  catch(e){error(e);}
});
on('hist-bins','change',()=>{
  app.histBins=+$('hist-bins').value;Promise.all(app.maps.map(refreshHist)).catch(error);
});

// Map, ROI, curve inspector and synchronized zoom.
const tip=$('tooltip');
function showTip(e,text) {
  tip.textContent=text;tip.hidden=false;
  tip.style.left=clamp(e.clientX+14,6,window.innerWidth-tip.offsetWidth-8)+'px';
  tip.style.top=(e.clientY+tip.offsetHeight+22<window.innerHeight?e.clientY+14:e.clientY-tip.offsetHeight-14)+'px';
}
function hideTip(){tip.hidden=true;}
function zoom(level,focus=app.point) {
  app.zoom=clamp(level,1,8);app.focus={...focus};drawMaps();
}
click('fit-view',()=>zoom(1));click('zoom-out',()=>zoom(app.zoom/2));click('zoom-in',()=>zoom(app.zoom*2));
function region(a,b) {
  return [Math.min(a.x,b.x),Math.min(a.y,b.y),Math.max(a.x,b.x),Math.max(a.y,b.y)];
}
for(const slot of [0,1]) {
  const canvas=$('map'+slot);
  let origin=null;
  canvas.onpointerdown=e=>{
    if(e.button!==0||!app.maps[slot])return;
    const p=mapPoint(app.geo[slot],e.offsetX,e.offsetY);
    if(!p)return;
    setActive(slot);canvas.focus({preventScroll:true});
    if(app.ws.has_trace&&(app.select==='area'||e.shiftKey)) {
      origin=p;canvas.setPointerCapture(e.pointerId);
    } else {
      app.point=p;setTraceSource(slot===1&&requiresFit(layerFor(slot))?'map':'live');move(p,true);
    }
  };
  canvas.onpointermove=e=>{
    if(!app.maps[slot])return;
    const p=mapPoint(app.geo[slot],e.offsetX,e.offsetY,!!origin);
    if(!p)return hideTip();
    if(origin){
      const roi=region(origin,p);drawMaps(roi);
      return showTip(e,`${roi[2]-roi[0]+1} × ${roi[3]-roi[1]+1} px`);
    }
    const index=p.y*app.ws.width+p.x;
    const lines=[`X ${p.x}   Y ${p.y}`];
    for(const m of app.maps)if(m) {
      const v=m.data[index];
      const name=m.key==='status'?app.meta.statuses[v]:num(v,6)+' '+unitFor(m);
      lines.push(`${m.label}   ${name}${isStale(m.key)?'（上次）':''}`);
    }
    showTip(e,lines.join('\n'));
  };
  canvas.onpointerup=e=>{
    if(!origin)return;
    const p=mapPoint(app.geo[slot],e.offsetX,e.offsetY,true);
    if(!p){origin=null;return;}
    const roi=region(origin,p);
    origin=null;hideTip();canvas.releasePointerCapture(e.pointerId);
    move({x:Math.floor((roi[0]+roi[2])/2),y:Math.floor((roi[1]+roi[3])/2),roi},true);
  };
  canvas.onpointerleave=hideTip;
  canvas.onpointercancel=()=>{origin=null;hideTip();drawMaps();};
  canvas.addEventListener('wheel',e=>{
    const p=mapPoint(app.geo[slot],e.offsetX,e.offsetY);
    if(!p||e.ctrlKey)return;
    e.preventDefault();zoom(app.zoom*(e.deltaY>0?.5:2),p);
  },{passive:false});
}

let drag=null;
function gateBin(e) {
  const g=app.traceGeo;
  return clamp(Math.round((e.offsetX-g.l)/(g.r-g.l)*app.ws.n),0,app.ws.n);
}
function gatePreview(e) {
  const b=gateBin(e);
  if(drag.mode==='left')return [Math.min(b,drag.end-1),drag.end];
  if(drag.mode==='right')return [drag.start,Math.max(b,drag.start+1)];
  return [Math.min(b,drag.bin),Math.max(b,drag.bin)];
}
function stopDrag(){drag=null;drawDecay();hideTip();}
on('trace','pointerdown',e=>{
  if(!app.traceGeo||app.job||app.traceSource==='map'||e.button!==0)return;
  const {l,r,left,right}=app.traceGeo;
  if(e.offsetX<l-4||e.offsetX>r+4)return;
  let mode='draw';
  if(Math.abs(e.offsetX-left)<9)mode='left';
  else if(Math.abs(e.offsetX-right)<9)mode='right';
  drag={mode,bin:gateBin(e),start:app.cfg.start,end:app.cfg.stop};
  $('trace').setPointerCapture(e.pointerId);
});
on('trace','pointermove',e=>{
  const g=app.traceGeo;if(!g)return;
  const x=e.offsetX;
  if(drag) {
    const [a,b]=gatePreview(e);
    drawDecay([a,b]);
    showTip(e,`[${a}, ${b})   ${num(a*app.ws.dt)}–${num(b*app.ws.dt)} ns`);return;
  }
  $('trace').style.cursor=app.traceSource==='map'?'default':Math.min(Math.abs(x-g.left),Math.abs(x-g.right))<9?'ew-resize':'crosshair';
  if(x<g.l||x>g.r)return hideTip();
  const k=Math.min(app.ws.n-1,gateBin(e));
  const t=app.trace,c=t.settings;
  let label=`bin ${k}    ${num(k*app.ws.dt,5)} ns\n原生计数   ${int(t.raw[k])}`;
  if(k>=c.start&&k<c.stop) {
    const j=Math.floor((k-c.start)/c.rebin);
    label+=`\n合并观测   ${int(t.obs[j])}\n模型计数   ${num(t.model[j])}\n残差       ${num(t.residual[j])}`;
  }
  showTip(e,label);
});
on('trace','pointerup',e=>{
  if(!drag)return;
  const [start,stop]=gatePreview(e);
  $('trace').releasePointerCapture(e.pointerId);stopDrag();
  const required=2*app.cfg.components+1+(app.cfg.background==null?1:0);
  if(Math.ceil((stop-start)/app.cfg.rebin)<required)return say(`拟合区间至少需要 ${required} 个合并时间点。`,true);
  app.cfg.start=start;app.cfg.stop=stop;windowLabels();paramsChanged();
});
on('trace','pointercancel',stopDrag);on('trace','pointerleave',hideTip);
on('hist','pointermove',e=>{
  const g=app.histGeo,m=app.maps[app.active];
  if(!g||!m||e.offsetX<g.l||e.offsetX>=g.r)return hideTip();
  const hist=app.histResult[m.key]||m.histogram,i=Math.floor((e.offsetX-g.l)/g.unit);
  showTip(e,`${num(hist.edges[i],5)} – ${num(hist.edges[i+1],5)} ${hist.units??unitFor(m)}\n${int(hist.counts[i])} 像素 · 范围内 ${(100*hist.counts[i]/hist.n).toFixed(2)}%`);
});
on('hist','pointerleave',hideTip);
document.addEventListener('keydown',e=>{
  if(dialog.open||app.loading||!app.ws)return;
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='o'){e.preventDefault();openDialog();return;}
  if(e.ctrlKey&&e.key==='Enter'){e.preventDefault();runMap();return;}
  if(['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName))return;
  if(e.key==='Escape'){if(drag)stopDrag();else move({x:app.point.x,y:app.point.y});return;}
  const shifts={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0]};
  if(!shifts[e.key])return;
  e.preventDefault();const [dx,dy]=shifts[e.key];
  move({x:clamp(app.point.x+dx,0,app.ws.width-1),y:clamp(app.point.y+dy,0,app.ws.height-1)});
});

// Viewing changes are stored per layer. The fit always reads native counts.
function colors(slot) {
  const m=app.maps[slot];if(!m)return;
  setActive(slot);
  const key=m.key, cat=isCategory(key);
  let style={...m.view};
  const entries=Object.entries(app.meta.palettes);
  modal('色标 · '+m.label,`<div class="palette-grid">${entries.map(([id,p])=>
    `<button data-cmap="${id}"><span class="strip" style="background:${gradient(p.rgb)}"></span>${htmlEscape(p.label)}</button>`).join('')}</div>
    <div class="dual"><h3>显示范围</h3><span class="hint">${cat?'分类编码固定':htmlEscape(m.units)}</span></div>
    <div id="range-mode" class="seg"><button data-value="auto">自动</button><button data-value="full">全范围</button><button data-value="manual">自定义</button></div>
    <div class="row"><label>最小值<input type="number" step="any" id="vmin"></label><label>最大值<input type="number" step="any" id="vmax"></label></div>
    <div class="separator"></div>
    <label class="toggle"><input type="checkbox" id="normalize">整张数值表归一化到 0–1</label>
    <p class="hint" style="margin-top:9px">${cat?'分类图保留离散整数编码，不做归一化。':'自动色标一般取 1%–99% 分位，只改变显示。归一化按全图有限值的极值计算，会同时改变直方图和当前图层的 CSV / TIFF。原始数据保持不变。'}</p>
    <div class="d-action"><button class="text-btn" id="color-reset">恢复默认</button><button class="button primary" id="color-apply">应用色标</button></div>`);
  function mark() {
    for(const b of all('[data-cmap]'))b.classList.toggle('active',b.dataset.cmap===style.cmap);
    $('normalize').checked=style.normalized;
    seg('range-mode',style.mode);
    const manual=style.mode==='manual';
    const [lo,hi]=manual?[style.vmin,style.vmax]:autoRange({...m,histogram:m.raw_histogram||m.histogram,normalized:style.normalized},style.mode);
    $('vmin').value=lo;$('vmax').value=hi;
    $('vmin').disabled=$('vmax').disabled=!manual||cat;
    $('normalize').disabled=cat;
    for(const b of all('#range-mode button'))b.disabled=cat;
  }
  mark();
  for(const b of all('[data-cmap]'))b.onclick=()=>{
    style.cmap=b.dataset.cmap;
    for(const btn of all('[data-cmap]'))btn.classList.toggle('active',btn===b);
  };
  group('range-mode',mode=>{
    if(mode==='manual'){
      style.vmin=$('vmin').valueAsNumber;style.vmax=$('vmax').valueAsNumber;
    }
    style.mode=mode;mark();
  });
  on('normalize','change',()=>{
    style.normalized=$('normalize').checked;style.mode='auto';mark();
  });
  click('color-reset',()=>{style={cmap:m.palette,mode:'auto',normalized:false};mark();});
  click('color-apply',async()=>{
    if(style.mode==='manual'){
      style.vmin=$('vmin').valueAsNumber;style.vmax=$('vmax').valueAsNumber;
      if(!Number.isFinite(style.vmax-style.vmin)||style.vmax<=style.vmin)
        return error(new Error('请输入有限值，且最大值必须大于最小值。'));
    }
    const last=app.styles[key];app.styles[key]=style;
    try {await refreshMap(slot);dialog.close();}
    catch(e){app.styles[key]=last;error(e);}
  });
}
for(const b of all('.color-btn'))b.onclick=()=>colors(+b.dataset.slot);

function metadata() {
  const ws=app.ws, m=ws.meta;
  if(!ws.has_trace){
    const rows=[['文件',ws.name],['格式','单页单通道数值 TIFF'],
      ['原生位深',m.bit_depth+' bit · '+m.sample_format],
      ['图像尺寸',`${ws.width} × ${ws.height} 像素`],['解释单位',m.unit||'未指定'],
      ['有效像素',int(app.maps[0]?.histogram.n)],['标定',m.pixel_size_um?m.pixel_size_um.join(' × ')+' µm/px':'未提供可信像素标定']];
    modal('数值图信息',table(rows)+'<p class="hint">原生 Y 行、X 列，左上原点。可在图件设置里手工指定扫描尺寸或像素步长。不从 TIFF 打印 DPI 推断微米，不从结果图反推 TRPL。</p>');
    return;
  }
  const rows=[
    ['文件',ws.name],['格式','ISS TDFlim v'+m.file_version+(m.synthetic?' · 合成示例':'')],
    ['图像尺寸',`${ws.width} × ${ws.height} 像素`],
    ['像素步长',m.pixel_size_um?m.pixel_size_um.map(v=>num(v,6)).join(' × ')+' µm':'无标定，坐标为像素'],
    ['原始边界',m.bounds_um?m.bounds_um.map(v=>num(v,6)).join(', ')+' µm（左、上、右、下）':'—'],
    ['当前通道',ws.channels[ws.channel]+' / '+ws.channels.length+' 个通道'],
    ['时间序列',`${m.series+1} / ${m.series_count}`],
    ['总光子数',int(ws.total)],['ADC 道数',int(ws.n)],
    ['采样间隔',num(ws.dt*1000,8)+' ps'],['TAC 范围',num(m.tac_ns,9)+' ns'],
    ['全图峰位',`bin ${ws.peak} · ${num(ws.peak*ws.dt,5)} ns`],
    ['SET',Object.keys(m.set_parameters).length?'已读取数值设置':'未配对'],
    ['门限提示',m.active_bins?'['+m.active_bins.join(', ')+') · 计数与 SET 边界一致':'无'],
  ];
  modal('采集信息',`${table(rows)}
    ${m.warnings.map(s=>'<div class="note warn">'+htmlEscape(s)+'</div>').join('')}
    <p class="hint">数据顺序为 Y 行、X 列。选点索引从左上角 (0, 0) 开始，轴刻度由该像素按步长递增，不推断样品朝向。全图光强始终使用所有原生时间道。</p>
    ${m.acquisition?.rows.length?'<details><summary>采集布局、定时与 SET 对照<i data-icon="down"></i></summary>'+
      table(m.acquisition.rows.map(r=>[r.label,r.value,r.source]))+
      m.acquisition.warnings.map(s=>'<div class="note warn">'+htmlEscape(s)+'</div>').join('')+'</details>':''}
    ${Object.keys(m.set_parameters).length?'<details><summary>SET 数值字段<i data-icon="down"></i></summary>'+table(Object.entries(m.set_parameters),true)+'</details>':''}
    ${ws.fit?'<h3>全图拟合 · 结果统计</h3>'+table(Object.entries(ws.fit.counts).map(([k,v])=>[k+'  '+app.meta.statuses[k],int(v)+' 像素'])):''}`,true);
}
click('about-file',metadata);
click('details',()=>{
  const t=app.trace;if(!t)return;
  const v=t.values,cfg=t.settings;
  const rows=Array.from({length:cfg.components},(_,k)=>{
    const i=k+1;
    const fraction=cfg.components===1&&v.valid?1:v['fraction_'+i];
    const alpha=cfg.components===1&&v.valid?1:v['alpha_'+i];
    return [i,num(v['tau_'+i],6),num(v['tau_se_'+i]),num(v['amp_'+i],5),num(alpha),num(fraction)];
  });
  const info=[
    ['像素范围',`(${t.bounds[0]}, ${t.bounds[1]}) 至 (${t.bounds[2]}, ${t.bounds[3]})`],
    ['拟合窗口',`[${cfg.start}, ${cfg.stop}) bin，合并 ×${cfg.rebin}`],
    ['窗口内 / 全部光子',int(v.counts)+' / '+int(t.total)],
    ['振幅加权 τₐ',num(v.tau_amp,7)+' ns'],['强度加权 τᵢ',num(v.tau_int,7)+' ns'],
    ['合计背景 / 原生道',num(v.background,6)],['偏差 / 自由度',num(v.quality,6)],['BIC（相对）',num(v.bic,6)],
  ];
  modal(t.source==='map'?'整图拟合像素 · 原结果':'单点与选区拟合',`<p><span class="pill ${v.valid?'ok':'warm'}">${v.status} · ${htmlEscape(t.reason)}</span>　${htmlEscape(t.backend.toUpperCase())}</p>
    <table class="analytic"><thead><tr><th>分量</th><th>τ / ns</th><th>标准误</th><th>振幅</th><th>α</th><th>f</th></tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(n=>'<td>'+n+'</td>').join('')+'</tr>').join('')}</tbody></table>
    ${table(info,true)}
    <p class="hint">${t.source==='map'?'恢复自已完成的整图；采用该图当时的邻域与设置，不重新拟合。':'使用当前设置重新拟合。'} 分量按寿命从短到长排列。α 为首道振幅占比，f 为振幅 × 寿命的积分占比。标准误为局部 Fisher 估计，不等同于置信区间；若接近或大于 τ，该分量约束较弱。</p>
    <div class="note">采用指数尾拟合，不含仪器响应函数再卷积。有效状态表示通过数值筛查，不保证物理模型唯一，也不表示复现了厂商寿命。</div>
    <div class="d-action"><button id="detail-parameters" class="button">参数 CSV</button>
      <button id="detail-trace" class="button">曲线 CSV</button>
      <button id="detail-zip" class="button primary">曲线＋参数 ZIP</button></div>`,true);
  for(const [id,type] of [['detail-parameters','parameters'],['detail-trace','trace'],['detail-zip','trace_bundle']]){
    $(id).disabled=!!app.job;click(id,()=>download(type,0));
  }
});

function settings() {
  modal('工作台设置',`<h3>实验性分析</h3>
    <label class="toggle"><input id="experiment" type="checkbox" ${app.ws.experimental?'checked':''} ${app.ws.has_trace?'':'disabled'}>启用光子到达时间与相量图</label>
    <p class="hint" style="margin-top:10px">基于当前通道的原始计数，无需指数拟合。包括平均到达时间、标准差和采集窗一次谐波 G / S。未校正背景、IRF 或实际重复周期，不能直接解释为寿命。</p>
    <div class="separator"></div>
    <h3>计算环境</h3>
    ${table([['工作台','PL1 Process '+app.meta.version],['可用后端',app.meta.cuda?'CPU + CUDA':'CPU'],['GPU 自检',app.meta.cuda_note]])}
    <p class="hint">软件仅在本机的 127.0.0.1 运行。正常退出后，临时目录中的工作副本会清除。请先导出结果。</p>
    <div class="d-action"><button class="text-btn" id="quit">退出程序</button><div class="grow"></div><button class="button primary" id="apply-settings">应用设置</button></div>`);
  click('apply-settings',async()=>{
    const enabled=$('experiment').checked;
    if(!app.ws.has_trace||enabled===app.ws.experimental)return dialog.close();
    $('apply-settings').disabled=true;
    try {
      const data=await post('experimental',{enabled});
      await layerUpdate(data,enabled?'mean_arrival':'tau_int');
      dialog.close();if(enabled)setActive(1);
    }catch(e){error(e);$('apply-settings').disabled=false;}
  });
  click('quit',quitDialog);
}
click('settings',settings);click('settings-menu',settings);
function help(){
  modal('使用提示',`<h3>01　打开与选点</h3>
    <p>打开一份原始文件，可同时选择同名 SET。左图是当前通道全时间窗内的光子总数。点击地图或用方向键换点；按住 Shift 拖动框选，曲线会汇总选区内所有像素。选区不会裁剪全图拟合。</p>
    <h3>02　从衰减尾段开始</h3>
    <p>拖动曲线的两条边界或直接画出新区间。从峰后开始，避开上升沿、反射和相邻脉冲。T₁ 含起点，T₂ 不含终点，bin 从 0 起。Res 表示整段采样合并后的道数；合并只求和，不插值。对数显示略去零点，拟合仍使用零计数。</p>
    <h3>03　先看残差，再看图</h3>
    <p>先试单指数；残差 Δ 为观测减模型计数。点击曲线下方数值栏，查看分量、标准误及两种平均寿命。多指数并不自动更可靠。固定背景按每像素每原生道输入，边缘邻域按实际参与像素数相加。</p>
    <h3>04　全图与导出</h3>
    <p>点击拟合结果图的像素切换「整图」曲线。该曲线用已保存的参数重建，不会被当前设置覆盖；可同时导出参数表和逐道曲线。按 Ctrl + Enter 计算全图；点击右图标题切换寿命、背景、拟合质量或状态码图。方格纹代表无效值。两图独立设置色标，直方图在下方切换来源；数值表不因调色而裁剪。</p>
    <h3>05　数值 TIFF 和图件</h3>
    <p>静态 TIFF 可独立导入并分布统计，不含原始衰减。图件设置支持坐标、ROI 裁切、色标或单独色条、扫描尺寸校准和有/无标尺双份导出。高像素 SVG 仍可编辑文字与坐标，图像本体为无损嵌入；小图尽量使用原生矢量。</p>
    <div class="note">快捷键：Ctrl + O 打开文件；Shift + 拖动框选；Esc 清除选区；滚轮缩放；点击缩放百分比复位。点击顶部文件名查看采集元数据与失败状态统计。</div>`,true);
}
click('help',help);click('help-menu',help);

let referenceTarget='intensity';
click('compare',()=>{
  const choices=app.ws.metrics.filter(m=>!m.key.includes('__')&&!isCategory(m.key)&&!isStale(m.key));
  const preferred=layerFor(app.active);
  modal('逐像素对照',`<label>选择本次计算图层<select id="ref-target"></select></label>
    <p class="hint" style="margin-top:11px">请选择同通道、同尺寸、同方向与同单位的单通道数值 TIFF。以未归一化原值计算「分析值 − 参考值」，只统计双方均有效的像素，不做配准、翻转或拟合调参。</p>
    <div class="note">寿命比较前，请先确认参考软件的背景、时间门、空间合并和平均寿命定义。数值相近不等于采用了相同模型。</div>
    <div class="d-action"><button class="button primary" id="ref-choose">选择参考 TIFF</button></div>`);
  options($('ref-target'),choices.map(m=>[m.key,m.label+'  '+m.units]),
    choices.some(m=>m.key===preferred)?preferred:layerFor(0));
  click('ref-choose',()=>{referenceTarget=$('ref-target').value;$('ref-file').click();});
});
on('ref-file','change',async e=>{
  const file=e.target.files[0];if(!file)return;
  e.target.value='';
  try {
    const spec={epoch:app.ws.epoch,rev:app.ws.rev,key:referenceTarget};
    const data=await post('reference',{},{
      body:file,headers:{'X-PL-Spec':encodeURIComponent(JSON.stringify(spec))},
    });
    await layerUpdate(data,'delta__'+referenceTarget);
    dialog.close();setActive(1);
  } catch(exc){error(exc);}
});
click('clear-reference',async()=>{
  try {await layerUpdate(await post('clear-reference'),layerFor(1));}
  catch(e){error(e);}
});

function fileMenu() {
  modal('文件',`${menu('file-open','folder','打开数据','TDFlim / SET，或单页数值 TIFF')}
    ${menu('file-export','download','导出当前结果','图件、数值、直方图、曲线和完整分析包')}
    ${menu('file-about','info','当前文件信息','来源、像素单位、采集参数')}
    ${menu('file-exit','close','退出 PL1 Process','先保存有用结果；不修改原件')}`);
  click('file-open',openDialog);click('file-export',exportDialog);click('file-about',metadata);
  click('file-exit',quitDialog);
}
function quitDialog(){
  modal('结束本机分析？','<p>未导出的结果会丢失；原始文件和已下载文件不受影响。</p><div class="d-action"><button class="button" id="stay">返回</button><button class="button danger" id="exit">确认退出</button></div>');
  click('stay',()=>dialog.close());
  click('exit',async()=>{
    try {await post('quit');dialog.close();block('工作台已关闭，可以关闭此窗口。');}
    catch(e){error(e);}
  });
}
async function experimentMenu() {
  modal('实验性分析',`<p class="hint">时间域 FLIM 相量和 FFS 是两类分析。FFS 需要真实重复采样的光子序列，不能用每点一条微时间衰减来代替。</p>
    ${menu('exp-phasor','chart','FLIM 相量图 · 圈选回投','由 TDFlim 计算 G / S，圈选后在原图定位像素')}
    ${menu('exp-ffs','curve','FFS · 荧光波动','FCS / FCCS / PCH / 扫描 FCS / RICS / N&B')}
    ${menu('exp-moments','grid','快速查看到达统计','在设置中启用未校准的全窗到达时间和相量层')}`);
  $('exp-phasor').disabled=$('exp-moments').disabled=!app.ws.has_trace;
  click('exp-phasor',async()=>{
    try{
      const {openPhasor}=await import('./phasor.js');
      openPhasor({modal,post,workspace:app.ws});
    } catch(e){error(e);}
  });
  click('exp-ffs',async()=>{
    try{
      const {openFFS}=await import('./ffs.js');
      openFFS({modal,post});
    } catch(e){error(e);}
  });
  click('exp-moments',settings);
}
click('file-menu',fileMenu);click('experiment-menu',experimentMenu);
click('tiff-figure',()=>figureSetup(0));
click('tiff-colors',()=>colors(0));
click('tiff-hist',()=>histogramSetup());
for(const button of all('.figure-btn'))button.onclick=()=>figureSetup(+button.dataset.slot);

function cropInputs(prefix,w,h){
  return `<div class="range-grid">
    <label>X₀<input type="number" id="${prefix}-x0" step="1" min="0" max="${w-1}"></label>
    <label>X₁<input type="number" id="${prefix}-x1" step="1" min="0" max="${w-1}"></label>
    <label>Y₀<input type="number" id="${prefix}-y0" step="1" min="0" max="${h-1}"></label>
    <label>Y₁<input type="number" id="${prefix}-y1" step="1" min="0" max="${h-1}"></label>
  </div>`;
}
function putCrop(prefix,coords) {
  for(const [i,s] of ['x0','y0','x1','y1'].entries())$(prefix+'-'+s).value=coords[i];
}
function getCrop(prefix) {
  const els=['x0','y0','x1','y1'].map(s=>$(prefix+'-'+s));
  const vals=els.map(el=>el.valueAsNumber);
  if(els.some(e=>!e.checkValidity())||!vals.every(Number.isInteger)||vals[0]>vals[2]||vals[1]>vals[3])
    throw new Error('范围需为图内的整数坐标。起点不能大于终点。');
  return vals;
}
click('view-range',()=>{
  const ws=app.ws;
  const limits=[0,0,ws.width-1,ws.height-1];
  modal('地图显示范围',`<p class="hint">原生像素，从左上 (0, 0) 开始，含两端。只调整工作台地图的视窗，不裁剪原始数据，不改变直方图和全图拟合。</p>
    ${cropInputs('viewport',ws.width,ws.height)}
    <div class="d-action"><button class="text-btn" id="view-full">恢复全图</button><button class="button primary" id="view-apply">应用显示范围</button></div>`);
  putCrop('viewport',app.viewport||limits);
  click('view-full',()=>{app.viewport=null;zoom(1);dialog.close();});
  click('view-apply',()=>{
    try{app.viewport=getCrop('viewport');zoom(1);dialog.close();}catch(e){error(e);}
  });
});

function histogramSetup(){
  const slot=app.active,m=app.maps[slot];
  if(!m)return;
  const current=app.histSettings[m.key]||{};
  const h=app.histResult[m.key]||m.histogram;
  modal('直方图设置 · '+m.label,`<div class="row">
    <label>横轴单位<select id="hist-xmode"><option value="display">跟随地图</option><option value="original">原始数值</option><option value="normalized">整张图归一化到 0–1</option></select></label>
    <label>纵轴<select id="hist-ymode"><option value="count">像素数</option><option value="probability">概率 · 总和为 1</option><option value="density">概率密度 · 面积为 1</option></select></label>
    </div><div class="separator"></div>
    <label class="toggle"><input type="checkbox" id="hist-manual">限制横轴范围</label>
    <div class="row"><label>下限<input type="number" id="hist-xmin" step="any"></label><label>上限<input type="number" id="hist-xmax" step="any"></label></div>
    <label>纵轴上限<input type="number" id="hist-ymax" min="0" step="any" placeholder="自动 · 此项只改变显示"></label>
    <p class="hint" style="margin-top:10px">横轴范围只统计范围内的有效像素；图外数值不修改。概率以范围内像素为分母；密度另外除以各柱宽。色标范围与直方图坐标范围相互独立。</p>
    <div class="d-action"><button id="hist-reset" class="text-btn">恢复默认</button><button id="hist-apply" class="button primary">应用直方图</button></div>`);
  $('hist-xmode').value=current.xmode||'display';$('hist-ymode').value=current.ymode||'count';
  if(isCategory(m.key))$('hist-xmode').options[2].disabled=true;
  $('hist-manual').checked=!!current.range;$('hist-ymax').value=current.ymax??'';
  $('hist-xmin').value=current.range?.[0]??h.min??0;$('hist-xmax').value=current.range?.[1]??h.max??1;
  const sync=()=>{$('hist-xmin').disabled=$('hist-xmax').disabled=!$('hist-manual').checked;};
  on('hist-manual','change',sync);sync();
  on('hist-xmode','change',()=>{
    const norm=$('hist-xmode').value==='normalized'||($('hist-xmode').value==='display'&&m.normalized);
    const raw=m.raw_histogram||m.histogram;
    $('hist-xmin').value=norm?0:raw.min??0;$('hist-xmax').value=norm?1:raw.max??1;
  });
  async function apply(spec) {
    try{
      app.histSettings[m.key]=spec;$('hist-apply').disabled=true;
      await refreshHist(m);dialog.close();
    }catch(e){app.histSettings[m.key]=current;$('hist-apply').disabled=false;error(e);}
  }
  click('hist-reset',()=>apply({}));
  click('hist-apply',()=>{
    const range=$('hist-manual').checked?[$('hist-xmin').valueAsNumber,$('hist-xmax').valueAsNumber]:null;
    const ymax=$('hist-ymax').value===''?null:$('hist-ymax').valueAsNumber;
    if(range&&(!Number.isFinite(range[1]-range[0])||range[0]>=range[1]))
      return error(new Error('直方图上限须大于下限。'));
    if(ymax!==null&&(!Number.isFinite(ymax)||ymax<=0))
      return error(new Error('纵轴上限须为有限正数。'));
    return apply({xmode:$('hist-xmode').value,ymode:$('hist-ymode').value,range,ymax});
  });
}
click('hist-settings',histogramSetup);

function colorbarLabel(m){
  if(m.normalized||m.units==='1')return m.label+' (0–1)';
  if(['intensity','tiff_intensity'].includes(m.key))return 'Intensity (a.u.)';
  if(['tau_amp','tau_int','tiff_lifetime'].includes(m.key))return 'Lifetime (ns)';
  return m.title+(m.units?' ('+m.units+')':'');
}
function figureData(m,slot,format,opts={}) {
  const view={...m.view,...opts.view};
  const display=Object.fromEntries(app.maps.filter(Boolean).map(map=>[map.key,map.view]));
  return {...pointData(),key:m.key,view,bins:app.histBins,histogram:histSpec(m.key),
          format,display,figure:opts.figure};
}
let previewURL=null;
function figureSetup(slot){
  const m=app.maps[slot];
  if(!m)return;
  if(app.job)return say('请先完成或取消当前计算。');
  if(isStale(m.key))return say('当前拟合设置已改变，请重新计算后再导出地图。',true);
  setActive(slot);
  const ws=app.ws, last=app.figures[m.key]||{}, opts=last.figure||{}, lastView=last.view||m.view;
  const pitch=app.ws.meta.pixel_size_um;
  const canScale=Boolean(pitch);
  modal('图件设置 · '+m.label,`
    <div class="figure-editor">
    <section>
    <div class="row"><label>图题（可留空）<input maxlength="120" id="fig-title" placeholder="不加主标题"></label>
      <label>色条标题<input maxlength="120" id="fig-label" placeholder="留空不加标题"></label></div>
    <div class="row"><label>色板<select id="fig-cmap"></select></label>
      <label>PNG 分辨率<select id="fig-dpi"><option value="150">150 DPI</option><option value="300">300 DPI</option><option value="600">600 DPI</option></select></label></div>
    <div class="row"><label>色值下限<input type="number" id="fig-min" step="any"></label><label>色值上限<input type="number" id="fig-max" step="any"></label></div>
    <div class="figure-toggles"><label class="toggle"><input id="fig-axes" type="checkbox">坐标</label>
      <label class="toggle"><input id="fig-bar" type="checkbox">色条</label>
      <label class="toggle"><input id="fig-crop" type="checkbox">裁切显示</label></div>
    <div id="fig-crop-box" hidden>${cropInputs('fig',ws.width,ws.height)}
      <button id="fig-current" class="text-btn">使用当前地图视窗</button></div>
    <div class="separator"></div><h3>标尺</h3>
    <label>标定来源<select id="fig-cal"><option value="existing">采集文件标定（${canScale?'已知':'无'}）</option><option value="pitch">指定步长（µm/像素）</option><option value="scan">指定原图扫描尺寸（µm）</option></select></label>
    <div class="row" id="fig-cal-values" hidden><label id="fig-dx-label">X<input id="fig-dx" type="number" min="0" step="any"></label><label id="fig-dy-label">Y<input id="fig-dy" type="number" min="0" step="any"></label></div>
    <div class="row">
    <label>标尺长度 / µm<input type="number" id="fig-scale" step="any" min="0" placeholder="自动选取清晰长度"></label>
    <label>导出形态<select id="fig-mode"><option value="plain">仅地图 · 无标尺</option><option value="scaled">仅地图 · 带标尺</option><option value="pair">有/无标尺 · 双份 ZIP</option><option value="bar">单独色条</option></select></label>
    </div>
    </section><section class="figure-preview"><div class="eyebrow">FIGURE PROOF</div><img id="fig-proof" alt="预览输出图件" hidden><p id="fig-placeholder">点击预览，检查标题、色条、比例和标尺。设定只影响图件，不修改数值表。</p><button class="button" id="fig-show">更新预览</button></section></div>
    <p class="hint">图件使用当前地图的归一化状态，不改变原始像素。扫描尺寸指整幅原图边到边的长度；SVG 文字和标尺可编辑，复杂图像可能无损嵌入。</p>
    <div class="d-action"><button class="text-btn" id="fig-apply">保留图件设置</button><button class="button" id="fig-svg">导出 SVG</button><button class="button primary" id="fig-png">导出 PNG</button></div>`,true);
  $('fig-title').value=opts.title??'';$('fig-label').value=opts.colorbar_title??colorbarLabel(m);
  const pal=Object.entries(app.meta.palettes).map(([key,v])=>[key,v.label]);
  options($('fig-cmap'),pal,lastView.cmap);$('fig-dpi').value=opts.dpi||300;
  $('fig-min').value=lastView.vmin;$('fig-max').value=lastView.vmax;
  if(isCategory(m.key))$('fig-min').disabled=$('fig-max').disabled=true;
  $('fig-axes').checked=opts.axes??true;$('fig-bar').checked=opts.colorbar??true;
  $('fig-crop').checked=!!opts.crop;
  putCrop('fig',opts.crop||[0,0,ws.width-1,ws.height-1]);
  $('fig-cal').value=opts.calibration?.mode||'existing';
  $('fig-dx').value=opts.calibration?.values[0]??pitch?.[0]??'';
  $('fig-dy').value=opts.calibration?.values[1]??pitch?.[1]??'';
  $('fig-scale').value=opts.scale_um??'';
  $('fig-mode').value=last.type||'plain';
  const sync=()=>{
    $('fig-cal-values').hidden=$('fig-cal').value==='existing';
    $('fig-crop-box').hidden=!$('fig-crop').checked;
    const only=$('fig-mode').value==='bar';
    $('fig-axes').disabled=$('fig-bar').disabled=$('fig-crop').disabled=only;
  };
  for(const el of ['fig-cal','fig-crop','fig-mode'])on(el,'change',sync);
  sync();
  click('fig-current',()=>{
    const g=app.geo[slot];if(g)putCrop('fig',[g.sx,g.sy,g.sx+g.countX-1,g.sy+g.countY-1]);
  });
  const collect=()=>{
    const lo=$('fig-min').valueAsNumber,hi=$('fig-max').valueAsNumber;
    if(!Number.isFinite(hi-lo)||hi<=lo)throw new Error('色值上限必须大于下限。');
    const type=$('fig-mode').value,cal=$('fig-cal').value;
    const dx=$('fig-dx').valueAsNumber,dy=$('fig-dy').valueAsNumber;
    const sc=$('fig-scale').valueAsNumber,scaled=['pair','scaled'].includes(type);
    if(cal!=='existing'&&(!(dx>0)||!(dy>0)))throw new Error('请输入正的 X 和 Y 标定值。');
    if(scaled&&cal==='existing'&&!canScale)throw new Error('当前无采集标定，请先输入像素步长或扫描尺寸。');
    if(scaled&&$('fig-scale').value!==''&&!(sc>0))throw new Error('标尺长度须为正数。');
    return {type,view:{cmap:$('fig-cmap').value,vmin:lo,vmax:hi},figure:{
      title:$('fig-title').value,colorbar_title:$('fig-label').value,
      axes:$('fig-axes').checked,colorbar:$('fig-bar').checked,colorbar_only:type==='bar',
      crop:type!=='bar'&&$('fig-crop').checked?getCrop('fig'):null,
      dpi:+$('fig-dpi').value,calibration:cal==='existing'?null:{mode:cal,values:[dx,dy]},
      scale_bar:scaled,scale_um:Number.isFinite(sc)?sc:null,
    }};
  };
  async function output(ext,preview=false) {
    try{
      const saved=collect();app.figures[m.key]=saved;
      const options={...saved,figure:{...saved.figure,type:ext}};
      const format=!preview&&saved.type==='pair'?'figure_pair':ext;
      if(preview)options.figure.dpi=150;
      $('fig-show').disabled=$('fig-png').disabled=$('fig-svg').disabled=true;
      const result=await post('export',figureData(m,slot,format,options),null,preview?'blob':true);
      if(preview&&dialog.open&&$('fig-proof')){
        if(previewURL)URL.revokeObjectURL(previewURL);
        previewURL=URL.createObjectURL(result.blob);
        $('fig-proof').src=previewURL;$('fig-proof').hidden=false;$('fig-placeholder').hidden=true;
      }else if(!preview){dialog.close();say('已交给浏览器保存：'+result);}
    }catch(e){error(e);}
    finally{if($('fig-show'))$('fig-show').disabled=$('fig-png').disabled=$('fig-svg').disabled=false;}
  }
  click('fig-show',()=>output('png',true));
  click('fig-svg',()=>output('svg'));
  click('fig-png',()=>output('png'));
  click('fig-apply',()=>{try{app.figures[m.key]=collect();dialog.close();}catch(e){error(e);}});
}

async function download(format,slot) {
  const m=app.maps[slot];if(!m||app.job)return;
  const opts=app.figures[m.key]||{};
  let parsed={};
  if(['png','svg'].includes(format)){
    if(opts.type==='pair')parsed={...opts,figure:{...opts.figure,type:format}};
    else parsed=opts;
  }
  if(format.startsWith('hist_'))parsed={figure:{dpi:opts.figure?.dpi||300}};
  try {
    for(const b of all('#d-body .menu-btn'))b.disabled=true;
    const file=await post('export',figureData(m,slot,
      ['png','svg'].includes(format)&&opts.type==='pair'?'figure_pair':format,parsed),null,true);
    dialog.close();say('已交给浏览器保存：'+file);
  } catch(e){error(e);}
  finally {if(dialog.open&&$('ex-layer'))exportAvailability();}
}
function exportAvailability() {
  const slot=+$('ex-layer').value,m=app.maps[slot];
  const outdated=isStale(m.key);
  for(const name of ['csv','tif','png','svg','hist','hist_png','hist_svg','figure'])$('dl-'+name).disabled=outdated;
  for(const name of ['trace','parameters','trace_bundle'])$('dl-'+name).disabled=!app.ws.has_trace||!app.trace;
  $('dl-bundle').disabled=dirty()||(app.ws.has_trace&&!app.trace);
  $('export-tip').textContent=outdated?'当前拟合参数已改变。请重算全图，或单独导出原图像素曲线。'
    :m.normalized?'当前图层数值表使用全图归一化值；直方图按自己的设置。完整包含原始量纲。'
    :'CSV 和 TIFF 保存原值；图件和直方图各自采用当前设置。';
}
function exportDialog(){
  if(!app.maps[0]||app.job||!readControls())return;
  modal('导出结果',`<label>当前图层<select id="ex-layer"></select></label>
    <p id="export-tip" class="hint" style="margin-top:9px"></p>
    <div class="d-grid">${menu('dl-tif','picture','数值 TIFF','32 位浮点 / 原始网格')}
      ${menu('dl-csv','grid','矩阵 CSV','Y 行 × X 列')}
      ${menu('dl-figure','sliders','图件设置','标题、坐标、裁切、标尺和图件预览')}
      ${menu('dl-png','picture','地图 PNG','按当前图件设置')}
      ${menu('dl-svg','picture','地图 SVG','文字、坐标、标尺可编辑')}
      ${menu('dl-hist','chart','直方图 CSV','区间、计数、概率和密度')}
      ${menu('dl-hist_png','chart','直方图 PNG','按当前 X / Y 范围与归一化')}
      ${menu('dl-hist_svg','chart','直方图 SVG','可编辑坐标、色柱和标签')}</div>
    <div class="separator"></div>
    <div ${app.ws.has_trace?'':'hidden'}>${menu('dl-trace_bundle','layers','选点曲线＋参数 · ZIP','当前曲线来源：即时或整图原结果')}
    <div class="d-grid">${menu('dl-trace','curve','TRPL 曲线 · CSV','原生道及拟合分量')}
    ${menu('dl-parameters','grid','选点参数 · CSV','各分量、平均寿命及拟合设置')}</div></div>
    ${menu('dl-bundle','download','完整分析包 · ZIP','当前各图层原值、显示图、参数和校验清单')}
    <p class="hint" style="margin:12px 0 0">完整包包含已计算结果与对照 TIFF 的数值，不包含原始采集文件。</p>`,true);
  options($('ex-layer'),app.maps.map((m,i)=>[i,m]).filter(([,m])=>m).map(([i,m])=>
    [i,(i?'右图 · ':'左图 · ')+m.label+(m.normalized?'（已归一化）':'')]),app.active);
  exportAvailability();
  on('ex-layer','change',exportAvailability);
  click('dl-figure',()=>figureSetup(+$('ex-layer').value));
  for(const k of ['csv','tif','png','svg','hist','hist_png','hist_svg','trace','parameters','trace_bundle','bundle'])
    click('dl-'+k,()=>download(k,+$('ex-layer').value));
}
click('export',exportDialog);

async function init() {
  try {
    if(!nonce)throw new Error('请从 PL1 Process 启动窗口给出的本机地址进入。');
    app.meta=await post('startup');
    await activate(app.meta.workspace);
    block();
    setInterval(()=>{if(!app.loading)post('ping').catch(()=>{});},45000);
  } catch(e) {block(e.message);}
}
init();
