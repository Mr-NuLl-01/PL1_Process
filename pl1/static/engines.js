// The component directory is session state. It must never enter a fit
// recipe, the display record or a comparison download.
import {applyStyle,decodeMap,drawMap,mapPoint,num,int,lastIterationOf} from './plots.js';

const $=id=>document.getElementById(id);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
export const engineName=cfg=>cfg?.engine==='iss'?'ISS VistaVision Tail':'Native';

export function issIssues(c){
  const reasons=[];
  if(c.gate_mode!=='manual')reasons.push('需手动共用时间窗');
  if(c.start%c.rebin||c.stop%c.rebin)reasons.push('T₁、T₂ 须对齐完整组');
  if(c.loss!=='measured_wls')reasons.push('仅支持实测加权 WLS');
  if(c.backend!=='cpu')reasons.push('仅支持 CPU');
  if(c.model_choice!=='strict')reasons.push('需指定固定阶数');
  if(c.background_start!=null||c.background_stop!=null)reasons.push('不支持参考暗窗');
  if(c.export_axis)reasons.push('不支持外推对照层');
  if(c.tau_fix?.some(Boolean)||c.amp_fix?.some(Boolean))reasons.push('不支持 Fix');
  if(c.amp_min!=null||c.amp_max!=null)reasons.push('不支持振幅界限');
  if(c.max_iter!==80)reasons.push('迭代设置须保留默认值 80');
  return reasons;
}

function holdDialog(dialog,locked){
  $('d-close').disabled=locked;
  for(const event of ['cancel','click']){
    if(locked)dialog.addEventListener(event,preventClose,true);
    else dialog.removeEventListener(event,preventClose,true);
  }
}
function preventClose(event){
  if(event.target===event.currentTarget){
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}

export function configureEngine({app,dialog,modal,post,htmlEscape:esc,changed,error}){
  const state=app.ws.engines||{};
  modal('ISS VistaVision Tail',`<section id="iss-config">
    <p>${state.enabled?'本次会话已启用 ISS。':'未启用 ISS，Native 可独立使用。'} 仅使用你有权使用且信任的本机原厂组件，安装目录不写入工作区。</p>
    <label for="iss-directory">VistaVision 组件目录</label>
    <div class="iss-path"><input id="iss-directory" type="text" autocomplete="off" spellcheck="false">
      <button class="button" id="iss-choose">选择目录</button></div>
    <p class="hint">${state.required?.length?'所需文件　'+esc(state.required.join('、')):''}</p>
    ${state.error?`<div class="note warn">${esc(state.error)}</div>`:''}
    <label class="toggle"><input type="checkbox" id="iss-trust">我确认有使用权限，且信任所选目录中的本机 DLL</label>
    <div class="d-action"><button class="button" id="iss-disable" ${state.enabled?'':'hidden'}>停用 ISS</button>
      <button class="button primary" id="iss-enable" disabled>本次会话启用</button></div>
  </section>`,true);
  const path=$('iss-directory'),trust=$('iss-trust'),enable=$('iss-enable');
  path.value=state.directory||state.default_directory||'';
  const refresh=()=>{enable.disabled=!trust.checked||!path.value.trim();};
  path.oninput=()=>{trust.checked=false;refresh();};
  trust.onchange=refresh;
  async function action(kind){
    const root=$('iss-config');
    const controls=root.querySelectorAll('button,input');
    $('dialog-error').textContent='';
    holdDialog(dialog,true);
    for(const el of controls)el.disabled=true;
    try{
      const data=await post('engines',{action:kind,...(kind==='enable'?
        {directory:path.value.trim(),confirmed:trust.checked}:{})});
      if(kind==='choose'){
        if(data.directory){path.value=data.directory;trust.checked=false;}
        return;
      }
      app.ws.engines=data;
      if(data.error||kind==='enable'&&!data.enabled){
        changed();
        throw Error(data.error||'ISS 未启用，请检查所选目录。');
      }
      dialog.close();
      changed();
    }catch(exc){error(exc);}
    finally{
      holdDialog(dialog,false);
      for(const el of controls)el.disabled=false;
      refresh();
    }
  }
  $('iss-choose').onclick=()=>action('choose');
  $('iss-disable').onclick=()=>action('disable');
  enable.onclick=()=>{if(trust.checked&&path.value.trim())action('enable');};
}

// Never silently move the user's gate or discard constraints on engine choice.
export function alignEngine({app,modal,dialog,htmlEscape:esc},apply){
  const c=app.cfg,ws=app.ws,r=c.rebin;
  const first=c.gate_mode==='manual'?c.start:app.trace?.gate_check.start??app.issStart??c.start;
  const start=Math.ceil(first/r)*r,stop=Math.floor(c.stop/r)*r;
  const issues=issIssues(c);
  const ns=k=>String(Number((k*ws.dt).toPrecision(14)));
  const needed=2*c.components+1+Number(c.background==null);
  const short=(stop-start)/r<needed;
  const single=issues.length===1&&(c.start%r||c.stop%r);
  const changes=[
    c.gate_mode!=='manual'?'改为手动共用时间窗':'',
    c.backend!=='cpu'?'计算后端改为 CPU':'',
    c.loss!=='measured_wls'?'改为实测加权 WLS':'',
    c.model_choice!=='strict'?`固定为 ${c.components} 指数`:'',
    c.background_start!=null?'取消参考暗窗，改为联合估计背景':'',
    c.export_axis?'关闭零时刻外推层':'',
    c.tau_fix?.some(Boolean)||c.amp_fix?.some(Boolean)?'解除 Fix，保留所填初值':'',
    c.amp_min!=null||c.amp_max!=null?'清除振幅界限':'',
    c.max_iter!==80?'恢复迭代默认值 80':'',
  ].filter(Boolean);
  modal('对齐完整组与兼容设置',`<p>从 ADC 第 0 道起，每 ${r} 道一组。仅保留当前窗内的完整组，改动会应用到工作台的${engineName(c)}设置。</p>
    <div class="note">当前　[${first}, ${c.stop}) bin　·　${ns(first)}–${ns(c.stop)} ns<br>
      调整　[${start}, ${stop}) bin　·　${ns(start)}–${ns(stop)} ns</div>
    ${changes.length?`<ul>${changes.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}
    ${short?`<p class="note warn">完整组不足。请先扩大窗口或提高 Res，至少需要 ${needed} 组。</p>`:''}
    <p class="hint">仅更新当前点。已完成的整图保留原设置，需另行计算。</p>
    <div class="d-action"><button class="text-btn" id="iss-back">取消</button>
    <button class="button primary" id="iss-apply" ${short?'disabled':''}>${single?'对齐完整组':'应用兼容设置'}</button></div>`);
  $('iss-back').onclick=()=>dialog.close();
  $('iss-apply').onclick=()=>{
    const locks=a=>a?.map(()=>false)??[];
    dialog.close();
    apply({...c,start,stop,gate_mode:'manual',peak_offset:0,occupied_stop:c.occupied_stop&&stop===c.stop,
      backend:'cpu',loss:'measured_wls',model_choice:'strict',export_axis:false,
      background_start:null,background_stop:null,tau_fix:locks(c.tau_fix),amp_fix:locks(c.amp_fix),
      amp_min:null,amp_max:null,max_iter:80});
  };
}

const rawAt=(raw,key,i)=>Array.isArray(raw?.[key])?raw[key][i]:i===0?raw?.[key]:null;
const value=(v,d=7)=>Number.isFinite(v)?num(v,d):'—';
const diff=(a,b)=>Number.isFinite(a)&&Number.isFinite(b)?a-b:null;

function resultTable(headers,rows,esc){
  return `<table class="analytic"><thead><tr>${headers.map(k=>`<th>${esc(k)}</th>`).join('')}</tr></thead><tbody>${
    rows.map(row=>`<tr>${row.map(v=>`<td>${esc(v??'—')}</td>`).join('')}</tr>`).join('')
  }</tbody></table>`;
}
export function issDetails(t,esc){
  if(!t?.iss)return '';
  const raw=t.iss;
  const rows=Array.from({length:t.settings.components},(_,i)=>[
    i+1,...['tau','amp','fraction'].map(key=>value(rawAt(raw,key,i),9)),
  ]);
  return `<section class="iss-original"><h3>ISS 原始返回</h3>
    <p class="hint">停止原因 ${esc(raw.stop_reason??'—')}　迭代 ${esc(raw.iteration_count??'—')}　χ² ${value(raw.chi_square)}　背景 ${value(raw.background)} 计数/组</p>
    ${resultTable(['分量','τ / ns','振幅 / 组','Fraction 原值'],rows,esc)}
    <p class="hint">原始振幅参考窗内首个最高组。工作台参数统一换算到窗首的每原生道计数。</p>
    ${raw.reason?`<div class="note${raw.comparable?'':' warn'}">${esc(raw.reason)}</div>`:''}</section>`;
}
function status(t){
  const v=t.values;
  const solved=lastIterationOf(t)?'未收敛·末次迭代':v.evaluation_only?'固定模型评估':
    v.converged===true?'已收敛':v.converged===false?'未收敛':'';
  return [v.status,t.reason,solved].filter(x=>x!=null&&x!=='').join(' · ');
}
function pointTable({native,iss},esc){
  const a=native.values,b=iss.values;
  const fields=[['tau_int','强度加权 τᵢ / ns'],['tau_amp','振幅加权 τₐ / ns'],['background','背景 / 道']];
  for(let i=1;i<=native.settings.components;i++)fields.push(
    ['tau_'+i,`τ${i} / ns`],['amp_'+i,`A${i} / 道`],['alpha_'+i,`α${i}`],['fraction_'+i,`f${i}`]);
  const rows=fields.map(([key,label])=>[label,value(a[key]),value(b[key]),
    iss.iss?.comparable===false?'—':value(diff(b[key],a[key]))]);
  return `<h3>窗首统一口径</h3>
    <p class="hint">按两端返回的分量行号显示，未进行物理分量匹配。振幅和背景均为实际空间支持的每原生道计数。</p>
    ${resultTable(['参数','Native','ISS','ISS − Native'],rows,esc)}
    ${issDetails(iss,esc)}`;
}

// Use group-centre time, with no interpolation of missing estimates.
// Break model paths at non-finite values and show measured counts as points.
function overlay(packet,log){
  const {native:a,iss:b}=packet, time=a.time;
  const l=68,r=943,top=23,bottom=229,zero=293;
  const n=time.length;
  if(!n)return '<p class="hint">没有可显示的时间组。</p>';
  const left=time[0],right=time[n-1],xf=t=>l+(t-left)/(right-left||1)*(r-l);
  const transform=y=>log?Math.log10(y):y;
  let hi=0,lo=log?Infinity:0,extent=0;
  for(let j=0;j<n;j++){
    for(const y of [a.obs[j],a.model[j],b.model[j]]){
      if(!Number.isFinite(y)||log&&y<=0)continue;
      lo=Math.min(lo,transform(y));hi=Math.max(hi,transform(y));
    }
    const d=diff(b.model[j],a.model[j]);
    if(d!=null)extent=Math.max(extent,Math.abs(d));
  }
  if(!Number.isFinite(lo))lo=0;
  if(hi===lo)hi=lo+1;
  const yf=y=>bottom-(transform(y)-lo)/(hi-lo)*(bottom-top);
  let lines='',points='';
  const tick=(x,y,str,anchor='end')=>`<text x="${x}" y="${y}" text-anchor="${anchor}">${str}</text>`;
  for(let i=0;i<=4;i++){
    const p=i/4,x=l+(r-l)*p,y=bottom-(bottom-top)*p,v=lo+p*(hi-lo);
    lines+=`<path d="M${l} ${y} H${r} M${x} ${top} V337" stroke="#e0e7f1"/>`+
      tick(l-9,y+4,value(log?10**v:v,4))+tick(x,355,value(left+(right-left)*p,6),'middle');
  }
  for(let i=0;i<n;i++){
    const y=a.obs[i];
    if(Number.isFinite(y)&&Number.isFinite(time[i]))
      points+=`<circle cx="${xf(time[i])}" cy="${log&&y===0?bottom+9:yf(y)}" r="2" fill="#4e658a"/>`;
  }
  function path(values,color,dash='',delta=false){
    let d='',move=true;
    for(let j=0;j<n;j++){
      const v=values[j];
      if(!Number.isFinite(v)||!Number.isFinite(time[j])||(!delta&&log&&v<=0)){move=true;continue;}
      const y=delta?zero-v/(extent||1)*36:yf(v);
      d+=(move?'M':'L')+xf(time[j])+' '+y;
      move=false;
    }
    return `<path d="${d}" stroke="${color}" stroke-width="2" stroke-dasharray="${dash||'none'}" fill="none"/>`;
  }
  const delta=b.model.map((v,j)=>diff(v,a.model[j]));
  return `<svg viewBox="0 0 1000 364" role="img" aria-label="两引擎拟合、实测计数与 ISS 减 Native 的模型差">
    ${lines}${tick(l,14,'计数 / 组','start')}${log?tick(l-9,bottom+12,'0') :''}
    ${points}${path(a.model,'#1964c3')}${path(b.model,'#ca5a0b','7 4')}
    <path d="M${l} ${zero} H${r}" stroke="#9baabc"/>
    ${tick(l-9,zero+3,'Δ') }${tick(l-9,zero-29,value(extent,3))}${tick(l-9,zero+37,value(-extent,3))}
    ${path(delta,'#7652a3','',true)}${tick(995,355,'ns')}</svg>`;
}

function saveCurve({native:a,iss:b}){
  const rows=['group_center_ns,observed_counts,native_model_counts,iss_model_counts,iss_minus_native_counts,iss_reported_model_counts,iss_reported_residual'];
  a.time.forEach((x,i)=>rows.push([x,a.obs[i],a.model[i],b.model[i],diff(b.model[i],a.model[i]),
    b.iss?.model?.[i],b.iss?.residual?.[i]].map(v=>Number.isFinite(v)?v:'').join(',')));
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([rows.join('\r\n')],{type:'text/csv;charset=utf-8'}));
  link.download='PL1_Native_ISS_point.csv';
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
}

export function compareEngines(ctx){
  const {app,modal,dialog,post,error,htmlEscape:esc,engineDialog,changeEngineSettings}=ctx;
  const ws=app.ws,cfg={...app.cfg},origin={...app.point};
  const issues=issIssues(cfg);
  if(!ws.engines?.enabled||issues.length){
    modal('双引擎对照',`<p>两边使用同一个 CPU、WLS、手动共用窗和固定阶数配置。先处理以下设置。</p>
      <div class="note warn">${[!ws.engines?.enabled?'本次会话未启用 ISS':'',...issues].filter(Boolean).map(esc).join('。')}</div>
      <div class="d-action">
        ${!ws.engines?.enabled?'<button id="dual-config" class="button primary">配置 ISS</button>':''}
        ${issues.length?'<button id="dual-align" class="button">查看兼容设置</button>':''}
      </div>`);
    if($('dual-config'))$('dual-config').onclick=engineDialog;
    if($('dual-align'))$('dual-align').onclick=()=>alignEngine(ctx,changeEngineSettings);
    return;
  }
  const side=cfg.radius*2+1;
  modal('双引擎对照 · Native / ISS VistaVision Tail',`<section id="dual">
    <div class="dual-tools">
      <button id="dual-point" class="button primary">对照当前${origin.roi?'选区':'点'}</button>
      <button id="dual-map" class="button">对照全图</button>
      <button id="dual-cancel" class="button danger" hidden>取消计算</button>
      <span id="dual-state" role="status"></span>
      <button id="dual-export" class="button" disabled>导出整图 ZIP</button>
    </div>
    <progress id="dual-progress" max="1" value="0" hidden></progress>
    <div class="note">CPU · 实测加权 WLS · ${cfg.components} 指数 · [${num(cfg.start*ws.dt,8)}, ${num(cfg.stop*ws.dt,8)}) ns ·
      每 ${cfg.rebin} 道一组 · 整图 ${side} × ${side} · 光子阈值 ${cfg.min_counts}。差值均为 ISS − Native。对照结果与工作台分开保存。</div>
    <section id="dual-field" hidden>
      <div id="dual-summary"></div>
      <div class="dual-tiles">${['Native · τᵢ / ns','ISS · τᵢ / ns','差值 · Δτᵢ / ns'].map((title,i)=>
        `<div><h3>${title}</h3><div class="dual-image"><canvas id="dual-canvas-${i}" aria-label="${title}"></canvas></div>
        <div id="dual-value-${i}" class="dual-value"></div></div>`).join('')}</div>
      <p class="hint">前两幅共用色标，差值图仅使用共同有效像素，格纹表示缺值。点击任一图回放该点，整图结果不重算。</p>
    </section>
    <section id="dual-sample" hidden>
      <div class="dual-tools"><h3 id="dual-at"></h3><span class="dual-dot">● 实测</span>
        <b class="dual-a">━ Native</b><b class="dual-b">┅ ISS</b><b class="dual-c">Δ 模型差</b>
        <label class="toggle"><input id="dual-log" type="checkbox" checked>对数</label>
        <button id="dual-csv" class="text-btn">导出点曲线 CSV</button>
      </div>
      <div id="dual-overlay"></div>
      <div id="dual-point-report"></div>
    </section>
  </section>`,true);
  const root=$('dual'),progress=$('dual-progress'),cancel=$('dual-cancel'),message=$('dual-state');
  const pointBtn=$('dual-point'),mapBtn=$('dual-map'),exportBtn=$('dual-export');
  let busy=false,job=null,completed=null,packet=null,maps=[],selected=origin;
  const request=(action,params={})=>post('dual',{action,...params});
  const active=()=>dialog.open&&root.isConnected;
  const canvases=[0,1,2].map(i=>$('dual-canvas-'+i));
  function controls(locked){
    busy=locked;holdDialog(dialog,locked);
    pointBtn.disabled=mapBtn.disabled=locked;
    exportBtn.disabled=locked||completed==null;
    $('dual-csv').disabled=locked||!packet;
  }
  function renderPoint(result,p){
    packet=result;
    const {native,iss,summary:s}=result;
    $('dual-sample').hidden=false;
    $('dual-at').textContent=p.roi?'选区光子和':`X ${p.x}　Y ${p.y}`;
    $('dual-overlay').innerHTML=overlay(result,$('dual-log').checked);
    $('dual-point-report').innerHTML=`<p>${int(s.n)} 个比较组　RMSE ${value(s.rmse)}　最大绝对差 ${value(s.max_abs)} 计数/组</p>
      ${s.warning?`<div class="note warn">${esc(s.warning)}</div>`:''}
      ${resultTable(['引擎','状态'],[['Native',status(native)],['ISS',status(iss)]],esc)}
      ${pointTable(result,esc)}`;
  }
  $('dual-log').onchange=()=>{if(packet)$('dual-overlay').innerHTML=overlay(packet,$('dual-log').checked);};
  $('dual-csv').onclick=()=>{if(packet)saveCurve(packet);};
  function drawComparison(){
    if(!active()||!maps.length)return;
    const state={ws,zoom:1,point:selected,radius:cfg.radius,markPoor:false};
    maps.forEach((m,i)=>{
      const geo=drawMap(canvases[i],m,state);
      $('dual-value-'+i).textContent=`(${selected.x}, ${selected.y})　${value(m.data[selected.y*ws.width+selected.x])} ns`;
      canvases[i].onclick=e=>{
        if(busy||completed==null)return;
        const p=mapPoint(geo,e.offsetX,e.offsetY);
        if(p)inspect(p,completed);
      };
    });
  }
  function renderMaps(result){
    const s=result.summary;
    const list=['native','iss','delta'].map(k=>decodeMap(result.maps[k]));
    const valid=list.slice(0,2).filter(m=>m.histogram.n);
    let lo=valid.length?Math.min(...valid.map(m=>m.histogram.min)):0;
    let hi=valid.length?Math.max(...valid.map(m=>m.histogram.max)):1;
    if(!(hi>lo)){lo-=.5;hi+=.5;}
    const h=list[2].histogram,range=Math.max(Math.abs(h.min||0),Math.abs(h.max||0))||1;
    list.forEach((m,i)=>applyStyle(m,i===2?
      {mode:'manual',vmin:-range,vmax:range,cmap:'balance'}:
      {mode:'manual',vmin:lo,vmax:hi,cmap:'inferno'},app.meta.palettes));
    maps=list;selected={x:origin.x,y:origin.y};
    $('dual-field').hidden=false;
    $('dual-summary').innerHTML=`<p>共同有效 ${int(s.n)} / ${int(s.total)}　Native 有效 ${int(s.native_valid)}　ISS 有效 ${int(s.iss_valid)}</p>
      <p>平均差 ${value(s.bias)}　MAE ${value(s.mae)}　RMSE ${value(s.rmse)}　最大绝对差 ${value(s.max_abs)} ns</p>
      ${s.warning?`<div class="note warn">${esc(s.warning)}</div>`:''}`;
    drawComparison();
  }
  async function execute(label,action){
    if(busy||!active())return;
    $('dialog-error').textContent='';message.textContent=label;controls(true);
    try{await action();}
    catch(exc){message.textContent='操作未完成';error(exc);}
    finally{
      progress.hidden=cancel.hidden=true;
      controls(false);
    }
  }
  function inspect(p,replay=null){
    execute('正在读取两条曲线…',async()=>{
      packet=null;$('dual-sample').hidden=true;
      const result=await (replay==null?request('point',{point:p,settings:cfg}):request('replay',{job:replay,point:p}));
      if(!active())return;
      selected=p;drawComparison();renderPoint(result,p);
      message.textContent=replay==null?'当前点对照完成':'已回放整图结果';
    });
  }
  pointBtn.onclick=()=>inspect(origin);
  cancel.onclick=async()=>{
    if(job==null||cancel.disabled)return;
    cancel.disabled=true;message.textContent='正在取消…';
    try{await request('cancel',{job});}
    catch(exc){if(active()){error(exc);cancel.disabled=false;}}
  };
  mapBtn.onclick=()=>execute('开始整图对照…',async()=>{
    maps=[];completed=null;packet=null;
    $('dual-field').hidden=$('dual-sample').hidden=true;
    let result=await request('map',{settings:cfg});
    job=result.job;
    progress.hidden=cancel.hidden=cancel.disabled=false;
    try{
      while(result.stage==='running'){
        progress.max=result.total||1;progress.value=result.done||0;
        if(!cancel.disabled)message.textContent=`已处理 ${int(result.done)} / ${int(result.total)}`;
        await delay(400);
        result=await request('progress',{job});
      }
      if(result.stage==='done'){
        completed=job;renderMaps(result);message.textContent='整图对照完成';
      }else if(result.stage==='cancelled')message.textContent='已取消';
      else throw Error(result.error||'整图对照未完成');
    }finally{
      const pending=job;job=null;
      if(result.stage==='running'&&pending!=null)await request('cancel',{job:pending});
    }
  });
  exportBtn.onclick=()=>execute('正在导出…',async()=>{
    const file=await post('dual-export',{job:completed},null,true);
    message.textContent='已交给浏览器保存 · '+file;
  });
  const observer=new ResizeObserver(drawComparison);
  observer.observe(root);
  function abandon(){
    if(job!=null)request('cancel',{job}).catch(error);
  }
  window.addEventListener('pagehide',abandon);
  dialog.addEventListener('close',()=>{
    observer.disconnect();
    window.removeEventListener('pagehide',abandon);
    abandon();
  },{once:true});
}
