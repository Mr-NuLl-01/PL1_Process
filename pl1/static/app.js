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
  styles:{}, yscale:'log', histBins:64, frame:null, loading:false,
};
let serial=0, mapRequests=[0,0], pointRequest=0, traceTimer=0, toastTimer=0, dropCount=0;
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
  const link=document.createElement('a');
  link.href=URL.createObjectURL(await res.blob());link.download=name;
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
const layerFor=slot=>slot===0?'intensity':$('layer').value;
const labelFor=key=>app.ws.metrics.find(m=>m.key===key)?.label||key;
const unitFor=m=>m?.normalized?'0–1':m?.units||'';
const dirty=()=>Boolean(app.ws.fit && Object.keys(app.cfg).some(k=>app.cfg[k]!==app.ws.fit.settings[k]));
function requiresFit(key) {
  return !app.ws.native.some(m=>m.key===key)&&
    !['mean_arrival','arrival_std','phasor_g','phasor_s'].includes(key);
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
  app.histGeo=drawHistogram($('hist'),m);
  if(!m)return;
  const h=m.histogram;
  $('hist-stats').innerHTML=[
    ['均值',num(h.mean)],['中位',num(h.median)],['标准差',num(h.std)],
  ].map(([label,v])=>`<span>${label}<b>${v}</b></span>`).join('');
  $('hist-stats').title=`${m.label} ${unitFor(m)} · 有效 ${int(h.n)} / ${int(h.n_total)} · 最小 ${num(h.min)} · 最大 ${num(h.max)}`;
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
  $('zoom-out').disabled=app.zoom<=1;
  $('zoom-in').disabled=app.zoom>=8;
}
function drawDecay(window=null) {
  app.traceGeo=drawTrace($('trace'),app,window);
  const t=app.trace;
  if(!t)return;
  const v=t.values, n=t.settings.components;
  const desc=app.point.roi?'选区求和':app.radius?'邻域求和':'单点';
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
  const btn=all('.color-btn')[slot];
  if(!key) {
    app.maps[slot]=null;
    btn.disabled=true;
    if(slot===1) { $('empty-map').hidden=false; $('r-unit').textContent=''; }
    drawMaps();setActive(0);return;
  }
  const result=await post('image',{key,normalized:!!style.normalized,bins:app.histBins});
  if(request!==mapRequests[slot]||epoch!==app.ws.epoch||rev!==app.ws.rev)return;
  const map=decodeMap(result);applyStyle(map,style,app.meta.palettes);
  app.maps[slot]=map;
  btn.disabled=false;btn.querySelector('.swatch').style.background=gradient(map.lut);
  $(slot?'r-unit':'l-unit').textContent=unitFor(map);
  if(slot===1)$('empty-map').hidden=true;
  drawMaps();drawStats();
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
  if(!app.ws||app.loading||app.job)return;
  if(!readControls())return;
  schedulePoint();
}
function runStatus() {
  const run=app.ws.fit, el=$('run-note');
  if(app.job)return;
  const n=app.ws.height*app.ws.width;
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
function pointData(){return {point:app.point,settings:app.cfg};}
function pointFields() {
  $('px').value=app.point.x;$('py').value=app.point.y;
  const roi=app.point.roi;
  $('area-text').hidden=!roi;
  if(roi)$('area-text').textContent=`${roi[2]-roi[0]+1} × ${roi[3]-roi[1]+1} px`;
  $('fit-point').querySelector('span').textContent=roi?'拟合选区总和':'拟合单点';
}
async function getPoint() {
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
  const list=app.ws.metrics.filter(m=>m.key!=='intensity');
  const key=[preferred,'tau_int','mean_arrival',list[0]?.key].find(k=>list.some(m=>m.key===k));
  options($('layer'),list.length?list.map(m=>[m.key,m.label]):[['','寿命图']],key);
  $('layer').disabled=!list.length;
  $('hist-source').querySelector('[data-value="1"]').disabled=!list.length;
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
  $('fit-map').hidden=busy;$('cancel').hidden=!busy;$('progress').hidden=!busy;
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
      if(!result.fit.valid)say('没有像素通过检查。请查看状态码图并调整窗口、模型或计数阈值。',true);
      else if(result.fit.backend==='cpu'&&app.meta.cuda&&app.cfg.backend==='auto') say(result.fit.note,true);
    } else if(result.stage==='cancelled') say('已取消，保留此前完成的图层。');
    else say(result.error,true);
  } catch(e){error(e);}
  finally {lockJob(null);}
}
async function runMap() {
  if(app.job||!readControls())return;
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
    focus:null,styles:{},active:0,point:{x:Math.floor(workspace.width/2),y:Math.floor(workspace.height/2)}});
  const ws=workspace;
  $('filename').textContent=ws.name;$('filename').title=ws.name;
  $('synthetic').hidden=!ws.meta.synthetic;
  $('dimensions').textContent=`${ws.width} × ${ws.height} · ${ws.channels.length} ch`;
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
  updateLayerList('tau_int');applyControls();pointFields();lockJob(null);
  await Promise.all([refreshMap(0),refreshMap(1),getPoint()]);
  if(request!==serial)return;
  setActive(0);runStatus();
  if(ws.meta.warnings.length)say(ws.meta.warnings.join('；'),true);
  if(ws.running) {lockJob(ws.running);poll(ws.running);}
  else if(ws.meta.synthetic&&!ws.fit&&ws.height*ws.width*ws.n<30e6)await runMap();
}
async function switchData(promise) {
  if(app.job||app.loading)return;
  dialog.close();block('正在解析计数数据…');
  try {await activate(await promise());}
  catch(e) {
    $('channel').value=app.ws.channel;$('series').value=app.ws.meta.series+1;
    say(e.message,true);
  } finally {block();}
}
function demo(index){return switchData(()=>post('demo',{index}));}
function openDialog() {
  if(app.job||app.loading)return;
  modal('打开数据',`<button class="file-target" id="choose"><i data-icon="folder"></i><b>选择本机文件</b><small>.iss-tdflim 或 .tdflim，可同时选择同名 .set</small></button>
    <p class="hint" style="margin-top:10px">也可以直接将文件拖进工作台。数据留在本机，原件不会被修改。切换数据前请导出需要保留的分析结果。</p>
    <h3>试用原生格式示例</h3>
    ${menu('demo0','curve','螺旋光场 · 单通道','Helix  /  单指数 · 96 × 72')}
    ${menu('demo1','layers','晶粒镶嵌 · 双通道','Mosaic  /  双指数 · 80 × 64')}`);
  click('choose',()=>$('files').click());click('demo0',()=>demo(0));click('demo1',()=>demo(1));
}
function importFiles(files) {
  if(app.job||app.loading)return say('请先完成或取消当前计算。',true);
  const list=[...files];
  const raw=list.filter(f=>/\.(iss-)?tdflim$/i.test(f.name));
  const sets=list.filter(f=>/\.set$/i.test(f.name));
  const bad=msg=>error(new Error(msg));
  if(raw.length!==1||sets.length>1||list.length!==raw.length+sets.length)
    return bad('一次请选择一份 .iss-tdflim 或 .tdflim，并可附加其同名 .set。');
  if(sets.length&&sets[0].name.slice(0,-4).toLowerCase()!==raw[0].name.replace(/\.(iss-)?tdflim$/i,'').toLowerCase())
    return bad('SET 与主文件名称不一致。请核对后重选，或单独打开主文件。');
  if(!raw[0].size||sets[0]?.size===0)return bad('文件为空，请检查文件是否完整。');
  if(raw[0].size>2**31||sets[0]?.size>8*2**20)return bad('主文件上限 2 GiB，SET 上限 8 MiB。大文件请用命令行路径直接打开。');
  switchData(()=>post('upload',{},{
    headers:{'X-PL-Name':encodeURIComponent(raw[0].name),'X-PL-Set-Length':String(sets[0]?.size||0)},
    body:new Blob([raw[0],...sets],{type:'application/octet-stream'}),
  }));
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
click('fit-point',()=>{if(readControls())getPoint();});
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
  app.histBins=+$('hist-bins').value;Promise.all([refreshMap(0),refreshMap(1)]).catch(error);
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
    if(app.select==='area'||e.shiftKey) {
      origin=p;canvas.setPointerCapture(e.pointerId);
    } else move(p,true);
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
  if(!app.traceGeo||app.job||e.button!==0)return;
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
  $('trace').style.cursor=Math.min(Math.abs(x-g.left),Math.abs(x-g.right))<9?'ew-resize':'crosshair';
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
  const hist=m.histogram,i=Math.floor((e.offsetX-g.l)/g.unit);
  showTip(e,`${num(hist.edges[i],5)} – ${num(hist.edges[i+1],5)} ${unitFor(m)}\n${int(hist.counts[i])} 像素   ${(100*hist.counts[i]/hist.n).toFixed(2)}%`);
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
    ['SET',Object.keys(m.set_parameters).length?'已核对采集参数':'未配对'],
    ['门限提示',m.active_bins?'['+m.active_bins.join(', ')+') · 计数与 SET 边界一致':'无'],
  ];
  modal('采集信息',`${table(rows)}
    ${m.warnings.map(s=>'<div class="note warn">'+htmlEscape(s)+'</div>').join('')}
    <p class="hint">数据顺序为 Y 行、X 列。选点索引从左上角 (0, 0) 开始，轴刻度由该像素按步长递增，不推断样品朝向。全图光强始终使用所有原生时间道。</p>
    ${Object.keys(m.set_parameters).length?'<details><summary>SET 数值参数<i data-icon="down"></i></summary>'+table(Object.entries(m.set_parameters),true)+'</details>':''}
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
  modal('单点与选区拟合',`<p><span class="pill ${v.valid?'ok':'warm'}">${v.status} · ${htmlEscape(t.reason)}</span>　${htmlEscape(t.backend.toUpperCase())}</p>
    <table class="analytic"><thead><tr><th>分量</th><th>τ / ns</th><th>标准误</th><th>振幅</th><th>α</th><th>f</th></tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(n=>'<td>'+n+'</td>').join('')+'</tr>').join('')}</tbody></table>
    ${table(info,true)}
    <p class="hint">分量按寿命从短到长排列。α 为首道振幅占比，f 为振幅 × 寿命的积分占比。标准误为局部 Fisher 估计，不等同于置信区间；若接近或大于 τ，该分量约束较弱。</p>
    <div class="note">采用指数尾拟合，不含仪器响应函数再卷积。有效状态表示通过数值筛查，不保证物理模型唯一，也不表示复现了厂商寿命。</div>
    <div class="d-action"><button id="detail-trace" class="button primary">导出 TRPL 与残差 CSV</button></div>`,true);
  $('detail-trace').disabled=!!app.job;
  click('detail-trace',()=>download('trace',0));
});

function settings() {
  modal('工作台设置',`<h3>实验性分析</h3>
    <label class="toggle"><input id="experiment" type="checkbox" ${app.ws.experimental?'checked':''}>启用光子到达时间与相量图</label>
    <p class="hint" style="margin-top:10px">基于当前通道的原始计数，无需指数拟合。包括平均到达时间、标准差和采集窗一次谐波 G / S。未校正背景、IRF 或实际重复周期，不能直接解释为寿命。</p>
    <div class="separator"></div>
    <h3>计算环境</h3>
    ${table([['工作台','PL1 Process '+app.meta.version],['可用后端',app.meta.cuda?'CPU + CUDA':'CPU'],['GPU 自检',app.meta.cuda_note]])}
    <p class="hint">软件仅在本机的 127.0.0.1 运行。正常退出后，临时目录中的工作副本会清除。请先导出结果。</p>
    <div class="d-action"><button class="text-btn" id="quit">退出程序</button><div class="grow"></div><button class="button primary" id="apply-settings">应用设置</button></div>`);
  click('apply-settings',async()=>{
    const enabled=$('experiment').checked;
    if(enabled===app.ws.experimental)return dialog.close();
    $('apply-settings').disabled=true;
    try {
      const data=await post('experimental',{enabled});
      await layerUpdate(data,enabled?'mean_arrival':'tau_int');
      dialog.close();if(enabled)setActive(1);
    }catch(e){error(e);$('apply-settings').disabled=false;}
  });
  click('quit',()=>{
    modal('结束本机分析？','<p>未导出的结果会丢失；原始文件和已下载文件不受影响。</p><div class="d-action"><button class="button" id="stay">返回</button><button class="button danger" id="exit">确认退出</button></div>');
    click('stay',()=>dialog.close());
    click('exit',async()=>{
      try {await post('quit');dialog.close();block('工作台已关闭，可以关闭此窗口。');}
      catch(e){error(e);}
    });
  });
}
click('settings',settings);
click('help',()=>{
  modal('使用提示',`<h3>01　打开与选点</h3>
    <p>打开一份原始文件，可同时选择同名 SET。左图是当前通道全时间窗内的光子总数。点击地图或用方向键换点；按住 Shift 拖动框选，曲线会汇总选区内所有像素。选区不会裁剪全图拟合。</p>
    <h3>02　从衰减尾段开始</h3>
    <p>拖动曲线的两条边界或直接画出新区间。从峰后开始，避开上升沿、反射和相邻脉冲。T₁ 含起点，T₂ 不含终点，bin 从 0 起。Res 表示整段采样合并后的道数；合并只求和，不插值。对数显示略去零点，拟合仍使用零计数。</p>
    <h3>03　先看残差，再看图</h3>
    <p>先试单指数；残差 Δ 为观测减模型计数。点击曲线下方数值栏，查看分量、标准误及两种平均寿命。多指数并不自动更可靠。固定背景按每像素每原生道输入，边缘邻域按实际参与像素数相加。</p>
    <h3>04　全图与导出</h3>
    <p>按 Ctrl + Enter 计算全图；点击右图标题切换寿命、背景、拟合质量或状态码图。方格纹代表无效值。两图独立设置色标，直方图在下方切换来源；数值表不因调色而裁剪。</p>
    <div class="note">快捷键：Ctrl + O 打开文件；Shift + 拖动框选；Esc 清除选区；滚轮缩放；点击缩放百分比复位。点击顶部文件名查看采集元数据与失败状态统计。</div>`,true);
});

let referenceTarget='intensity';
click('compare',()=>{
  const choices=app.ws.metrics.filter(m=>!m.key.includes('__')&&!isCategory(m.key)&&!isStale(m.key));
  const preferred=layerFor(app.active);
  modal('逐像素对照',`<label>选择本次计算图层<select id="ref-target"></select></label>
    <p class="hint" style="margin-top:11px">请选择同通道、同尺寸、同方向与同单位的单通道数值 TIFF。以未归一化原值计算「分析值 − 参考值」，只统计双方均有效的像素，不做配准、翻转或拟合调参。</p>
    <div class="note">寿命比较前，请先确认参考软件的背景、时间门、空间合并和平均寿命定义。数值相近不等于采用了相同模型。</div>
    <div class="d-action"><button class="button primary" id="ref-choose">选择参考 TIFF</button></div>`);
  options($('ref-target'),choices.map(m=>[m.key,m.label+'  '+m.units]),
    choices.some(m=>m.key===preferred)?preferred:'intensity');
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

async function download(format,slot) {
  const m=app.maps[slot];if(!m)return;
  const display=Object.fromEntries(app.maps.filter(Boolean).map(map=>[map.key,map.view]));
  try {
    for(const b of all('#d-body .menu-btn'))b.disabled=true;
    const file=await post('export',{...pointData(),key:m.key,view:m.view,bins:app.histBins,
      format,display},null,true);
    dialog.close();say('已交给浏览器保存：'+file);
  } catch(e){error(e);}
  finally {if(dialog.open&&$('ex-layer'))exportAvailability();}
}
function exportAvailability() {
  const slot=+$('ex-layer').value,m=app.maps[slot];
  const outdated=isStale(m.key);
  for(const name of ['csv','tif','png','hist'])$('dl-'+name).disabled=outdated;
  $('dl-trace').disabled=!app.trace;
  $('dl-bundle').disabled=dirty()||!app.trace;
  $('export-tip').textContent=outdated?'当前拟合参数已改变。请先重新计算全图。'
    :m.normalized?'当前图层的 CSV、TIFF 和直方图使用全表归一化值。完整包保留原始量纲。'
    :'CSV 和 TIFF 保存原始数值。PNG 使用当前色标，保存整幅地图，不含选点标记。';
}
function exportDialog(){
  if(!app.maps[0]||app.job||!readControls())return;
  modal('导出结果',`<label>当前图层<select id="ex-layer"></select></label>
    <p id="export-tip" class="hint" style="margin-top:9px"></p>
    <div class="d-grid">${menu('dl-tif','picture','数值 TIFF','32 位浮点 / 原始网格')}
      ${menu('dl-csv','grid','矩阵 CSV','Y 行 × X 列')}
      ${menu('dl-png','picture','图像 PNG','带坐标、色标与单位')}
      ${menu('dl-hist','chart','直方图 CSV','区间边界和像素数')}</div>
    <div class="separator"></div>
    ${menu('dl-trace','curve','TRPL 曲线 · CSV','原生计数、合并时间点、拟合曲线与残差')}
    ${menu('dl-bundle','layers','完整分析包 · ZIP','当前通道各图层原值、显示图、选点、参数和校验清单')}
    <p class="hint" style="margin:12px 0 0">完整包仅收录已计算的图层和当前选点，不包含原始数据文件。含已载入的参考图数值及差值。切换数据或通道前请保存需要的结果。</p>`);
  options($('ex-layer'),app.maps.map((m,i)=>[i,m]).filter(([,m])=>m).map(([i,m])=>
    [i,(i?'右图 · ':'左图 · ')+m.label+(m.normalized?'（已归一化）':'')]),app.active);
  exportAvailability();
  on('ex-layer','change',exportAvailability);
  for(const k of ['csv','tif','png','hist','trace','bundle'])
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
