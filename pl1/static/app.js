import {
  applyStyle, autoRange, clamp, decodeMap, drawHistogram, drawMap, drawTrace,
  candidateOf, gradient, hasModel, int, isCategory, mapPoint, num,
} from './plots.js';
import {openText} from './textdata.js';
import {openProtocol, nominalStart, independentGate} from './protocol.js';
import {candidateSummary,componentIssue,cudaHint,evaluationOnly,parameterEditor,resizeStarts,sameSetting} from './workbench.js';
import {engineName,issIssues,configureEngine,alignEngine,compareEngines,issDetails} from './engines.js';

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
  maps:[null,null], geo:[null,null], active:0, radius:0, select:'point', units:'ns',
  styles:{}, yscale:'log', histBins:64, frame:null, loading:false, viewport:null,
  traceSource:'live', histSettings:{}, histResult:{}, figures:{},markPoor:false,badColor:'#ff2d87',
};
let serial=0, mapRequests=[0,0], histRequests={}, pointRequest=0, traceTimer=0, toastTimer=0, dropCount=0;
const dialog=$('dialog');
const parameters=parameterEditor({app,num,changed:paramsChanged,say,redraw});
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
  try {res=await fetch('/api/'+action,{method:'POST',headers,body,cache:'no-store',
    keepalive:action==='dual'&&data.action==='cancel'});}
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
const unitFor=m=>m?.normalized?'0–1':['reliability','converged'].includes(m?.key)?'':m?.units||'';
const statusKey=key=>['status','requested_status','status_1','status_2'].includes(key);
const reliabilityNames=['无数值返回','需复核','未触发警告'];
const warningNames=['相对标准误 ≥ 50% 或信息矩阵非有限','自由背景与慢 τ 的相关系数绝对值 ≥ 0.95',
  '近优初值解的寿命分歧 ≥ ln(1.25)','前两阶 BIC 差 < 2','慢 τ 超过拟合窗宽','无第二个有效阶数供 BIC 比较'];
function warnings(code){
  return warningNames.filter((_,j)=>code&(1<<j)).join('、');
}
function mapValue(m,v,digits){
  if(!Number.isFinite(v))return '—';
  if(statusKey(m.key))return app.meta.statuses[v];
  if(m.key==='reliability')return reliabilityNames[v];
  if(m.key==='converged')return v?'已收敛':'未收敛';
  if(m.key==='evaluation_only')return v?'固定模型评估':'拟合或未求解';
  if(m.key==='candidate_mask')return v?'有候选':'无候选';
  if(m.key==='candidate_included')return v?'已纳入':'未纳入';
  if(m.key==='last_iteration_mask')return v?'未收敛·末次迭代':'非未收敛末次迭代';
  return num(v,digits);
}
const orderName=k=>['未通过','单指数','双指数','三指数'][k]||'—';
function orderAt(m,index){
  if(!m.order_bits||m.candidate_mask?.[index])return null;
  const code=m.order_bits[index], k=code&3, reason=code>>2;
  if(k>=m.order_index&&m.key!=='used_components')return null;
  const detail=reason?app.meta.statuses[reason]:'BIC 更偏向低阶';
  if(!k)return {label:'拟合未通过',note:detail};
  const label=m.key==='used_components'?orderName(k):'未选 · '+orderName(k);
  return {label,note:k<m.order_index?orderName(m.order_index)+'：'+detail:'采用'+orderName(k)};
}
const gateNames=Object.fromEntries([...$('gate-mode').options].map(o=>[o.value,o.text]));
const dirty=()=>Boolean(app.ws.fit && (app.invalidSettings ||
  Object.keys(app.cfg).some(k=>!sameSetting(app.cfg[k],app.ws.fit.settings[k]))));
function requiresFit(key) {
  return app.ws.fit?.metrics?.includes(key?.split('__').at(-1)) || false;
}
function isStale(key){return dirty()&&requiresFit(key);}
function candidateTag(m,index){
  if(!requiresFit(m.key)||!m.candidate_mask?.[index])return '';
  const name=m.last_iteration_mask?.[index]?'未收敛·末次迭代':'候选';
  // Status, standard errors, photon counts and accepted order do not use
  // the candidate estimates, even when they share the same spatial mask.
  const estimate=/^(tau_(amp|int)|background|quality|wls_reduced|(tau|amp|alpha|fraction|window_fraction)_[123])$/.test(m.key);
  return name+(estimate?(m.include_candidates?' · 纳入':' · 排除'):'');
}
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
  const labels=m.key==='reliability'?reliabilityNames:m.key==='converged'?['未收敛','已收敛']:null;
  const stats=labels?labels.map((name,i)=>[name,int(m.classCounts[i])]):[
    ['均值',num(h.mean)],['中位',num(h.median)],['标准差',num(h.std)],['分布',extra],
  ];
  $('hist-stats').innerHTML=(labels?[['全图','px'],...stats]:stats).map(([label,v])=>`<span>${label}<b>${v}</b></span>`).join('');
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
    const order=orderAt(m,idx);
    const textValue=order?order.label:mapValue(m,value,5);
    const stale=isStale(m.key);
    const countText=m.omitted?`浅黄未选 ${int(m.omitted)} · 无效 ${int(m.histogram.n_invalid-m.omitted)}`:
      m.histogram.n_invalid?`本层缺值 ${int(m.histogram.n_invalid)}`:`${int(m.histogram.n)} 像素`;
    const selected=box||app.point.roi;
    if(selected){
      const [x0,y0,x1,y1]=selected;
      foot.innerHTML=`<span class="roi-coords">${box?'正在框选':'选区'} · <b>X ${x0}–${x1}　Y ${y0}–${y1}</b></span><span>${int((x1-x0+1)*(y1-y0+1))} px</span>`;
      foot.title='端点均计入。曲线为空间求和，拟合全图不受此框选限制。';return;
    }
    const candidate=candidateTag(m,idx);
    const tag=candidate||'选点';
    foot.innerHTML=`<span class="${candidate?'candidate-tag':''}">${tag} <b>${htmlEscape(textValue)}</b> ${order?'':htmlEscape(units)}</span>
      <span class="${stale?'alert':''}">${stale?'参数已改，请重算':countText+' · 轴 '+xy}</span>`;
    foot.title=`显示范围 ${num(m.view.vmin)} – ${num(m.view.vmax)}；色标外 ${int(m.clipped)} 像素，原值未裁剪；网格坐标从左上首像素起算。`;
    if(m.omitted)foot.title='浅黄：有有效低阶结果，但未采用这一分量。格纹：没有返回值。数值导出均为空值，请对照实际阶数和状态图。'+foot.title;
    if(order)foot.title=order.note+'。'+foot.title;
    all('.map-panel')[slot].classList.toggle('stale',stale);
  });
  $('fit-view').textContent=(100*app.zoom)+'%';
  $('view-range').classList.toggle('attention',Boolean(app.viewport));
  $('zoom-out').disabled=app.zoom<=1;
  $('zoom-in').disabled=app.zoom>=8;
}
const residualLabels={raw:'原始差',pearson:'Pearson',deviance:'偏差',device:'设备对照'};
const displayUnit=g=>g.rate?'计数/原生道':g.native?'计数/道':'计数/组';
function peakSummary(t){
  if(!t)return '';
  const q=t.gate_check;
  const tied=(i,a)=>i==null?'—':a?.length>1?i+' 等 '+a.length+' 道':i;
  const group=q.group_peak==null?'—':`[${q.group_peak}, ${q.group_stop})`;
  return `原生 ${tied(q.raw_peaks?.[0],q.raw_peaks)} · 最高组 ${group}\n支持 ${q.pulse_peak??'—'} · 参考 ${q.reference_peak??'—'} · T₁ ${q.start??'—'}`;
}
function supportText(t){
  if(!t)return '';
  const [x0,y0,x1,y1]=t.bounds,w=x1-x0+1,h=y1-y0+1;
  const clipped=!app.point.roi&&(w*h<(2*t.settings.radius+1)**2);
  const mode=t.source==='map'?'回放':app.point.roi?'选区':'即时';
  return `${mode} · ${w} × ${h} = ${w*h} px${clipped?' · 边缘裁切':''}　X ${x0}–${x1}，Y ${y0}–${y1}`;
}
function syncBackground(){
  const shown=app.traceView?.showBackground!==false;
  for(const el of all('.trace-b input'))el.checked=shown;
  for(const canvas of [$('trace'),$('trace-detail')])if(canvas){
    canvas.setAttribute('aria-label','衰减曲线与残差，蓝线左右调区间，'+
      (shown?'绿线上下调背景，':'背景线已隐藏，')+'Δ 零线调残差图高度');
  }
}
function toggleBackground(e){
  if(drag)stopDrag();
  app.traceView.showBackground=e.target.checked;
  drawDecay();
}
on('show-background','change',toggleBackground);
function drawDecay(window=null) {
  syncBackground();
  parameters.render(app.trace);
  app.traceGeo=drawTrace($('trace'),app,window);
  updateTraceTools();inspector?.render();
  const t=app.trace,block=app.traceGeo?.block||1;
  $('trace-expand').disabled=!app.traceGeo;
  $('trace-expand').dataset.compact=block>1?'均值 · 放大':'放大';
  const g=app.traceGeo;
  $('trace-count-unit').textContent=g?(g.unit>1?'×'+g.unit+' ':'')+displayUnit(g):'计数';
  $('trace-density').textContent=(block>1?'点＋均值 · ':'')+'放大';
  $('trace-expand').title=(block>1?'保留各组原值，深色短线为组均值。':'')+
    (app.traceSource==='map'?'只读放大整图原曲线。':'放大读原生道。可拖动蓝线调区间、绿线调背景，松开重拟合。');
  $('peak-summary').textContent=peakSummary(t);
  $('trace-support').textContent=supportText(t);
  $('peak-summary').title=t?'单位为原生道。点击曲线下方的拟合结果查看所有并列峰。':'';
  if(!t){$('trace-desc').textContent='TRPL';return;}
  const v=t.values, candidate=candidateOf(t), n=candidate?.components||v.used_components||t.settings.components;
  const desc=t.source==='map'?'整图原结果'+(t.settings.radius?' · 邻域':''):
    app.point.roi?'选区求和':t.settings.radius?'邻域求和':'单点';
  const compare=t.settings.model_choice==='bic'&&t.settings.components>1;
  const projected=t.settings.export_axis,weighted=t.settings.loss==='measured_wls';
  $('trace-desc').textContent=desc+' · '+int(t.total);
  $('trace-desc').title=compare?'同窗择优 · 最多 '+t.settings.components+' 阶；未选中的分量留空。':'当前空间范围内的总光子数。';
  let text;
  if(candidate){
    text=`<span class="candidate-tag" title="${htmlEscape(candidateSummary(t))}">${candidate.status===4?'触界':'退化'}候选 · ${candidate.status}${candidate.last_iteration?' · 未收敛·末次迭代':''}</span>`+
      `<span class="fit-tau">τᵢ <b>${num(v.tau_int)} ns</b></span><span class="minor">τₐ <b>${num(v.tau_amp)} ns</b></span>`+
      `<span class="bg-result">背景/道 <b>${num(v.background)}</b></span>`;
  }else if(v.valid) {
    const tau=projected?'外推 τ':n===1?'τ':'τᵢ';
    text=(compare?`<span class="chosen-order" title="采用阶数 / 请求上限，可在实验性功能的扩展诊断中比较 BIC">选 ${n}/${t.settings.components} 阶</span>`:'')
      +`<span class="fit-tau">${tau}<b>${num(projected?v.tau_export_int:v.tau_int)} ns</b></span>`;
    if(projected)text+=`<span title="原生门起点强度加权寿命">τᵢ <b>${num(v.tau_int)} ns</b></span>`;
    else if(n===1)text+=t.settings.tau_fix?.[0]?'<span>τ 已固定</span>':`<span>标准误 <b>${num(v.tau_se_1,3)}</b></span>`;
    else text+=`<span>τₐ <b>${num(v.tau_amp)} ns</b></span>`;
    text+=`<span class="minor">${weighted?'WLS':'D'}/ν <b>${num(weighted?v.wls_reduced:v.quality,3)}</b></span><span class="bg-result" title="当前空间求和范围内，每原生时间道的期望背景计数">背景/道 <b>${num(v.background,4)}</b></span>`;
    const check=t.background_check;
    text+=`<span class="minor quiet" title="拟合窗口内的原生零计数道">零道 <b>${int(check.zero_bins)}/${t.settings.stop-t.settings.start}</b></span>`;
    if(t.settings.engine==='native'&&!v.converged&&!v.evaluation_only)
      text+='<span class="bad">未收敛 · 保留末次值</span>';
    if(v.reliability===1)text+=`<span class="bad" title="${htmlEscape(warnings(v.warning_flags))}">需复核</span>`;
    else if(Array.from({length:n},(_,i)=>i+1).some(i=>v['tau_se_'+i]>=.5*v['tau_'+i]))
      text+='<span class="bad" title="至少一个寿命分量的标准误不小于该寿命的一半">弱约束</span>';
  } else text=`<span class="bad">无解 · ${v.status} · ${htmlEscape(t.reason)}</span><span>查看拟合详情</span>`;
  if(t.background_check.pooled_reference?.drift)text+='<span class="bad">全图暗窗有趋势</span>';
  if(t.gate_check.before_peak)text+='<span class="bad">起点早于局部峰</span>';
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
  if(key==='reliability'||key==='converged'){
    map.classCounts=[0,0,0];
    for(const v of map.data)if(Number.isInteger(v)&&v>=0&&v<=2)map.classCounts[v]++;
  }
  app.maps[slot]=map;
  btn.disabled=false;fig.disabled=false;btn.querySelector('.swatch').style.background=gradient(map.lut);
  $(slot?'r-unit':'l-unit').textContent=unitFor(map);
  if(slot===1)$('empty-map').hidden=true;
  drawMaps();drawStats();
  await refreshHist(map);
}

function nsValue(bin){
  return Number((bin*app.ws.dt).toPrecision(14));
}
function inputBin(id){
  const value=$(id).valueAsNumber/(app.units==='ns'?app.ws.dt:1);
  return Math.round(value+Number.EPSILON*Math.abs(value)*2);
}
function stepLabel(rebin){
  const ns=app.ws.dt*rebin;
  return ns<1?num(ns*1000,7)+' ps':num(ns,7)+' ns';
}
function showResolution(rebin){
  const other=app.ws.n===1024&&![1,2,4,8].includes(rebin);
  $('time-step').textContent=(other?app.ws.n/rebin+' 道 · ':'')+stepLabel(rebin);
  $('rebin').title='所有支持的分组 · '+app.ws.n/rebin+' 道，'+stepLabel(rebin);
  seg('common-res',rebin);
}
function displayWindow(a,b,write=true){
  const bin=app.units==='bin';
  for(const k of ['start','stop']) {
    const el=$(k);
    const [lo,hi]=app.ws.meta.active_bins||[0,app.ws.n];
    el.min=bin?lo:nsValue(lo);
    el.max=bin?hi:nsValue(hi);
    const native=k==='start'?a:b;
    el.step=bin?'1':'any';
    if(write)el.value=bin?native:nsValue(native);
    el.title=`${nsValue(native)} ns · 第 ${native} 道${k==='start'?'（含）':'（不含）'}`;
  }
  $('window-caption').textContent=bin
    ? `${num(a*app.ws.dt,5)}–${num(b*app.ws.dt,5)} ns`
    : `[${a}, ${b}) bin`;
}
function windowLabels() {
  const cfg=app.cfg,t=app.trace;
  if(document.activeElement?.dataset.gateEditing)return;
  const matches=t&&t.settings.gate_mode===cfg.gate_mode&&(t.source!=='map'||!dirty());
  const a=cfg.gate_mode!=='manual'&&matches?t.settings.start:cfg.start;
  displayWindow(a,cfg.stop);
  $('gate-policy').textContent=cfg.gate_mode==='manual'?'全图共用':cfg.gate_mode==='shared'?'全图峰后':'逐点跟峰';
  $('gate-policy').title=gateNames[cfg.gate_mode]+' · 点击查看寻峰设置';
  $('window-caption').title='原生道从 0 起，含起点不含终点。输入 T₁ 或在曲线上拖动切换到手动共用区间。';
  if(matches&&cfg.gate_mode!=='manual'&&t.gate_check.start==null)
    $('window-caption').textContent='自动门不可用，请手选';
  showEdgeHint();
}
function showEdgeHint() {
  const span=app.ws.meta.occupied_span, cfg=app.cfg;
  const show=span&&span[1]<app.ws.n&&(cfg.stop>span[1]||cfg.occupied_stop);
  $('edge-hint').hidden=!show;
  if(!show)return;
  const hi=span[1];
  $('edge-note').textContent=cfg.occupied_stop?'试用全零边 · 未核实':`末 ${app.ws.n-hi} 道各通道全零`;
  $('edge-use').textContent=cfg.occupied_stop?'恢复 T₂':'试用 T₂='+hi;
  $('edge-hint').title=`未找到已核实的采集边界。这可能是填充，也可能有真实零计数。仅试改当前拟合终点，不影响强度、原始数据和相量。请核对 SET。`;
}
function minimumGroups(cfg){
  const fixed=[...(cfg.tau_fix||[]),...(cfg.amp_fix||[])].filter(Boolean).length;
  return 2*(cfg.model_choice==='bic'?1:cfg.components)+1+(cfg.background==null?1:0)-fixed;
}
function methodLabel(cfg){
  const wls=cfg.loss==='measured_wls';
  $('backend').options[2].textContent=cudaHint(app.meta.cuda,app.ws,cfg);
  $('loss').value=cfg.loss;
  $('model-choice').options[0].disabled=wls||cfg.export_axis;
  if(wls||cfg.export_axis)$('model-choice').value='strict';
}
function showOrder() {
  const k=+$('components').querySelector('.active').dataset.value;
  $('order-options').hidden=k<2||$('model-choice').value!=='bic';
  $('model-choice').options[0].textContent='实验 · 同窗择优 1–'+k+' 阶 BIC';
  $('model-choice').options[1].textContent='固定'+orderName(k)+' · 不降阶';
}
function showBackground() {
  const mode=$('bg-mode').value;
  $('background-label').textContent={joint:'联合估计',reference:'参考暗窗',fixed:'固定背景'}[mode];
  const [lo,hi]=app.ws.meta.active_bins||[0,app.ws.n];
  $('bg-ref').hidden=mode!=='reference';
  $('bg-fix').hidden=mode!=='fixed';
  $('background').disabled=mode!=='fixed';
  for(const id of ['bg-start','bg-stop']){
    $(id).disabled=mode!=='reference';
    $(id).min=lo;$(id).max=hi;
  }
  $('bg-tip').textContent={
    joint:'零计数参与估计。拖绿线可试调 B。',
    reference:`只选无信号区，与拟合区分开。在 [${lo}, ${hi}) 内至少 8 道；慢衰减会抬高背景。`,
    fixed:'每像素每原生道。手设用于试算；定量请用独立标定值。',
  }[mode];
}
function showPeakOptions(){
  const mode=$('gate-mode').value,independent=independentGate(mode);
  $('peak-offset').disabled=!independent;
  if(!independent)$('peak-offset').value='0';
  $('peak-help').textContent='均为原生道。留空取有效采集区，固定组从 ADC 零点对齐。'+
    (independent?'T₁ = 所选峰道或组首 + 偏移。':mode==='shared'?'全图参考峰按此区间搜索。':'仅更新独立峰位诊断，当前 T₁ 沿用原策略。');
}
function applyControls() {
  const cfg=app.cfg;
  parameters.load(cfg);
  seg('components',cfg.components);seg('units',app.units);seg('yscale',app.yscale);
  $('model-choice').value=cfg.model_choice||'strict';methodLabel(cfg);showOrder();
  $('gate-mode').value=cfg.gate_mode||'manual';
  const [lo,hi]=app.ws.meta.active_bins||[0,app.ws.n];
  $('peak-start').min=lo;$('peak-start').max=hi-1;
  $('peak-stop').min=lo+1;$('peak-stop').max=hi;
  $('peak-start').value=cfg.peak_start??'';$('peak-stop').value=cfg.peak_stop??'';
  $('peak-rebin').value=cfg.peak_rebin??'';$('peak-rebin').max=app.ws.n;
  $('reference-radius').value=cfg.reference_radius??16;
  $('reference-radius').max=Math.max(16,app.ws.n);
  $('peak-offset').min=-app.ws.n;$('peak-offset').max=app.ws.n;
  $('peak-offset').value=cfg.peak_offset??0;
  showPeakOptions();
  $('rebin').value=cfg.rebin;$('radius').value=cfg.radius;$('backend').value=cfg.backend;
  showResolution(cfg.rebin);
  $('min-counts').value=cfg.min_counts;$('background').value=cfg.background??'';
  $('bg-mode').value=cfg.background!=null?'fixed':cfg.background_start!=null?'reference':'joint';
  $('bg-start').value=cfg.background_start??'';$('bg-stop').value=cfg.background_stop??'';
  showBackground();
  $('tau-min').value=cfg.tau_min_ns??'';$('tau-max').value=cfg.tau_max_ns??'';
  $('amp-min').value=cfg.amp_min??'';$('amp-max').value=cfg.amp_max??'';
  $('bounds-policy').value=cfg.bounds_policy??'wide';
  $('iterations').value=cfg.max_iter;app.radius=cfg.radius;windowLabels();syncEngine();
}
function syncEngine(){
  if(!app.ws?.has_trace)return '';
  const cfg=app.cfg,iss=cfg.engine==='iss';
  $('engine').value=cfg.engine||'native';
  const enabled=!!app.ws.engines?.enabled,issues=iss?issIssues(cfg,app.ws):[];
  const reason=iss&&!enabled?'ISS 尚未启用。请先配置本机组件。':issues.join('。');
  $('engine-config').textContent=enabled?'ISS 已启用':'配置 ISS';
  $('engine-config').classList.toggle('connected',enabled);
  $('engine-config').title=enabled?'管理本次会话的本机组件':'选择并启用本机原厂组件';
  $('engine-notice').hidden=!iss;
  $('engine-notice').textContent=reason||'CPU · 实测加权 · 手动共用窗';
  $('engine-notice').classList.toggle('problem',!!reason);
  $('engine-align').hidden=!issues.length;
  $('engine-align').textContent=issues.length===1&&(cfg.start%cfg.rebin||cfg.stop%cfg.rebin)?'对齐完整组':'应用兼容设置';
  $('loss').disabled=iss&&cfg.loss==='measured_wls';
  $('backend').disabled=iss&&cfg.backend==='cpu';
  $('gate-mode').disabled=iss&&cfg.gate_mode==='manual';
  $('gate-policy').disabled=$('peak').disabled=iss;
  $('bg-mode').querySelector('[value=reference]').disabled=iss&&cfg.background_start==null;
  $('units').querySelector('[data-value=bin]').disabled=iss;
  if(iss&&app.units!=='ns'){app.units='ns';seg('units','ns');windowLabels();}
  return reason;
}
function blockEngine(reason){
  clearTimeout(traceTimer);pointRequest++;app.invalidSettings=true;
  app.trace=null;drawDecay();runStatus();
  $('details').textContent='ISS 未运行 · '+reason;
  $('parameter-state').textContent=reason;
  $('parameter-state').classList.add('failed');
  return false;
}
function changeEngineSettings(cfg){
  if(!app.ws?.has_trace||app.job)return;
  setTraceSource('live');
  app.cfg=cfg;app.units='ns';app.trace=null;app.invalidSettings=false;
  applyControls();paramsChanged();
}
function engineDialog(){
  if(app.job||app.loading)return;
  configureEngine({...workspaceContext(),changed:()=>{
    syncEngine();
    if(app.cfg.engine==='iss')paramsChanged();
  }});
}
click('engine-config',engineDialog);
click('engine-align',()=>alignEngine(workspaceContext(),changeEngineSettings));
on('engine','change',()=>{
  const next=$('engine').value;
  const start=app.trace?.source==='live'?app.trace.gate_check.start:null;
  app.cfg={...app.cfg,engine:next};
  if(next==='iss')app.issStart=start;
  setTraceSource('live');
  clearTimeout(traceTimer);pointRequest++;app.trace=null;drawDecay();
  paramsChanged();syncEngine();
});
function readControls(report=true) {
  if(!app.ws?.has_trace)return true;
  showPeakOptions();
  const nullable=id=>$(id).disabled||$(id).value===''?null:$(id).valueAsNumber;
  if(!(report?$('controls').reportValidity():$('controls').checkValidity())){
    clearTimeout(traceTimer);pointRequest++;app.invalidSettings=true;
    app.trace=null;drawDecay();runStatus();
    $('details').textContent='请补全左侧拟合参数，当前曲线未更新';
    $('parameter-state').textContent='参数不完整，请核对标记的输入项。';
    return false;
  }
  app.invalidSettings=false;
  const mode=$('gate-mode').value;
  const nominal=nominalStart(app.ws,mode,+$('rebin').value,+$('peak-offset').value);
  const cfg={...app.cfg,gate_mode:mode,start:mode==='manual'?inputBin('start'):nominal,stop:inputBin('stop'),
    components:+$('components').querySelector('.active').dataset.value,
    engine:$('engine').value,bounds_policy:$('bounds-policy').value,
    model_choice:$('model-choice').value,loss:$('loss').value,...parameters.read(),
    peak_start:nullable('peak-start'),peak_stop:nullable('peak-stop'),peak_rebin:nullable('peak-rebin'),
    peak_offset:+$('peak-offset').value,reference_radius:+$('reference-radius').value,
    rebin:+$('rebin').value,radius:+$('radius').value,backend:$('backend').value,
    min_counts:$('min-counts').valueAsNumber,background:nullable('background'),
    background_start:nullable('bg-start'),background_stop:nullable('bg-stop'),
    tau_min_ns:nullable('tau-min'),tau_max_ns:nullable('tau-max'),
    amp_min:nullable('amp-min'),amp_max:nullable('amp-max'),
    max_iter:$('iterations').valueAsNumber};
  cfg.occupied_stop=Boolean(cfg.occupied_stop&&app.ws.meta.occupied_span?.[1]===cfg.stop);
  if(cfg.engine!=='iss'&&cfg.export_axis&&(cfg.gate_mode!=='manual'||cfg.start%cfg.rebin||cfg.stop%cfg.rebin)){
    cfg.export_axis=false;
    say('区间已不是共用的完整时间组，已关闭额外的外推层。拟合方法保持不变。',true);
  }
  methodLabel(cfg);showOrder();showResolution(cfg.rebin);
  app.cfg=cfg;app.radius=app.traceSource==='map'?app.ws.fit.settings.radius:cfg.radius;
  const reason=syncEngine();
  if(reason){
    if(report)say(reason,true);
    return blockEngine(reason);
  }
  windowLabels();runStatus();drawMaps();
  return true;
}
function paramsChanged() {
  if(!app.ws?.has_trace||app.loading||app.job)return;
  if(!readControls(false))return;
  setTraceSource('live');
  parameters.render(null);
  schedulePoint();
}
function syncPoor(){
  $('mark-poor').setAttribute('aria-pressed',String(!!app.markPoor));
  $('bad-color').value=app.badColor||'#ff2d87';
  $('mark-poor').title=app.markPoor?'还原参数配色，计数与统计不变':'用标记色显示拟合不良点，不改变数值与统计';
}
click('mark-poor',()=>{app.markPoor=!app.markPoor;syncPoor();drawMaps();});
on('bad-color','input',()=>{app.badColor=$('bad-color').value;drawMaps();});
function showCandidates(){
  const fit=app.ws?.fit;
  const panel=$('candidate-controls'),toggle=$('include-candidates');
  panel.hidden=!fit||!app.ws.has_trace;
  if(panel.hidden)return;
  const enabled=!!fit.include_candidates;
  syncPoor();
  panel.classList.toggle('including',enabled);
  toggle.checked=enabled;
  toggle.disabled=!!app.job||(!fit.candidate_count&&!enabled);
  $('candidate-policy').textContent=enabled?'含候选 · 状态不变':'仅有效点 · 候选仍可回放';
  $('candidate-counts').textContent=`有效 ${int(fit.valid)}　候选 ${int(fit.candidate_count)}（未收敛·末次迭代 ${int(fit.last_iteration_count)}）　无解 ${int(fit.unavailable_count)}`;
}
on('include-candidates','change',async e=>{
  if(app.job||app.loading||!app.ws?.fit)return showCandidates();
  const include=e.target.checked,key=layerFor(1),comparison=app.ws.comparison;
  block('正在更新地图与直方图…');
  try{
    const data=await post('candidates',{include_candidates:include});
    app.histResult={};
    await layerUpdate(data,key);
    if(comparison&&!app.ws.comparison)say('候选范围已改变，原参考图对照已清除。');
  }catch(err){error(err);}
  finally {showCandidates();block();}
});
function runStatus() {
  showCandidates();
  const run=app.ws.fit, el=$('run-note');
  if(app.job)return;
  const n=app.ws.height*app.ws.width;
  if(!app.ws.has_trace){
    $('device').textContent='数值图工作台';$('timing').textContent=`${app.ws.meta.bit_depth} 位源文件 · 原生像素`;
    return;
  }
  const evaluation=evaluationOnly(app.cfg);
  $('fit-map').querySelector('span').textContent=evaluation?'评估全图':'拟合全图';
  $('empty-run').textContent=evaluation?'评估全图':'拟合全图';
  $('fit-point').querySelector('span').textContent=(evaluation?'评估':'拟合')+(app.point.roi?'选区总和':'单点');
  el.className='run-note';
  el.title='';
  if(dirty()) {el.textContent='新参数仅用于选点，请重新拟合全图';el.classList.add('attention');}
  else if(run) {
    el.textContent=`${int(run.valid)}/${int(n)} 有数值 · ${run.seconds.toFixed(2)} s`;
    if(run.order_counts){
      const counts=run.order_counts.slice(1,run.settings.components+1);
      el.title=counts.map((c,i)=>orderName(i+1)+' '+int(c)).join(' · ')+' · 弱约束 '+int(run.weak);
      if(run.settings.model_choice==='bic')el.textContent+=' · 选阶见图层';
    }
    el.classList.add(run.valid===n?'good':'attention');
  } else el.textContent=`当前通道 · ${int(n)} 个像素`;
  if(evaluation)el.textContent='固定模型评估 · '+el.textContent;
  $('device').textContent=run?(run.backend==='none'?'无可用拟合门':'全图 · '+engineName(run.settings)+' · '+run.backend.toUpperCase()):
    engineName(app.cfg)+' · '+(app.cfg.engine==='iss'?'CPU':app.meta.cuda?'CUDA 可用':'CPU');
  $('device').title=run?.note||app.meta.cuda_note;
  $('timing').textContent=`原生 ${num(app.ws.dt*1000,6)} ps/bin · ${app.ws.n} 道`;
}
function pointData(){return {point:app.point,settings:app.cfg,trace_source:app.traceSource};}
function setTraceSource(source) {
  app.traceSource=source==='map'&&app.ws?.fit&&!app.point.roi?'map':'live';
  app.radius=app.traceSource==='map'?app.ws.fit.settings.radius:app.cfg.radius;
  seg('trace-source',app.traceSource);
  $('trace-source').querySelector('[data-value="map"]').disabled=!app.ws?.fit||!!app.point.roi;
}
function pointFields() {
  $('px').value=app.point.x;$('py').value=app.point.y;
  const roi=app.point.roi;
  $('area-text').hidden=!roi;
  if(roi){
    $('area-text').textContent=`选区 ${roi[2]-roi[0]+1} × ${roi[3]-roi[1]+1} px`;
    $('area-text').title=`X ${roi[0]}–${roi[2]}，Y ${roi[1]}–${roi[3]}（含端点） · 拟合选区和，不裁剪全图；Esc 取消`;
  }
  $('fit-point').querySelector('span').textContent=(evaluationOnly(app.cfg)?'评估':'拟合')+(roi?'选区总和':'单点');
  if(!app.ws.has_trace){
    const m=app.maps[app.active]||app.maps[0], value=m?.data[app.point.y*app.ws.width+app.point.x];
    $('tiff-selection').textContent=`X ${app.point.x}, Y ${app.point.y} · ${num(value,7)} ${unitFor(m)}`;
  }
  setTraceSource(app.traceSource);
}
async function getPoint() {
  if(!app.ws?.has_trace||(app.invalidSettings&&app.traceSource==='live'))return;
  if(app.traceSource==='live'){
    const reason=syncEngine();
    if(reason)return blockEngine(reason);
  }
  clearTimeout(traceTimer);
  const request=++pointRequest, epoch=app.ws.epoch;
  try {
    const result=await post('point',pointData());
    if(request!==pointRequest||epoch!==app.ws.epoch)return;
    app.trace=result;app.radius=result.settings.radius;windowLabels();drawDecay();drawMaps();
  } catch(e) {
    if(request===pointRequest&&epoch===app.ws.epoch) {
      app.trace=null;drawDecay();$('details').textContent='无法拟合 · '+e.message;
      $('parameter-state').textContent='无法拟合 · '+e.message;
      $('parameter-state').classList.add('failed');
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
  const layer=$('layer');
  if(list.length&&app.ws.has_trace){
    const pending=new Map(list.map(m=>[m.key,m]));
    layer.replaceChildren();
    const group=(label,keys)=>{
      const g=document.createElement('optgroup');
      g.label=label;
      for(const k of keys){
        const m=pending.get(k);
        if(!m)continue;
        g.append(new Option(m.label,k));
        pending.delete(k);
      }
      if(g.childElementCount)layer.append(g);
    };
    group('寿命与振幅',['tau_int','tau_amp','tau_1','tau_2','tau_3','amp_1','amp_2','amp_3']);
    group('分量占比',['fraction','alpha','window_fraction'].flatMap(p=>[1,2,3].map(i=>p+'_'+i)));
    group('计数与拟合',['counts','background','wls_reduced','quality','status','valid','evaluation_only',
      'gate_start','support_pixels','used_components','candidate_mask','candidate_included','last_iteration_mask']);
    group('其他图层',list.filter(m=>!requiresFit(m.key)||m.key.includes('__')).map(m=>m.key));
    group('实验性 · 扩展诊断',[...pending.keys()]);
    layer.value=key;
  }else options(layer,list.length?list.map(m=>[m.key,m.label]):[['','寿命图']],key);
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
  showCandidates();
  for(const id of ['open','settings','compare','clear-reference','reset','fit-fields','fit-point','export','empty-run',
    'paper','workspace','flim-phasor','correlation','experiment-menu'])
    $(id).disabled=busy;
  $('fit-map').hidden=busy||!app.ws.has_trace;$('cancel').hidden=!busy;$('progress').hidden=!busy;
  $('cancel').disabled=false;$('progress').value=0;
  if(!busy)runStatus();
  if(app.ws.has_trace)drawDecay();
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
      const prefer=result.fit.settings.export_axis?'tau_export_int':'tau_int';
      await layerUpdate(result,prefer);
      if(app.traceSource==='map')await getPoint();
      if(!result.fit.valid)say(result.fit.candidate_count?
        '没有拟合数值。请查看该点的状态和计数。':
        '没有像素返回拟合数值。请查看状态码图。',true);
      else if(result.fit.backend.includes('cpu')&&app.meta.cuda&&app.cfg.backend==='auto') say(result.fit.note,true);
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
function showFrameControls(ws) {
  const multi=ws.meta.frame_count>1;
  $('frame-controls').hidden=!multi;
  $('frame-index').disabled=!multi;
  $('channel-row').hidden=multi; // The supported frame layout is single-channel.
  if(!multi)return;
  const current=ws.meta.frame+1, count=ws.meta.frame_count;
  $('frame-index').max=count;
  $('frame-index').value=current;
  $('frame-prev').disabled=current===1;
  $('frame-next').disabled=current===count;
  $('frame-caption').textContent=ws.channels[ws.channel]+' · 第 '+current+' / '+count+' 帧';
}
async function activate(workspace,fromFrame=false,restoring=false) {
  const request=++serial;
  const previous=fromFrame?{point:app.point,cfg:app.cfg,meta:app.ws.meta,valid:!app.invalidSettings}:null;
  clearTimeout(traceTimer);pointRequest++;
  Object.assign(app,{ws:workspace,invalidSettings:false,trace:null,maps:[null,null],geo:[null,null],zoom:1,paperPoints:[],
    focus:null,styles:{},figures:{},histSettings:{},histResult:{},viewport:null,traceSource:'live',active:0,point:{x:Math.floor(workspace.width/2),y:Math.floor(workspace.height/2)}});
  const ws=workspace;
  histRequests={};
  document.body.classList.toggle('tiff-mode',!ws.has_trace);
  $('tiff-controls').hidden=ws.has_trace;
  $('tiff-phasor').hidden=ws.tiff_kind!=='lifetime'||Boolean(ws.phasor_block);
  $('tiff-phasor-tip').textContent=ws.has_trace?'':ws.phasor_block||'已选择 ns 寿命。等效相量仅按单指数换算，不恢复原衰减。';
  $('toast').hidden=true;
  $('hint').textContent=ws.has_trace?'单击地图选点 · 拖动曲线设置区间':'单击地图读值 · 导出设置可指定标尺';
  $('l-title').textContent=ws.has_trace?'光强':ws.native[0].label;
  $('fit-point').hidden=!ws.has_trace;$('select-mode').hidden=!ws.has_trace;
  $('filename').textContent=ws.name;$('filename').title=ws.name;
  $('synthetic').hidden=!ws.meta.synthetic;
  $('dimensions').textContent=`${ws.width} × ${ws.height} · ${ws.has_trace?ws.channels.length+' ch':'TIFF'}`;
  $('about-file').classList.toggle('attention',!!ws.meta.warnings.length);
  $('file-notes').hidden=!ws.meta.warnings.length;
  $('about-file').title=ws.meta.warnings.length?ws.meta.warnings.join('\n'):'查看采集信息';
  options($('channel'),ws.channels.map((label,i)=>[i,label]),ws.channel);
  $('series-label').hidden=ws.meta.series_count===1;
  $('series').max=ws.meta.series_count;$('series').value=ws.meta.series+1;
  showFrameControls(ws);
  $('px').max=ws.width-1;$('py').max=ws.height-1;
  app.cfg={...(ws.running?.settings||ws.fit?.settings||ws.defaults)};
  app.issStart=null;app.markPoor=false;app.badColor='#ff2d87';syncPoor();
  parameters.expand(false);
  app.edgeBefore=null;
  if(!fromFrame)app.units='ns';
  $('flim-phasor').hidden=!ws.has_trace&&$('tiff-phasor').hidden;
  delete app.cfg.dt_ns;
  if(previous){
    // Same verified geometry. Carry the point/ROI and matched settings,
    // never a peak, an unconfirmed edge or the previous fit's arrays.
    app.point=previous.point;
    if(previous.valid&&!previous.cfg.occupied_stop&&
        JSON.stringify(previous.meta.active_bins)===JSON.stringify(ws.meta.active_bins)){
      app.cfg={...previous.cfg};
      if(app.cfg.gate_mode!=='manual'){
        app.cfg.start=nominalStart(ws,app.cfg.gate_mode,app.cfg.rebin,app.cfg.peak_offset);
      }
    }else say('本帧已重新检查采集边界并恢复默认参数，请核对拟合窗口。');
    app.cfg.components=previous.cfg.components;
    app.cfg.engine=previous.cfg.engine||'native';
  }
  app.traceView={grid:ws.defaults?.rebin??1,rate:false,residual:'raw',showBackground:true};
  $('gate-settings').open=ws.has_trace&&app.cfg.gate_mode!=='manual';
  $('peak-options').open=independentGate(app.cfg.gate_mode);
  options($('rebin'),ws.resolutions.map(({res,rebin})=>[rebin,
    `${res} 道 · ${stepLabel(rebin)}${rebin===1?'（原生）':' / ×'+rebin}`]),app.cfg.rebin);
  $('common-res').hidden=ws.n!==1024;
  $('common-res').innerHTML=ws.n===1024?[128,256,512,1024].map(res=>
    `<button type="button" data-value="${1024/res}" title="${stepLabel(1024/res)}">${res}</button>`).join(''):'';
  $('backend').options[0].textContent=app.meta.cuda?'自动 · CUDA 可用':'自动 · CPU';
  $('backend').options[2].disabled=!app.meta.cuda;
  $('backend').title=app.meta.cuda_note;
  app.select=app.point.roi?'area':'point';seg('select-mode',app.select);
  updateLayerList(ws.fit?.settings.export_axis?'tau_export_int':'tau_int');if(ws.has_trace)applyControls();pointFields();lockJob(null);
  await Promise.all([refreshMap(0),refreshMap(1),restoring?Promise.resolve():getPoint()]);
  if(request!==serial)return;
  setActive(0);pointFields();runStatus();
  if(ws.running) {lockJob(ws.running);poll(ws.running);}
  else if(!restoring&&app.cfg.engine!=='iss'&&!app.meta.open_txt&&ws.meta.synthetic&&!(ws.meta.frame_count>1)&&!ws.fit&&ws.height*ws.width*ws.n<30e6)await runMap();
}
async function switchData(promise,fromFrame=false) {
  if(app.job||app.loading)return;
  dialog.close();block(fromFrame?'正在校验计数流并载入所选帧…':'正在打开本机数据…');
  try {await activate(await promise(),fromFrame);}
  catch(e) {
    $('channel').value=app.ws.channel;$('series').value=app.ws.meta.series+1;
    showFrameControls(app.ws);
    say(e.message,true);
  } finally {block();}
}
function demo(index){return switchData(()=>post('demo',{index}));}
function showText(files=[]){
  const {epoch,rev,metrics,meta}=app.ws;
  const keys=['tau_int','tau_amp','tau_export_int','tau_1','tau_2','tau_3',
    'tiff_lifetime','intensity','tiff_intensity'];
  const layers=metrics.filter(m=>keys.includes(m.key)&&!isStale(m.key)&&!meta.normalized_from_source&&
    !(m.key==='tiff_lifetime'&&app.ws.phasor_block))
    .map(m=>m.key==='tiff_intensity'&&meta.source_unit?
      {...m,units:meta.source_unit.trim().toLowerCase()}:m)
    .filter(m=>m.key!=='tiff_intensity'||['counts','a.u.'].includes(m.units));
  openText({modal,post,epoch,rev,layers,synthetic:meta.synthetic},files);
}
function openDialog() {
  if(app.job||app.loading)return;
  modal('打开数据',`<button class="file-target" id="choose"><i data-icon="folder"></i><b>选择本机文件</b><small>TDFlim（可附同名 SET） / 单页数值 TIFF / TXT</small></button>
    ${menu('text-open','curve','TXT · 曲线与分布','查看设备导出、叠加两份直方图或重拟合单点')}
    <p class="hint" style="margin-top:10px">也可以直接将文件拖进工作台。数据留在本机，原件不会被修改。切换数据前请导出需要保留的分析结果。</p>
    <h3>试用原生格式示例</h3>
    ${menu('demo0','curve','螺旋光场 · 单通道','Helix  /  单指数 · 96 × 72')}
    ${menu('demo1','layers','晶粒镶嵌 · 双通道','Mosaic  /  双指数 · 80 × 64')}`);
  click('text-open',()=>showText());
  click('choose',()=>$('files').click());click('demo0',()=>demo(0));click('demo1',()=>demo(1));
}
function importFiles(files) {
  if(app.job||app.loading)return say('请先完成或取消当前计算。',true);
  const list=[...files];
  if(list.length&&list.every(f=>/\.txt$/i.test(f.name)))return showText(list);
  if(list.length===1&&/\.tiff?$/i.test(list[0].name))return importTiff(list[0]);
  const raw=list.filter(f=>/\.(iss-)?tdflim$/i.test(f.name));
  const sets=list.filter(f=>/\.set$/i.test(f.name));
  const bad=msg=>error(new Error(msg));
  if(raw.length!==1||sets.length>1||list.length!==raw.length+sets.length)
    return bad('请选一份 TDFlim（可附同名 SET）、单页数值 TIFF、TXT 曲线，或一至两份 TXT 直方图。');
  if(sets.length&&sets[0].name.slice(0,-4).toLowerCase()!==raw[0].name.replace(/\.(iss-)?tdflim$/i,'').toLowerCase())
    return bad('SET 与主文件名称不一致。请核对后重选，或单独打开主文件。');
  if(!raw[0].size||sets[0]?.size===0)return bad('文件为空，请检查文件是否完整。');
  if(raw[0].size>2**31||sets[0]?.size>8*2**20)return bad('主文件上限 2 GiB，SET 上限 8 MiB。大文件请用命令行路径直接打开。');
  switchData(()=>post('upload',{},{
    headers:{'X-PL-Name':encodeURIComponent(raw[0].name),'X-PL-Set-Length':String(sets[0]?.size||0)},
    body:new Blob([raw[0],...sets],{type:'application/octet-stream'}),
  }));
}
// Remember a meaning, not a filename or image. The type is still visible
// and must be confirmed on each open; a fresh session always starts safe.
let lastTiffKind=null;
function importTiff(file) {
  if(file.size<=0||file.size>128*2**20)return say('请检查 TIFF 完整性；导入上限为 128 MiB。',true);
  modal('导入数值 TIFF',`<p class="import-name">${htmlEscape(file.name)}</p>
    <label>将数据解释为<select id="tiff-kind"><option value="generic">通用数值 · 不猜测单位</option><option value="intensity">光强 · Intensity (a.u.)</option><option value="lifetime">寿命 · Lifetime (ns)</option></select></label>
    <label class="toggle remember-type"><input id="tiff-repeat" type="checkbox">本次会话沿用此类型，每次仍需确认</label>
    <p class="hint">请核对单位。只有未归一化的 ns 寿命才能用「寿命」做等效相量投影。静态 TIFF 没有时间道，不能重新拟合 TRPL。打开新文件前请先导出当前结果。</p>
    <div class="d-action"><button class="button primary" id="tiff-open">打开数值图</button></div>`);
  $('tiff-kind').value=lastTiffKind||'generic';
  $('tiff-repeat').checked=lastTiffKind!==null;
  click('tiff-open',()=>{const kind=$('tiff-kind').value;
    lastTiffKind=$('tiff-repeat').checked?kind:null;
    return switchData(()=>post('tiff',{},{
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
function switchFrame(number) {
  const ws=app.ws, m=ws.meta;
  showFrameControls(ws); // Input and caption must describe the committed frame until success.
  if(app.job||app.loading||dialog.open||!(m.frame_count>1)||number===m.frame+1)return;
  if(!Number.isInteger(number)||number<1||number>m.frame_count)
    return say('帧号须为 1 到 '+m.frame_count+' 之间的整数。',true);
  const select=()=>switchData(()=>post('select',{frame:number-1,channel:ws.channel}),true);
  if(!ws.fit&&!ws.comparison&&!ws.experimental)return select();
  modal('切到第 '+number+' 帧？',
    '<p>第 '+(m.frame+1)+' 帧的拟合、参考图和分析图层会清除。需要保留的话，请先导出。原始文件不会改变。</p>'+
    '<div class="d-action"><button id="frame-stay" class="text-btn">留在当前帧</button>'+
    '<button id="frame-apply" class="button primary">切换帧</button></div>');
  click('frame-stay',()=>dialog.close());
  click('frame-apply',select);
}
click('frame-prev',()=>switchFrame(app.ws.meta.frame));
click('frame-next',()=>switchFrame(app.ws.meta.frame+2));
on('frame-index','change',e=>switchFrame(e.target.valueAsNumber));
on('frame-index','keydown',e=>{
  if(e.key==='Escape')showFrameControls(app.ws);
  if(e.key==='Enter'){
    e.preventDefault();e.stopPropagation();switchFrame(e.target.valueAsNumber);
  }
});
for(const id of ['channel','series'])on(id,'change',()=>{
  const channel=+$('channel').value,series=$('series').valueAsNumber-1;
  const engine=app.cfg.engine;
  switchData(async()=>{
    const selected=await post('select',{channel,series});
    if(engine==='iss'&&selected.has_trace)selected.defaults.engine=engine;
    return selected;
  });
});
on('bg-mode','change',()=>{showBackground();paramsChanged();});
click('edge-use',()=>{
  const span=app.ws.meta.occupied_span;
  if(!span||app.job||!readControls())return;
  const c=app.cfg;
  const hi=span[1];
  if(!c.occupied_stop){
    if(c.gate_mode==='manual'&&Math.ceil((hi-c.start)/c.rebin)<minimumGroups(c))
      return say('调整后窗口太短，请先检查 T₁ 和 Res。',true);
    app.edgeBefore=c.stop;
  }
  const use=!c.occupied_stop;
  app.cfg.occupied_stop=use;
  app.cfg.stop=use?hi:(app.edgeBefore??app.ws.defaults.stop);
  windowLabels();paramsChanged();
});
function protocolDialog(){
  if(!app.ws?.has_trace||app.loading||app.job)return;
  openProtocol({app,modal,post,dialog,num,htmlEscape,apply:settings=>{
    app.cfg=settings;app.edgeBefore=null;applyControls();paramsChanged();
    say('已应用到当前点；需要整图时请重新点击拟合。');
  }});
}
function workspaceContext(){
  return {app,modal,post,dialog,num,htmlEscape,activate,applyControls,move,paramsChanged,
    runMap,setTraceSource,getPoint,updateLayerList,refreshMap,pointFields,drawDecay,drawMaps,
    runStatus,readControls,say,error,layerFor,histSpec,dirty,isStale,seg,styleFor,refreshHist,parameters,syncBackground,
    syncEngine,syncPoor,engineDialog,changeEngineSettings};
}
async function openTool(name){
  if(!app.ws||app.loading||app.job)return;
  if(name!=='openWorkspace'&&!readControls())return;
  try{
    const tools=await (name==='openPaper'?import('./paper.js'):import('./studio.js'));
    await tools[name](workspaceContext());
  }catch(e){error(e);}
}
click('workspace',()=>openTool('openWorkspace'));
click('paper',()=>openTool('openPaper'));
click('bg-tail',()=>{
  const span=app.ws.meta.occupied_span;
  if(span&&span[1]<app.ws.n&&!app.cfg.occupied_stop)
    return say('末端连续全零。请先核对采集终点或手动指定独立的暗窗，不把疑似填充当背景。',true);
  const [lo,hi]=app.ws.meta.active_bins||[0,app.cfg.occupied_stop?span[1]:app.ws.n];
  const a=hi-Math.max(8,Math.floor((hi-lo)/8));
  const left=Math.round($('start').valueAsNumber/(app.units==='ns'?app.ws.dt:1));
  if(Math.ceil((a-left)/app.cfg.rebin)<minimumGroups(app.cfg))
    return say('剩余衰减区太窄，请手动选择暗窗。',true);
  $('bg-start').value=a;$('bg-stop').value=hi;
  const stop=Math.round($('stop').valueAsNumber/(app.units==='ns'?app.ws.dt:1));
  if(stop>a)$('stop').value=app.units==='ns'?nsValue(a):a;
  paramsChanged();
});
for(const id of ['start','stop']){
  on(id,'input',()=>{
    $(id).dataset.gateEditing='1';
    if(!app.trace||!$('start').checkValidity()||!$('stop').checkValidity())return;
    const a=inputBin('start'),b=inputBin('stop');
    if(a>=b)return;
    displayWindow(a,b,false);
    drawTrace($('trace'),app,[a,b]);
  });
  on(id,'keydown',e=>{
    if(e.key==='Enter'){e.preventDefault();$(id).blur();}
    if(e.key==='Escape'){e.preventDefault();delete $(id).dataset.gateEditing;windowLabels();drawDecay();}
  });
  on(id,'blur',()=>{delete $(id).dataset.gateEditing;});
  on(id,'change',()=>{
    delete $(id).dataset.gateEditing;
    if(id==='start')$('gate-mode').value='manual';
    paramsChanged();
  });
}
function changeResolution(value){
  const mode=$('gate-mode').value;
  if(mode!=='manual'&&+value!==app.cfg.rebin){
    if(app.trace?.gate_check.start==null||app.traceSource==='map'&&dirty()){
      $('rebin').value=app.cfg.rebin;showResolution(app.cfg.rebin);
      return say('请先在即时曲线上指定可用区间。',true);
    }
    $('gate-mode').value='manual';
    displayWindow(app.trace.settings.start,app.trace.settings.stop);
    say('已锁定当前点的实际时间窗并切为全图共用。可在寻峰设置中重新启用跟峰。');
  }
  $('rebin').value=value;
  paramsChanged();
}
group('common-res',changeResolution);
on('rebin','change',()=>changeResolution($('rebin').value));
click('gate-policy',()=>{
  $('gate-settings').open=true;
  $('gate-mode').focus();
});
on('gate-mode','change',()=>{
  if(independentGate($('gate-mode').value))$('peak-options').open=true;
  paramsChanged();
});
for(const id of ['radius','backend','min-counts','iterations','bounds-policy','tau-min','tau-max','amp-min','amp-max','background','bg-start','bg-stop',
  'peak-start','peak-stop','peak-rebin','reference-radius','peak-offset'])
  on(id,'change',paramsChanged);
group('components',value=>{
  const components=+value;
  $('model-choice').value='strict';
  parameters.load({...app.cfg,components,...resizeStarts(app.cfg,components)});
  showOrder();paramsChanged();
});
on('loss','change',()=>{
  $('model-choice').value='strict';
  paramsChanged();
});
on('model-choice','change',paramsChanged);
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
  app.cfg={...app.ws.defaults,engine:app.cfg.engine||'native'};app.edgeBefore=null;app.units='ns';
  parameters.expand(false);$('background-options').open=false;
  $('gate-settings').open=$('peak-options').open=false;
  applyControls();paramsChanged();
});
click('peak',()=>{
  $('gate-mode').value='local_after';
  paramsChanged();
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
  tip.classList.toggle('trace-tip',e.currentTarget===$('trace'));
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
      return showTip(e,`选区  ${roi[2]-roi[0]+1} × ${roi[3]-roi[1]+1} px\nX  ${roi[0]}–${roi[2]}   Y  ${roi[1]}–${roi[3]}\n松开后拟合区内光子总和`);
    }
    const index=p.y*app.ws.width+p.x;
    const lines=[`X ${p.x}   Y ${p.y}`];
    for(const m of app.maps)if(m) {
      const v=m.data[index];
      const order=orderAt(m,index);
      const name=order?order.label+' · '+order.note:mapValue(m,v,6)+' '+unitFor(m);
      lines.push(`${m.label}   ${name}${isStale(m.key)?'（上次）':''}`);
      if(m.last_iteration_mask?.[index]&&requiresFit(m.key))lines.push('未收敛 · 保留末次迭代值');
      const tag=candidateTag(m,index);
      if(tag&&slot===1&&m===app.maps[1])lines.push(tag+' · 点击回放，仍未通过筛查');
      if(m.key==='warning_flags'&&!m.normalized&&v)lines.push(warnings(v));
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

function traceReadout(t,g,x,ws) {
  const k=clamp(Math.round(g.from+(x-g.l)/(g.r-g.l)*(g.to-g.from)),g.from,g.to-1);
  const c=t.settings;
  const [lo,hi]=ws.meta?.active_bins||[0,ws.n];
  const labels=[`bin ${k} · ${num(k*ws.dt,6)} ns`];
  if(k<lo||k>=hi)return [...labels,'采集区外 · 非实测时间道'];
  labels.push('原生计数 '+int(t.raw[k]));
  const displayed=g.bins.find(b=>b.i<=k&&b.stop>k);
  if(displayed&&!g.native){
    const d=displayed;
    labels.push(`显示 [${d.i}, ${d.stop}) · ${d.u} 道 · ${num(d.y,6)} ${displayUnit(g)}`);
    if(d.mu!=null)labels.push(`同支持模型 ${num(d.mu,6)} · 背景 ${num(d.bg,5)}`);
  }
  if(k>=c.start&&k<c.stop){
    const j=Math.floor((k-c.start)/c.rebin),start=c.start+j*c.rebin,stop=Math.min(c.stop,start+c.rebin);
    if(g.native&&hasModel(t))labels.push(`逐道模型 ${num(t.native_model[k],5)} · 残差 ${num(t.raw[k]-t.native_model[k],5)}`);
    labels.push(`拟合组 [${start}, ${stop}) · ${int(t.obs[j])} 计数`);
    if(hasModel(t))labels.push(`组模型 ${num(t.model[j],5)} · 残差 ${num(t.residual[j],5)} · 背景 ${num(t.values.background*(stop-start),5)}`);
    if(hasModel(t)&&g.kind!=='raw')labels.push(`${residualLabels[g.kind]} 残差 ${num(t.residuals?.[g.kind]?.[j],6)}`);
    if(hasModel(t)&&g.kind==='raw'&&g.rate)labels.push('组残差/道 '+num(t.residual[j]/(stop-start),6));
    if(stop-start<c.rebin)labels.push(`短末组：按实际 ${stop-start} 道计算`);
  }else if(c.background_start!=null&&k>=c.background_start&&k<c.background_stop)labels.push('独立参考暗窗');
  else labels.push('衰减拟合范围外');
  if(g.block>1){
    const v=g.groups.find(v=>v.i<=k&&k<v.stop);
    if(v)labels.push(`显示均值 [${v.i}, ${v.stop}) · ${num(v.y,5)} ${displayUnit(g)} · ${v.zeros}/${v.size} 零组`);
  }
  return labels;
}

// Main chart and inspector share a single transaction. Panning and display
// modes never change the fit. Only a completed edit requests one point fit.
let inspector=null,drag=null,traceBusy=false;
const traceEdits=[];
const editKey=()=>JSON.stringify([app.ws?.epoch,app.cfg]);
function updateTraceTools() {
  // Never restore an edit from another acquisition or across manual edits.
  if(traceEdits.length&&traceEdits.at(-1).after!==editKey())traceEdits.length=0;
  for(const row of all('.trace-actions')){
    const undo=row.querySelector('.trace-undo'),auto=row.querySelector('.trace-auto');
    undo.hidden=!traceEdits.length;
    auto.hidden=app.cfg?.background==null&&app.cfg?.background_start==null;
    undo.disabled=auto.disabled=!!(app.job||traceBusy||app.invalidSettings);
    row.hidden=!app.ws?.has_trace||app.traceSource==='map'||(undo.hidden&&auto.hidden);
  }
}
function editNotice(text,bad=false){
  if(dialog.open&&$('trace-detail')){
    $('dialog-error').textContent=bad?text:'';
    $('trace-probe').textContent=text;
  }else say(text,bad);
}
function canEditTrace(){
  return app.ws?.has_trace&&app.traceSource==='live'&&!app.loading&&!app.job&&!traceBusy&&!app.invalidSettings;
}
function currentTrace(t){
  // Do not convert pixel units against a stale trace while the selection,
  // gate policy, channel, or rebinning is waiting for a response.
  if(!t||t!==app.trace||t.source!=='live'||!canEditTrace())return false;
  const {x,y,roi}=app.point,r=app.cfg.radius;
  const bounds=roi||[Math.max(0,x-r),Math.max(0,y-r),Math.min(app.ws.width-1,x+r),Math.min(app.ws.height-1,y+r)];
  return t.center[0]===x&&t.center[1]===y&&bounds.every((n,i)=>n===t.bounds[i])&&
    Object.keys(app.cfg).every(k=>(k==='start'&&app.cfg.gate_mode!=='manual')||sameSetting(app.cfg[k],t.settings[k]));
}
async function editTrace(changes,undo=false){
  if(!canEditTrace())return;
  const before={...app.cfg},cfg={...before,...changes};
  if(cfg.gate_mode==='manual'){
    if(cfg.export_axis&&cfg.rebin>1){
      const [lo,hi]=app.ws.meta.active_bins||[0,app.ws.n], r=cfg.rebin;
      for(const k of ['start','stop'])cfg[k]=clamp(Math.round(cfg[k]/r),Math.ceil(lo/r),Math.floor(hi/r))*r;
    }
    const required=minimumGroups(cfg);
    if(Math.ceil((cfg.stop-cfg.start)/cfg.rebin)<required)
      return editNotice(`请扩大拟合区间，至少需要 ${required} 个合并时间点。`,true);
    if(cfg.background_start!=null&&cfg.background_stop>cfg.start&&cfg.background_start<cfg.stop)
      return editNotice('拟合区间与参考暗窗重叠，请调整边界。',true);
  }
  if(Object.keys(cfg).every(k=>cfg[k]===before[k]))return;
  if(!undo&&cfg.stop!==before.stop)cfg.occupied_stop=false;
  app.cfg=cfg;
  applyControls();
  if(!readControls(false)){app.cfg=before;applyControls();return;}
  if(undo)traceEdits.pop();
  else {
    traceEdits.push({before,after:editKey()});
    if(traceEdits.length>32)traceEdits.shift();
  }
  traceBusy=true;updateTraceTools();
  if($('trace-detail')&&dialog.open){
    $('dialog-error').textContent='';
    $('trace-probe').textContent='正在重新拟合当前曲线…';
  }
  try {await getPoint();}
  finally {traceBusy=false;updateTraceTools();}
}
function undoTrace(){
  updateTraceTools();
  if(traceEdits.length)editTrace(traceEdits.at(-1).before,true);
}
function bindTraceTools(row){
  row.querySelector('.trace-undo').onclick=undoTrace;
  row.querySelector('.trace-auto').onclick=()=>editTrace({background:null,background_start:null,background_stop:null});
}
bindTraceTools($('trace-actions'));

function traceHit(g,x,y,touch){
  if(!g)return null;
  const {baseline:b,left,right,l,r,top,bottom,residualY}=g;
  const extra=touch?4:0,active=g.editable&&canEditTrace();
  if(x>r+4.5&&x<=r+45){
    if(active&&b&&Math.abs(y-b.y)<=10+extra)return 'background';
    if(Math.abs(y-residualY)<=10+extra)return 'residual';
  }
  if(x<l-9-extra||x>r+9+extra||y<top-9-extra||y>bottom+7+extra)return null;
  // Both ends of a blue gate, as well as its whole stroke, win at crossings.
  const gateDist=v=>v>=l&&v<=r?Math.abs(x-v):Infinity;
  const d1=gateDist(left),d2=gateDist(right);
  if(active&&Math.min(d1,d2)<=8+extra)return d1<=d2?'left':'right';
  if(x<l||x>r)return null;
  if(active&&b&&x>=b.startX&&x<=b.endX&&Math.abs(y-b.y)<=5+extra)return 'background';
  if(Math.abs(y-residualY)<=4+extra)return 'residual';
  return active?'draw':null;
}
function traceBin(g,x){
  const [lo,hi]=app.ws.meta.active_bins||[0,app.ws.n];
  return clamp(Math.round(g.from+(x-g.l)/(g.r-g.l)*(g.to-g.from)),lo,hi);
}
function traceChange(d,e){
  const {g,mode}=d,dy=e.offsetY-d.y;
  if(mode==='background'){
    const y=Math.max(g.top,g.baseline.y+dy);
    const value=g.minimum+(g.split-y)/(g.split-g.top)*(g.maximum-g.minimum);
    // No fake log zero. Return to the 0 strip (or below) to set exactly 0.
    const displayed=y>g.split?0:g.logarithmic?10**value:Math.max(0,value);
    return {previewB:displayed,inZeroStrip:dy<0&&displayed===0&&g.baseline.value===0};
  }
  if(mode==='residual'){
    const next=clamp(g.split+2*dy,g.minSplit,g.maxSplit);
    return {splitRatio:(next-g.top)/g.room};
  }
  const b=traceBin(g,e.offsetX),{start,stop}=d.trace.settings;
  const gate=mode==='left'?[Math.min(b,stop-1),stop]:mode==='right'?[start,Math.max(b,start+1)]:
    [Math.min(d.bin,b),Math.max(d.bin,b)];
  return {gate};
}
function baseCaption(g,value){
  const px=g.background.pixels;
  return `B = ${num(value,6)} 计数/${g.native||g.rate?'原生道':'整组（'+g.unit+' 道）'}\n`+
    `${num(value/g.background.exposure/px,6)} 计数/像素/原生道 · 共 ${int(px)} 像素`;
}
function dragCaption(g,change){
  if(change.previewB!=null){
    const help=change.inZeroStrip?'继续向上拖到对数轴 · Esc 取消':'松开固定 B 并重拟合 · Esc 取消';
    return baseCaption(g,change.previewB)+'\n'+help;
  }
  if(change.splitRatio!=null)return '调整残差图高度 · 不改变数据和拟合';
  const [a,b]=change.gate;
  return `[${a}, ${b}) bin · ${num(a*app.ws.dt,6)}–${num(b*app.ws.dt,6)} ns\n松开设为手动区间 · Esc 取消`;
}
function stopDrag(){
  if(!drag)return;
  const {canvas,id}=drag;
  drag=null;
  if(canvas.hasPointerCapture(id))canvas.releasePointerCapture(id);
  canvas.style.cursor='crosshair';hideTip();windowLabels();drawDecay();
}
function bindTrace(canvas,detail=null){
  const geometry=()=>detail?detail.geo:app.traceGeo;
  function hint(e,message){
    if(detail){
      $('trace-cross').hidden=true;
      $('trace-probe').textContent=message.replaceAll('\n','　·　');
    }else showTip(e,message);
  }
  const hit=e=>traceHit(geometry(),e.offsetX,e.offsetY,e.pointerType==='touch');
  canvas.onpointerdown=e=>{
    if(e.button!==0||!e.isPrimary||drag||traceBusy)return;
    const g=geometry(),mode=hit(e);
    if(!mode||!app.trace)return;
    if(mode!=='residual'&&!currentTrace(app.trace))return hint(e,'正在更新曲线，请稍候。');
    canvas.focus({preventScroll:true});
    drag={canvas,id:e.pointerId,g,trace:app.trace,mode,bin:traceBin(g,e.offsetX),x:e.offsetX,y:e.offsetY};
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove=e=>{
    const g=geometry(),x=e.offsetX;
    if(!g||!app.trace||traceBusy)return;
    if(drag){
      if(drag.canvas!==canvas||drag.id!==e.pointerId)return;
      if(g!==drag.g||drag.trace!==app.trace)return stopDrag();
      const change=traceChange(drag,e);
      if(change.gate)displayWindow(...change.gate);
      drawTrace(canvas,app,change.gate,{...detail?.view,...change});
      hint(e,dragCaption(g,change));return;
    }
    const mode=hit(e);
    canvas.style.cursor=mode==='background'?'ns-resize':mode==='residual'?'row-resize':
      mode==='left'||mode==='right'?'ew-resize':'crosshair';
    if(mode==='background')return hint(e,baseCaption(g,g.baseline.value)+'\n上下拖动固定 B · 下拉到底归零');
    if(mode==='residual')return hint(e,'上下拖动 Δ 零线调整残差图高度 · 双击复位');
    if(mode==='left'||mode==='right'){
      const left=mode==='left',k=left?app.trace.settings.start:app.trace.settings.stop;
      return hint(e,`${left?'T₁ 含起点':'T₂ 不含终点'} · ${k} bin · ${num(k*app.ws.dt,6)} ns\n左右拖动调整拟合区间`);
    }
    if(x<g.l||x>g.r)return hideTip();
    if(detail)detail.probe(Math.round(g.from+(x-g.l)*(g.to-g.from)/(g.r-g.l)));
    else showTip(e,traceReadout(app.trace,g,x,app.ws).join('\n'));
  };
  canvas.onpointerup=e=>{
    if(!drag||drag.id!==e.pointerId||drag.canvas!==canvas)return;
    const d=drag,{mode,g}=d;
    const vertical=mode==='background'||mode==='residual';
    const delta=vertical?e.offsetY-d.y:e.offsetX-d.x;
    if(Math.abs(delta)<2||geometry()!==g||d.trace!==app.trace)return stopDrag();
    const change=traceChange(d,e);
    if(mode==='residual')app.traceSplit=change.splitRatio;
    stopDrag();
    if(mode==='residual'||!currentTrace(d.trace))return;
    if(mode==='background'){
      // A small upward movement inside the separate log-zero strip cannot
      // select a positive value. Do not silently switch auto B to fixed 0.
      if(change.inZeroStrip)return;
      const background=+(change.previewB/g.baseline.exposure/g.baseline.pixels).toPrecision(11);
      if(!Number.isFinite(background))return editNotice('该值超出数值范围。',true);
      editTrace({background,background_start:null,background_stop:null});
    }else {
      const [start,stop]=change.gate;
      editTrace({gate_mode:'manual',start,stop});
    }
  };
  canvas.ondblclick=e=>{if(hit(e)==='residual'){app.traceSplit=null;drawDecay();}};
  canvas.onpointercancel=canvas.onlostpointercapture=e=>{
    if(drag?.canvas===canvas&&drag.id===e.pointerId)stopDrag();
  };
  canvas.onpointerleave=()=>{if(!drag)hideTip();};
}
bindTrace($('trace'));
window.addEventListener('blur',stopDrag);
document.addEventListener('keydown',e=>{
  if(drag&&e.key==='Escape'){
    e.preventDefault();e.stopPropagation();stopDrag();return;
  }
  if((e.ctrlKey||e.metaKey)&&!e.shiftKey&&e.key.toLowerCase()==='z'&&
    !['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName)&&
    (!dialog.open||$('trace-detail'))&&canEditTrace()&&traceEdits.length){
    e.preventDefault();undoTrace();
  }
},true);

click('trace-expand',()=>{
  const t=app.trace,ws=app.ws;
  if(!t||!ws?.has_trace)return;
  if(t.source!==app.traceSource)return editNotice('正在更新曲线，请稍候。');
  const readOnly=t.source==='map';
  modal('衰减曲线 · '+(readOnly?'整图原结果（只读）':'局部放大'),`
    <div class="inspect-controls">
      <label>显示方式<select id="trace-view"><option value="auto">自动概览</option>
        <option value="fixed">固定组 · 无均值</option><option value="fit">拟合组核对 · 随 T₁</option><option value="native">逐原生道</option>
        <option value="mean4">4 组均值</option><option value="mean16">16 组均值</option></select></label>
      <label>纵轴<select id="trace-scale"><option value="log">对数</option><option value="linear">线性</option></select></label>
      <label>放大<select id="trace-zoom">${[1,2,4,8,16].map(z=>`<option value="${z}">×${z}</option>`).join('')}</select></label>
      <label>左端 / bin<input id="trace-from" type="number" min="0" step="1" value="0"></label>
      <label>平移时间轴<input id="trace-pan" type="range" min="0" step="1" value="0" aria-label="平移曲线"></label>
      <button class="button" id="trace-center">回到峰位</button>
    </div>
    <div class="inspect-metrics">
      <label>主图固定组宽<select id="trace-grid">${ws.resolutions.map(({rebin})=>`<option value="${rebin}">× ${rebin} 道</option>`).join('')}</select></label>
      <label>纵轴单位<select id="trace-units"><option value="count">计数 · 实际组宽</option><option value="rate">计数率 · 每原生道</option></select></label>
      <label>拟合组残差<select id="trace-residual">${Object.entries(residualLabels).map(([k,n])=>`<option value="${k}">${n}</option>`).join('')}</select></label>
      <label>定位标记<select id="trace-mark"><option value="selected">本次定位峰</option><option value="local_peak">T₂ 前实测峰</option><option value="raw">首个原生最高道</option><option value="group_peak">首个固定最高组</option><option value="pulse_peak">邻道支持峰</option><option value="reference_peak">全图参考峰</option><option value="start">实际 T₁</option></select></label>
    </div>
    <div class="inspect-top">
      <span id="trace-window"></span>
      <div class="trace-actions" hidden>${$('trace-actions').innerHTML}</div>
      <span class="legend"><i class="dot"></i>实测<i class="line"></i>总模型</span>
      <label class="trace-b"><input id="detail-show-background" type="checkbox">显示背景线</label>
    </div>
    <div id="trace-candidate" class="candidate-tag" hidden></div>
    <div class="inspect-stage"><canvas id="trace-detail" aria-label="放大衰减曲线；左右键读原生道，拖绿线调背景，蓝线调区间" tabindex="0"></canvas><i id="trace-cross" hidden></i></div>
    <output id="trace-probe"></output>
    <div class="hint" id="trace-formula"></div>
    <div class="hint">${readOnly?'整图曲线只读。切回「即时」可调整参数。':'拖蓝线调区间，拖绿线固定背景，松开后重拟合。'}拖 Δ 零线调残差图高度。橙线为总拟合，多指数虚线为各分量。深蓝短线叠加均值，零计数单列。跨窗显示组不外推模型。显示组宽、单位、残差同步到主图，不改变拟合或导出。</div>
    <div class="note" id="trace-note"></div>`,true);
  const canvas=$('trace-detail'),pan=$('trace-pan'),start=$('trace-from');
  on('detail-show-background','change',toggleBackground);
  syncBackground();
  $('trace-grid').value=app.traceView.grid;
  $('trace-units').value=app.traceView.rate?'rate':'count';
  $('trace-residual').value=app.traceView.residual;
  if(t.values.peak_bin==null)$('trace-mark').value='local_peak';
  const marker=()=>{
    const q=app.trace?.gate_check;
    if($('trace-mark').value==='selected')return app.trace?.values.peak_bin;
    return $('trace-mark').value==='raw'?q?.raw_peaks?.[0]:q?.[$('trace-mark').value];
  };
  const peak=()=>marker()??app.trace?.gate_check.measured_max??Math.floor(ws.n/2);
  let left=0,width=ws.n,bin=peak();
  const detail={canvas,geo:null,view:null,probe,render};
  inspector=detail;
  $('trace-scale').value=app.yscale;
  function probe(k){
    const g=detail.geo;
    if(!g||!app.trace)return;
    bin=clamp(k,left,left+width-1);
    const x=g.l+(bin-left)*(g.r-g.l)/width;
    $('trace-cross').hidden=false;$('trace-cross').style.left=x+'px';
    $('trace-probe').textContent=traceReadout(app.trace,g,x,ws).join('　·　');
  }
  function render(offset=left){
    if(!canvas.isConnected||!dialog.open)return;
    const t=app.trace;
    width=Math.min(ws.n,Math.max(4,Math.ceil(ws.n/+$('trace-zoom').value)));
    left=clamp(Math.round(offset),0,ws.n-width);
    start.max=pan.max=ws.n-width;start.value=pan.value=left;
    start.disabled=pan.disabled=width===ws.n;
    detail.view={mode:$('trace-view').value,scale:$('trace-scale').value,from:left,to:left+width,marker:marker()};
    $('trace-center').disabled=marker()==null;
    const g=detail.geo=drawTrace(canvas,app,null,detail.view);
    const candidate=candidateOf(t);
    $('trace-candidate').hidden=!candidate;
    $('trace-candidate').textContent=candidate?[candidateSummary(t),...Array.from({length:candidate.components},(_,j)=>{
      const i=j+1;
      return `${i} · τ ${num(t.values['tau_'+i],6)} ns / A ${num(t.values['amp_'+i],6)} ${componentIssue(candidate,i)}`;
    })].join('　|　'):'';
    if(!g||!t){
      $('trace-cross').hidden=true;
      $('trace-note').textContent=$('trace-probe').textContent=$('trace-window').textContent='';
      return;
    }
    const units=g.audit?'拟合组核对':g.native?'逐原生道':`固定 ×${g.unit} 道`;
    $('trace-window').textContent=`[${left}, ${left+width}) bin · ${units} · ${displayUnit(g)}${g.block>1?' · 均值 ≤ '+g.block+' 组':''}`;
    const formula={raw:g.rate?'(y − μ) / 实际组宽':'y − μ',pearson:'(y − μ) / √μ',
      deviance:'sign(y − μ) × √[2(y ln(y/μ) − y + μ)]',device:'(y − μ) / √max(y, 1)，保留末组'}[g.kind];
    $('trace-formula').textContent=`Δ · ${residualLabels[g.kind]} = ${formula}。y 和 μ 取每个实际拟合组的计数与模型总量。${g.rate?'纵轴为每原生道计数，未按采集秒数换算。':''}`;
    const c=t.settings,check=t.background_check;
    const gate=t.gate_check.start==null?'无可用区间':`拟合 [${c.start}, ${c.stop})，每 ${c.rebin} 道一组，原生零道 ${check.zero_bins}/${c.stop-c.start}`;
    const kind={joint:'自动',reference:'参考暗窗',fixed:'固定'}[check.mode];
    const b=g.background?baseCaption(g,g.background.value).replace('\n','，'):'';
    const short=(c.stop-c.start)%c.rebin;
    $('trace-note').textContent=[gateNames[c.gate_mode],gate,short?'末拟合组 '+short+' 道':'',
      b&&kind+' '+b,(!t.values.valid||t.values.status!==0)&&t.reason,supportText(t),peakSummary(t)].filter(Boolean).join(' · ');
    probe(bin>=left&&bin<left+width?bin:left+Math.floor(width/2));
  }
  const center=k=>{bin=k;render(k-Math.ceil(ws.n/+$('trace-zoom').value)/2);};
  bindTrace(canvas,detail);
  bindTraceTools(dialog.querySelector('.trace-actions'));
  updateTraceTools();
  canvas.onkeydown=e=>{
    if(!['ArrowRight','ArrowLeft'].includes(e.key))return;
    e.preventDefault();
    const next=clamp(bin+(e.key==='ArrowRight'?1:-1),0,ws.n-1);
    if(next<left||next>=left+width)center(next);else probe(next);
  };
  for(const id of ['trace-view','trace-scale'])on(id,'change',()=>render());
  for(const id of ['trace-grid','trace-units','trace-residual'])on(id,'change',()=>{
    app.traceView={...app.traceView,grid:+$('trace-grid').value,rate:$('trace-units').value==='rate',residual:$('trace-residual').value};
    drawDecay();
  });
  on('trace-mark','change',()=>{if(marker()==null)render();else center(marker());});
  on('trace-zoom','change',()=>center(bin));
  on('trace-pan','input',()=>render(+pan.value));
  on('trace-from','change',()=>render(Number.isFinite(start.valueAsNumber)?start.valueAsNumber:left));
  click('trace-center',()=>{if(+$('trace-zoom').value===1)$('trace-zoom').value='4';center(peak());});
  const observer=new ResizeObserver(()=>render());
  observer.observe(canvas);
  dialog.addEventListener('close',()=>{
    observer.disconnect();
    if(inspector===detail)inspector=null;
    if(drag?.canvas===canvas)stopDrag();
  },{once:true});
  render();
});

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
  if(e.key==='Escape'){if(drag)stopDrag();else move({x:app.point.x,y:app.point.y},true);return;}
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
  if(!app.meta.palettes[style.cmap])entries.unshift([style.cmap,{label:'当前科研绘图色板',rgb:m.lut}]);
  modal('色标 · '+m.label,`<div class="palette-grid">${entries.map(([id,p])=>
    `<button data-cmap="${id}"><span class="strip" style="background:${gradient(p.rgb)}"></span>${htmlEscape(p.label)}</button>`).join('')}</div>
    <div class="dual"><h3>显示范围</h3><span class="hint">${cat?'分类编码固定':htmlEscape(m.units)}</span></div>
    <div id="range-mode" class="seg"><button data-value="auto">自动</button><button data-value="full">全范围</button><button data-value="manual">自定义</button></div>
    <div class="row"><label>最小值<input type="number" step="any" id="vmin"></label><label>最大值<input type="number" step="any" id="vmax"></label></div>
    <div class="separator"></div>
    <label class="toggle"><input type="checkbox" id="normalize">整张数值表归一化到 0–1</label>
    <p class="hint" style="margin-top:9px">${cat?'分类图保留离散整数编码，不做归一化。':'自动色标一般取 1%–99% 分位，只改变显示。归一化按全图有限值的极值计算。跟随地图的直方图同步更新；数值 CSV / TIFF 默认保留原值，需要归一化时在导出窗口单独勾选。'}</p>
    <div class="d-action"><button class="text-btn" id="color-reset">恢复默认</button><button class="button primary" id="color-apply">应用色标</button></div>`);
  function mark() {
    for(const b of all('[data-cmap]'))b.classList.toggle('active',b.dataset.cmap===style.cmap);
    $('normalize').checked=style.normalized;
    seg('range-mode',style.mode);
    const manual=style.mode==='manual';
    const [lo,hi]=manual?[style.vmin,style.vmax]:autoRange({...m,histogram:m.raw_histogram||m.histogram,normalized:style.normalized},style.mode);
    $('vmin').value=lo;$('vmax').value=hi;
    $('vmin').disabled=$('vmax').disabled=!manual||cat;
    $('normalize').disabled=cat||key==='warning_flags';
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
    ...(m.frame_count>1?[['当前采集帧',`${m.frame+1} / ${m.frame_count} · 仅此帧`]]:[]),
    ['总光子数',int(ws.total)],['ADC 道数',int(ws.n)],
    ['采样间隔',num(ws.dt*1000,8)+' ps'],['TAC 范围',num(m.tac_ns,9)+' ns'],
    ['全图峰位',ws.peak<0?'未定位':`bin ${ws.peak} · ${num(ws.peak*ws.dt,5)} ns`],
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
    ${ws.fit?'<h3>全图拟合 · 结果统计</h3>'+table(Object.entries(ws.fit.counts).map(([k,v])=>[k+'  '+app.meta.statuses[k],int(v)+' 像素'])):''}
    ${ws.fit?.order_counts?'<h3>实际采用的阶数</h3>'+table(ws.fit.order_counts.map((count,k)=>[orderName(k),int(count)+' 像素']))+
       '<p class="hint">其中 '+int(ws.fit.weak)+' 个有效点至少一项的相对标准误不小于 50%。请同时查看阶数图和标准误图。</p>':''}`,true);
}
click('about-file',metadata);
function backgroundDetails(t){
  const check=t.background_check, cfg=t.settings, v=t.values;
  const pieces=check.reference?[...check.blocks,check.reference]:check.blocks;
  const rows=pieces.map(r=>`<tr><td>${r===check.reference?'参考暗窗':'末段'} [${r.start}, ${r.stop})</td>
    <td>${int(r.counts)}</td><td>${r.zeros}/${r.stop-r.start}</td>
    <td>${num(r.mean,5)}</td><td>${num(r.expected,5)}</td></tr>`).join('');
  const weak=v.valid&&Array.from({length:v.used_components||cfg.components},(_,i)=>i+1)
    .some(i=>v['tau_se_'+i]>=.5*v['tau_'+i]);
  const coarse=v.valid&&v.tau_1<=1.5*cfg.rebin*app.ws.dt;
  return `<h3>背景与末段实测</h3>
    ${hasModel(t)?`<div class="note">最后一个原生道 <b>${num(check.end_expected,5)}</b> = 水平背景 ${num(v.background,5)} + 剩余信号 ${num(check.end_signal,5)}。橙线是两者之和。最后一组不足整组时，计数按实际宽度计算。</div>`:''}
    <p class="hint">下表以原生时间道为单位，包含全部零计数。末段的模型值包含剩余信号，不能直接等同于暗计数。</p>
    <table class="analytic" id="bg-diagnostics"><thead><tr><th>区间 / bin</th><th>光子数</th><th>零道</th><th>实测/道</th><th>模型/道</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="hint">拟合区共 ${check.zero_bins} 个零道；合并后 ${check.zero_groups} 个零计数组。空间共 ${check.pixels} 像素；
    平均背景 ${num(check.per_pixel,5)} / 像素 / 道。每完整 ×${cfg.rebin} 组的背景为 ${num(check.per_full_group,5)}，末组按实际宽度计算。</p>
    ${check.reference?'<p class="hint">绿色区域作为独立背景观测，与衰减区联合拟合。暗窗均值不是硬约束；缺少明显趋势也不能证明完全无信号。</p>':''}
    ${check.pooled_reference?.drift?`<div class="note warn">整帧暗窗仍有明显趋势。按全部像素各计一次，前后半段均值 ${num(check.pooled_reference.early,6)} / ${num(check.pooled_reference.late,6)}。请核对慢尾、前一脉冲和参考区。</div>`:''}
    ${check.late?.drift?'<div class="note warn">末段仍有明显变化，请检查是否有长寿命尾部、反射或其他信号。</div>':''}
    ${coarse?'<div class="note warn">最短寿命接近或小于分组宽度。请提高 Res，对照从峰道或手动拟合，并核对仪器响应。</div>':''}
    ${v.valid&&v.quality>2?'<div class="note warn">偏差偏高，请检查反射峰、上升沿、暗窗和模型。寻峰忽略孤立尖峰不代表拟合删掉这些数据。</div>':''}
    ${weak?'<div class="note warn">至少一个寿命的标准误达到寿命的 50%。弱约束下请检查模型和窗口，必要时增加光子数或合并邻域。</div>':''}`;
}
function orderDetails(t){
  const c=t.settings,v=t.values;
  if(c.components<2)return '';
  const compare=c.model_choice==='bic', selected=v.used_components;
  const summary=compare?
    `最高 ${c.components} 阶，${selected?'采用'+orderName(selected):'没有可比较的有限 BIC'}`
    :`固定${orderName(c.components)} · ${v.valid?'未降阶':'不回退'}`;
  const tableRows=Array.from({length:c.components},(_,i)=>{
    const k=i+1, status=k===c.components?v.requested_status:v['status_'+k];
    return `<tr${k===selected?' class="winner"':''}><td>${orderName(k)}</td><td>${num(v['bic_'+k],7)}</td><td>${htmlEscape(app.meta.statuses[status])}</td><td>${k===selected?'采用':'—'}</td></tr>`;
  }).join('');
  return `<h3 id="order-summary">${summary}</h3>
    ${compare?`<table class="analytic" id="order-table"><thead><tr><th>候选</th><th>BIC</th><th>数值诊断</th><th>结果</th></tr></thead><tbody>${tableRows}</tbody></table>
    <p class="hint">在同一组观测上比较，BIC 较小者优先。未采用的分量留空，不补 0。
    ${v.bic_gap==null?'没有第二个可比较的有限 BIC。':'前两名相差 '+num(v.bic_gap,4)+'；这不是置信度。'}</p>`:''}
    ${v.max_relative_se>=.5?'<div class="note warn">最大相对标准误 '+num(100*v.max_relative_se,4)+'%。数值收敛不等于测到了多个独立寿命。</div>':''}
    ${t.source==='live'&&!app.point.roi&&!app.job&&c.loss!=='measured_wls'&&!c.export_axis?`<div class="trial-row">
       <button class="button" id="trial-choice">${compare?'按固定'+orderName(c.components)+'复算':'同窗比较 1–'+c.components+' 阶'}</button>
       <button class="button" id="trial-radius">${c.radius?'恢复单像素':'试算 5 × 5 邻域'}</button>
       </div><p class="hint">仅更新选点，整图不重算。邻域会合并空间信息，请勿当作独立单点。</p>`:''}`;
}
function reliabilityDetails(t){
  const v=t.values;
  const candidate=candidateOf(t);
  const rows=[
    ['数值收敛 / 可靠性',candidate?candidateSummary(t):(v.evaluation_only?'固定模型评估':v.converged?'已收敛':'未收敛')+' / '+(reliabilityNames[v.reliability]??'—')],
    ['初值数 / 近优解数',int(v.start_count)+' / '+int(v.near_count)],
    ['近优寿命分歧（对数）',num(v.start_spread,5)],
    ['最大相对标准误',v.max_relative_se==null?'—':num(100*v.max_relative_se,4)+'%'],
    ['慢 τ 与背景相关',t.settings.background==null?num(v.slow_bg_corr,5):'背景固定'],
    ['信息矩阵最小特征值',num(v.info_min_eigen,5)],
  ];
  const segments=t.segments?.map(z=>`<tr><td>[${z.start}, ${z.stop})</td><td>${int(z.observed)}</td>
    <td>${num(z.expected,6)}</td><td>${num(z.pearson_sum,4)}</td></tr>`).join('');
  return `<h3>可靠性与分段偏差</h3>
    ${v.warning_flags?`<div class="note warn">${htmlEscape(warnings(v.warning_flags))}。</div>`:''}
    ${table(rows,true)}
    ${segments?`<table class="analytic" id="trace-segments"><thead><tr><th>区间 / bin</th><th>实测</th><th>模型</th><th>标准化差</th></tr></thead>
      <tbody>${segments}</tbody></table><p class="hint">将实际拟合组分段，标准化差 = Σ(y − μ) / √Σμ。用于检查持续偏高或偏低，不作独立显著性检验。</p>`:''}`;
}
click('details',()=>{
  const t=app.trace;if(!t)return;
  const v=t.values,cfg=t.settings;
  const candidate=candidateOf(t);
  const rows=Array.from({length:cfg.components},(_,k)=>{
    const i=k+1;
    const fraction=cfg.components===1&&v.valid?1:v['fraction_'+i];
    const alpha=cfg.components===1&&v.valid?1:v['alpha_'+i];
    const values=hasModel(t)?[num(v['tau_'+i],7),v.valid?num(v['tau_se_'+i]):'—',num(v['amp_'+i],7),
      num(alpha),num(fraction),num(v['window_fraction_'+i])]:Array(6).fill('—');
    return [i,...values,...(candidate?[componentIssue(candidate,i)||'—']:[])];
  });
  const q=t.gate_check;
  const maxima=a=>a?.length?a.join('，'):'未定位';
  const info=[
    ['拟合引擎',engineName(cfg)],
    ['像素范围',`(${t.bounds[0]}, ${t.bounds[1]}) 至 (${t.bounds[2]}, ${t.bounds[3]})`],
    ['目标函数',cfg.loss==='measured_wls'?'实测加权 Σ(y−m)²/max(y,1)':'Poisson 计数似然'],
    ['起点策略',gateNames[cfg.gate_mode]],
    ['独立寻峰区 / 组宽',`[${q.search_start}, ${q.search_stop}) / ×${cfg.peak_rebin??cfg.rebin}`],
    ['原生最高道（全部并列）',maxima(q.raw_peaks)],
    ['最高组首（全部并列）',maxima(q.group_peaks)],
    ['邻道支持峰 / 全图参考峰',`${q.pulse_peak??'—'} / ${q.reference_peak??'—'} bin`],
    ...(independentGate(cfg.gate_mode)?[['定位 / 偏移 / 实际 T₁',`${v.peak_bin??'—'} / ${cfg.peak_offset} / ${q.start??'—'} bin`]]:[]),
    ['T₂ 前实测峰 / 全段全图峰',`${q.local_peak??'未定位'} / ${q.global_peak??'未定位'} bin`],
    ['T₂ 前实测最高道（首个）',`${t.gate_check.measured_max??'—'} bin`],
    ['拟合窗口',t.gate_check.start==null?'无可用区间':`[${cfg.start}, ${cfg.stop}) bin，合并 ×${cfg.rebin}`],
    ['窗口内 / 全部光子',int(v.counts)+' / '+int(t.total)],
    ['振幅加权 τₐ',num(v.tau_amp,7)+' ns'],['强度加权 τᵢ',num(v.tau_int,7)+' ns'],
    ['背景估计方式',({joint:'逐点联合拟合',reference:'参考暗窗联合估计',fixed:'固定 · 手设或标定'})[t.background_check.mode]],
    ['合计背景 / 原生道',num(v.background,6)],['Poisson 偏差 / 自由度',num(v.quality,6)],
    cfg.loss==='measured_wls'?['实测加权 / 自由度',num(v.wls_reduced,6)]:['BIC（相对）',num(v.bic,6)],
    ...(cfg.export_axis?[
      ['整组编号 · 含起不含止',`[${cfg.start/cfg.rebin}, ${cfg.stop/cfg.rebin})`],
      ['外推 τ / 局部标准误',num(v.tau_export_int,7)+' / '+num(v.tau_export_se,5)+' ns'],
      ['快慢振幅比放大 · log₁₀',num(v.origin_decades,6)],
    ]:[]),
  ];
  modal(t.source==='map'?'整图拟合像素 · 原结果':'单点与选区拟合',`<p><span class="pill ${v.valid?'ok':'warm'}">${v.status} · ${htmlEscape(t.reason)}</span>　${htmlEscape(t.backend.toUpperCase())}</p>
    <h3>${candidate?htmlEscape(candidateSummary(t)):v.evaluation_only?'固定模型评估':cfg.model_choice==='bic'?'实验性择阶 · '+orderName(v.used_components):'固定'+orderName(cfg.components)}</h3>
    ${t.candidate?`<div id="detail-candidate" class="note warn">${htmlEscape(t.candidate.reasons.join('。'))}。${candidate?'仅供检查，不提供候选标准误。':'标记仅供诊断，保留原拟合数值。'}</div>`:''}
    <table id="detail-components" class="analytic"><thead><tr><th>分量</th><th>τ / ns</th><th>标准误</th><th>振幅</th><th>α</th><th>f</th><th>窗内占比</th>${candidate?'<th>分量标记</th>':''}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(n=>'<td>'+htmlEscape(n)+'</td>').join('')+'</tr>').join('')}</tbody></table>
    <p class="hint">α 按 T₁ 振幅，f 按 A × τ 加权。窗内占比按各拟合分量在有限时间窗内的预计计数计算，扣除背景。</p>
    ${issDetails(t,htmlEscape)}
    ${table(info,true)}
    ${cfg.export_axis?'<div class="note warn">对照层向前外推到 ADC 零时刻，再按首末刻度做强度加权。它可能对微弱的短寿命极为敏感，不能代替门起点 τᵢ 或独立物理校正。</div>':''}
    ${cfg.loss==='measured_wls'?`<div class="note${t.background_check.low_groups?' warn':''}">实测加权拟合：共有 ${t.background_check.low_groups} 组少于 5 个光子。零计数保留，分母下限 1。稀疏计数建议用 Poisson 复核。</div>`:''}
    ${cfg.occupied_stop?'<div class="note">已试用跨通道的全零尾边作为当前拟合终点。该边界尚未通过 SET 证实。</div>':''}
    ${t.gate_check.before_peak?'<div class="note warn">当前起点早于 T₂ 前的实测最高道，请检查是否包含上升沿。</div>':''}
    <p class="hint">逐点峰道、逐点峰后和按整组模式都以 T₂ 前首个实测最高道为准。独立寻峰按指定区间搜索；只有选择「邻道支持峰」才据此定位 T₁。T₁ 是拟合首道，模型不强制经过最高点。</p>
    ${cfg.components>1?'<div class="note">振幅以实际窗口首道为基准。即使各分量寿命不变，改变起点也会影响分量占比和加权寿命。跨像素比较时，请对照“实际拟合起点”图层，并用合适的共用门复核残差。</div>':''}
    <p class="hint">${t.source==='map'?'恢复自已完成的整图，采用该图当时的邻域与设置。':'使用当前设置重新拟合。'} 手填初值时保留分量行号。仅对有效解中的自由参数估计局部标准误。</p>
    <div class="note">采用指数尾拟合，不含仪器响应函数再卷积。引擎与停止原因请以此点记录为准。</div>
    <div class="d-action"><button id="detail-parameters" class="button">参数 CSV</button>
      <button id="detail-trace" class="button">曲线 CSV</button>
      <button id="detail-zip" class="button primary">曲线＋参数 ZIP</button></div>`,true);
  for(const [id,type] of [['detail-parameters','parameters'],['detail-trace','trace'],['detail-zip','trace_bundle']]){
    $(id).disabled=!!app.job;click(id,()=>download(type,0));
  }
});

function settings() {
  modal('工作台设置',`<h3>本机拟合引擎</h3>
    ${menu('iss-settings','sliders','ISS VistaVision Tail',app.ws.engines?.enabled?'本次会话已启用 · 管理或停用':'未启用 · 选择本机原厂组件目录')}
    <h3>实验性分析</h3>
    <label class="toggle"><input id="experiment" type="checkbox" ${app.ws.experimental?'checked':''} ${app.ws.has_trace?'':'disabled'}>启用光子到达时间与相量图</label>
    <p class="hint" style="margin-top:10px">基于当前通道的原始计数，无需指数拟合。包括平均到达时间、标准差和采集窗一次谐波 G / S。未校正背景、IRF 或实际重复周期，不能直接解释为寿命。</p>
    <div class="separator"></div>
    <h3>计算环境</h3>
    ${table([['工作台','PL1 Process '+app.meta.version],['可用后端',app.meta.cuda?'CPU + CUDA':'CPU'],['GPU 自检',app.meta.cuda_note]])}
    <p class="hint">软件仅在本机的 127.0.0.1 运行。正常退出后，临时目录中的工作副本会清除。请先导出结果。</p>
    <div class="d-action"><button class="text-btn" id="quit">退出程序</button><div class="grow"></div><button class="button primary" id="apply-settings">应用设置</button></div>`);
  click('iss-settings',engineDialog);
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
function cudaHelp(){
  return `<h3>CUDA · 为当前整图逐像素拟合加速</h3>
    <div class="trial-row cuda-links">
      <a class="button primary" id="cuda-download" href="https://github.com/Mr-NuLl-01/PL1_Process/archive/refs/heads/main.zip" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">GitHub 下载 CUDA 源码包</a>
      <a class="button" id="release-page" href="https://github.com/Mr-NuLl-01/PL1_Process/releases" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">版本发布页</a>
    </div>
    <p class="hint">下载 main 分支最新源码，含安装脚本，不是预装 CUDA 的 EXE。只有点击后才访问 GitHub，不会上传采集数据。</p>
    <p class="hint">当前检测：${htmlEscape(app.meta.cuda_note)}。可直接在工作台的“设置”里查看 GPU 自检。</p>
    <p>Windows 便携版只含 CPU 运行时。若要用 NVIDIA 显卡，请解压同版本的<strong>源码包</strong>，安装兼容 CUDA 12 的 NVIDIA 驱动及 64 位 Python 3.12。先运行 <b>start_windows.cmd</b>，再从文件菜单退出工作台。运行 <b>install_cuda12.cmd</b>，按 Y 联网安装 CuPy 与 CUDA 12 用户态依赖。通过自检后再次运行 <b>start_windows.cmd</b>。</p>
    <p>在左侧“计算后端”选 <b>CUDA · GPU</b> 或“自动”，点击<b>拟合全图</b>。这会并行求解当前单张图、当前通道的各像素，不是多文件批处理。看底栏“全图 CUDA”核实实际后端。CPU 仍负责读取、峰门、初值、质量筛查和导出；一个点通常不值得承担 GPU 调度开销。</p>
    <div class="note">显式选择 CUDA 出错会报错；自动模式可回退到 CPU。没有兼容驱动、自检没通过或只打开便携包时，CUDA 不可选。不要把 CuPy 安装进便携包，也不要混装多个 CUDA 版本。</div>`;
}
click('cuda-guide',()=>modal('计算后端与 CUDA',cudaHelp(),true));
function help(){
  modal('使用提示',`
    <h3>01　打开与选点</h3>
    <p>打开一份原始文件，可同时选择同名 SET。左图是当前通道全时间窗内的光子总数。点击地图或用方向键换点；按住 Shift 拖动框选，曲线会汇总选区内所有像素。选区不会裁剪全图拟合。</p>
    <p>多帧文件先选采集帧，切换前请保存结果。拖入 TXT 可看分布或重拟合 Measured；原 Fitted、Residual、IRF 只作对照。标签横轴和实际采样宽度可能不同，先核对单位。</p>
    <h3>02　引擎与时间窗</h3>
    <p>默认使用 Native、1 × 1 单像素、实测加权 WLS 和联合背景。选代表点后拖动蓝线或直接输入 ns。实际边界取最近的原始 ADC 道，T₁ 含、T₂ 不含。全图沿用同一时间窗。Native 支持短末组，切换 Res 后按实际组宽计数。Native 的 CPU 和 CUDA 在「参数范围与计算后端」中选择。</p>
    <p>使用 ISS VistaVision Tail 时，点击「配置 ISS」，选择你有权使用且信任的本机原厂组件目录，确认后启用，再将拟合引擎切为 ISS。启用只在本次会话生效，安装路径不写入工作区。启用失败时不会自动改用 Native。</p>
    <p>可选目录为与程序同级的 engines/ISS/。Windows x64 需要 .NET Framework 4.x。配置窗口列出必要文件，建议选择合法的完整安装，其他同版本依赖也可能需要。详见随包 docs/engines.md。</p>
    <p>自动寿命范围为 0.1 个分组宽度至窗口时长的 20 倍。手动上下限优先，可切换旧版范围。初值与 Fix 默认收起。</p>
    <p>ISS 仅支持 CPU、实测加权 WLS、手动共用窗和固定 1–3 指数。窗口两端均需对齐 ADC 完整组。点击「对齐完整组」查看向内调整的实际时间，确认后才会改变端点。支持联合或固定背景、手动初值和寿命范围。不能使用 Fix、暗窗、振幅界限、外推对照及自定义迭代次数。</p>
    <p>在「实验性功能 → 双引擎对照」中可单独计算当前点或整图。点曲线按组中心时间叠加。ISS 原始振幅参考窗内首个最高组，工作台另列换算到窗首的每原生道振幅。整图差值和汇总只比较两边原始有效的共同像素，差值方向为 ISS 减 Native。对照不会替换工作台的结果。</p>
    <p>主图从 ADC 零点固定分组，改变拟合区间不会重新分割实测点。深色短线为辅助均值，点保留各显示组原值。点击“放大”可检查原生道、改变显示组宽、切换每道计数或核对随 T₁ 移动的实际拟合组。残差始终按实际拟合组计算。仅切换视图不改变拟合或 CSV。</p>
    <p>需要逐点跟峰时展开「寻峰与跟峰」。独立寻峰可选原生最高道、固定组最高、邻道支持峰或全图参考附近的最高道。高级跟峰模式下切换 Res 会锁定当前点时间窗，恢复全图共用。</p>
    <h3>03　指定阶数、初值与固定值</h3>
    <p>「显示背景线」在主图与放大图同步。关闭后隐藏绿色虚线、拖柄和短组背景标记，不改变坐标、计数、拟合或科研绘图设置。橙线仍包含背景。打开后可在即时曲线拖绿线固定 B，松手重新试算。整图回放只读。</p>
    <p>主界面选择单、双、三指数后，全图严格使用所选阶数。展开结果表右侧的「初值与 Fix」或「手动初值」分别填写 τ 和振幅。留空时各像素自动估计。Native 可用 Fix 固定单项。收起后手填值继续生效，点「自动初值」清除。振幅以实际空间支持在 T₁ 的每原生道计数表示。Fraction 按 A × τ 计算，Alpha 按 A 计算。</p>
    <p>「实验性功能」内可试用 Poisson BIC 选阶、IRF、联合动力学及扩展诊断。手填初值、固定值和振幅范围只适用于固定阶数，不能同时使用零时刻外推。</p>
    <h3>04　全图与导出</h3>
    <p>Native 会保留求解器返回的有限参数。状态 4 提示参数触界，5 提示分量接近、贡献小或信息矩阵存在问题，6 提示未收敛或目标函数非有限。状态和误差供复核，不用于删除估计。标准误无法计算时单独留空。</p>
    <p>「未收敛·末次迭代」表示显示的是最后一次迭代返回值，可能同时触界或分量退化。全部参数都固定时只评估模型，不计作未收敛。若时间窗过窄，请提高 Res 或手动调整窗口，工作台会保留原始曲线，不自动改写 T₁。</p>
    <p>参数图、直方图和数值导出沿用返回值。没有数值的像素保留位置和诊断，数值表中留空或记作 NaN。色标范围和显示归一化不改动 CSV 或 TIFF；如需归一化数值，导出时单独勾选。</p>
    <p>点击拟合结果图的像素切换「整图」曲线。该曲线用已保存的参数重建，不会被当前设置覆盖；可同时导出参数表和逐道曲线。按 Ctrl + Enter 计算全图；点击右图标题切换寿命、背景、拟合质量或状态码图。方格纹代表该层无数值。两图独立设置色标，直方图在下方切换来源；数值表不因调色而裁剪。</p>
    <h3>05　数值 TIFF 和图件</h3>
    <p>静态 TIFF 可独立导入并分布统计，不含原始衰减。图件设置支持坐标、ROI 裁切、色标或单独色条、扫描尺寸校准和有/无标尺双份导出。高像素 SVG 仍可编辑文字与坐标，图像本体为无损嵌入；小图尽量使用原生矢量。</p>
    <p>点击「FLIM Phasor」或「关联图」进行圈选和回投。寿命 TIFF 仅可计算单指数等效相量。通过「科研绘图」设置图件与输出样式，「工作区」用于保存和恢复设置。</p>
    ${cudaHelp()}
    <div class="note">快捷键：Ctrl + O 打开文件；Shift + 拖动框选；Esc 清除选区；滚轮缩放；点击缩放百分比复位。点击顶部文件名查看采集元数据与失败状态统计。</div>`,true);
}
click('help',help);click('help-menu',help);

let referenceTarget='intensity';
click('compare',()=>{
  const choices=app.ws.metrics.filter(m=>!m.key.includes('__')&&!isCategory(m.key)&&m.key!=='warning_flags'&&!isStale(m.key));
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
  modal('文件',`${menu('file-open','folder','打开数据','TDFlim / SET、单页数值 TIFF 或 TXT')}
    ${menu('file-text','curve','TXT · 曲线与分布','单点重拟合或分布对照，不改变当前地图')}
    ${menu('file-export','download','导出当前结果','图件、数值、直方图、曲线和完整分析包')}
    ${menu('file-about','info','当前文件信息','来源、像素单位、采集参数')}
    ${menu('file-exit','close','退出 PL1 Process','先保存有用结果；不修改原件')}`);
  click('file-open',openDialog);click('file-export',exportDialog);click('file-about',metadata);
  click('file-text',()=>showText());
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
async function phasorDialog(kind='openPhasor') {
  try {
    const phase=await import('./phasor.js');
    await phase[kind]({...workspaceContext(),workspace:app.ws,openRaw:openDialog});
  } catch(e){error(e);}
}
click('tiff-phasor',()=>phasorDialog());
click('flim-phasor',()=>phasorDialog());
click('correlation',()=>phasorDialog('openCorrelation'));
async function experimentMenu() {
  const tiff=!app.ws.has_trace;
  const note=tiff?(app.ws.phasor_block||'用源图的寿命（ns）换算理想等效坐标，可圈选回投，不能还原实测衰减。')
                 :'由 TDFlim 计算 G / S，圈选后在原图定位像素';
  modal('实验性分析',`<p class="hint">进入这些工具不会更改主工作台的阶数。选窗与对照需点击应用后才替换当前设置。</p>
    ${menu('dual-open','compare','双引擎对照 · Native / ISS','同窗叠加曲线，比较原始与统一口径参数，整图差值仅用共同有效像素')}
    ${menu('protocol-open','sliders','选窗、配方与 BIC 选阶'+(tiff?'':' · '+(app.cfg.loss==='measured_wls'?'实测加权 WLS':'Poisson')),'比较时间窗、背景和模型阶数，检查留出光子预测')}
    ${menu('studio','curve','动力学与 IRF','再卷积、ROI 共享寿命与跨帧联合分析')}
    ${menu('exp-diagnostics','chart','扩展诊断','候选解、参数相关、分段偏差和暗窗趋势')}
    ${menu('exp-phasor','chart',tiff?'寿命 TIFF · 单指数等效相量':'FLIM 相量图 · 圈选回投',htmlEscape(note))}
    ${menu('exp-ffs','curve','FFS · 荧光波动','FCS / FCCS / PCH / 扫描 FCS / RICS / N&B')}
    ${menu('exp-moments','grid','快速查看到达统计','在设置中启用未校准的全窗到达时间和相量层')}`);
  $('exp-moments').disabled=tiff;
  $('exp-phasor').disabled=tiff && (app.ws.tiff_kind!=='lifetime'||Boolean(app.ws.phasor_block));
  $('dual-open').disabled=tiff;
  $('protocol-open').disabled=$('studio').disabled=tiff||app.cfg.engine==='iss';
  if(!tiff&&app.cfg.engine==='iss'){
    $('protocol-open').before(Object.assign(document.createElement('p'),{className:'hint',textContent:'选窗与 BIC、独立动力学研究使用 Native。需要时请主动切回 Native。'}));
  }
  $('exp-diagnostics').disabled=tiff||!app.trace;
  click('dual-open',()=>{
    if(!$('controls').checkValidity())return error(new Error('请补全拟合设置后再对照。'));
    readControls(false);
    compareEngines(workspaceContext());
  });
  click('protocol-open',protocolDialog);
  click('studio',()=>openTool('openStudio'));
  click('exp-diagnostics',()=>{
    const t=app.trace;
    if(!t)return;
    modal('扩展诊断',orderDetails(t)+reliabilityDetails(t)+backgroundDetails(t),true);
    if($('trial-choice')){
      const c=t.settings;
      $('trial-choice').disabled=!!c.tau_init?.length||c.amp_min!=null||c.amp_max!=null;
      click('trial-choice',()=>{
        dialog.close();$('model-choice').value=c.model_choice==='bic'?'strict':'bic';paramsChanged();
      });
      click('trial-radius',()=>{
        dialog.close();$('radius').value=c.radius?'0':'2';paramsChanged();
      });
    }
  });
  click('exp-phasor',()=>phasorDialog());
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
  if(isCategory(m.key)||m.key==='warning_flags')$('hist-xmode').options[2].disabled=true;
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
  if(m.key==='tau_export_int')return 'Extrapolated lifetime (ns)';
  if(['tau_amp','tau_int','tiff_lifetime'].includes(m.key))return 'Lifetime (ns)';
  return m.title+(m.units?' ('+m.units+')':'');
}
function figureData(m,slot,format,opts={}) {
  const markers={mark_bad:!!app.markPoor,bad_color:app.badColor||'#ff2d87'};
  const view={...m.view,...opts.view,...markers};
  const display=Object.fromEntries(app.maps.filter(Boolean).map(map=>[map.key,{...map.view,...markers}]));
  return {...pointData(),key:m.key,view,bins:app.histBins,histogram:histSpec(m.key),
          format,display,figure:opts.figure,numeric_normalized:opts.numeric_normalized===true};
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
  if(!app.meta.palettes[lastView.cmap])pal.unshift([lastView.cmap,'当前科研绘图色板']);
  if(!app.meta.palettes[lastView.cmap])pal.unshift([lastView.cmap,'当前科研绘图色板']);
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
  if(['csv','tif'].includes(format))parsed={numeric_normalized:$('ex-numeric-normalize')?.checked===true};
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
    :'CSV 和 TIFF 默认保存原值；只有勾选下方选项才导出归一化数值。图件和直方图各自采用当前设置。';
  if(app.ws.fit?.include_candidates)$('export-tip').textContent+=' 结果图包含未通过筛查的触界或退化候选。';
  if(candidateOf(app.trace))$('export-tip').textContent+=' 当前曲线为异常候选。';
}
function exportDialog(){
  if(!app.maps[0]||app.job||!readControls())return;
  const m=app.ws.meta;
  modal('导出结果'+(m.frame_count>1?' · 第 '+(m.frame+1)+' / '+m.frame_count+' 帧':''),`<label>当前图层<select id="ex-layer"></select></label>
    <p id="export-tip" class="hint" style="margin-top:9px"></p>
    <label><input type="checkbox" id="ex-numeric-normalize">单独归一化数值 CSV / TIFF（0–1）</label>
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
    if(app.meta.open_txt){
      const {name,data}=app.meta.open_txt;
      delete app.meta.open_txt;
      showText([new File([Uint8Array.from(atob(data),c=>c.charCodeAt(0))],name)]);
    }
    setInterval(()=>{if(!app.loading)post('ping').catch(()=>{});},45000);
  } catch(e) {block(e.message);}
}
init();
