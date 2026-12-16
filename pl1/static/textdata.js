// A TXT is neither a rectangular map nor a calibrated IRF. Keep its file,
// controls and result local to this dialog. No localStorage or path lookup.
const ink='#26344e', muted='#5a6a86', grid='#e4eaf2', blue='#3850c2',
  teal='#087d73', orange='#cf591d', plum='#89529d', gold='#9c6815';
const fmt=(v,p=5)=>Number.isFinite(v)?String(+v.toPrecision(p)):'—';
const ns='http://www.w3.org/2000/svg';
const key=(root,id)=>root.querySelector('#txt-'+id);
const bounds=(a,z)=>`[${a}, ${z})`;
const per=(value)=>Number.isFinite(value)?fmt(100*value,4)+'%':'—';

function el(parent,tag,attrs={},text=null){
  const node=document.createElementNS(ns,tag);
  for(const [name,v] of Object.entries(attrs))node.setAttribute(name,v);
  if(text!==null)node.textContent=text;
  parent?.appendChild(node);
  return node;
}
function label(parent,x,y,value,anchor='middle',fill=muted,size=15){
  return el(parent,'text',{x,y,'text-anchor':anchor,fill,'font-size':size},value);
}
function download(data,type,name){
  const url=URL.createObjectURL(new Blob([data],{type}));
  const a=document.createElement('a');
  a.download='PL1_TXT_'+name;
  a.href=url;
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}
async function raster(xml){
  const img=new Image(), url=URL.createObjectURL(new Blob([xml],{type:'image/svg+xml'}));
  try{
    img.src=url;
    await img.decode();
    const c=document.createElement('canvas');c.width=2700;c.height=1350;
    c.getContext('2d').drawImage(img,0,0,c.width,c.height);
    const out=await new Promise(resolve=>c.toBlob(resolve,'image/png'));
    if(!out)throw Error('PNG 导出失败，请先保存 SVG。');
    return out;
  }finally{URL.revokeObjectURL(url);}
}
function tableCSV(items,unit){
  const lines=[];
  for(const [i,d] of items.entries()){
    const table={...d.columns,...d.derived,...d.refit?.table};
    // Header names are from the parser's allowlist, never user file names.
    const header=Object.keys(table), cols=Object.values(table);
    if(unit)header[0]='X-Value ('+unit+')';
    const prefix=items.length>1?['series']:[];
    if(!i)lines.push([...prefix,...header].join(','));
    for(let j=0;j<d.rows;j++){
      const key=items.length>1?[i?'B':'A']:[];
      lines.push([...key,...cols.map(c=>c[j])].join(','));
    }
  }
  return '\ufeff'+lines.join('\r\n')+'\r\n';
}
function distances(items,unit,includeOverflow=false){
  if(!unit||items.length!==2)return null;
  const [a,b]=items, x=a.columns['X-Value'], y=b.columns['X-Value'];
  if(includeOverflow&&!b.map)return null;
  // A is an exported histogram. B may include finite pixels outside the
  // range of A. Keep those as two separate bins, never at either endpoint.
  const below=includeOverflow?b.map.below:0, above=includeOverflow?b.map.above:0;
  const n=b.total+below+above;
  if(!a.total||!n||x.length!==y.length||x.some((v,i)=>v!==y[i]))return null;
  let total=(below+above)/n,peak=below/n,cumulative=below;
  for(let i=0;i<x.length;i++){
    cumulative+=b.columns.Histogram[i];
    total+=Math.abs(a.derived.probability[i]-b.columns.Histogram[i]/n);
    peak=Math.max(peak,Math.abs(a.derived.cdf[i]-cumulative/n));
  }
  return {total_variation:Math.min(1,total/2),max_abs_cdf:peak};
}
function nearest(xs,x){
  let lo=0,hi=xs.length-1;
  while(lo<hi){const mid=(lo+hi)>>1;if(xs[mid]<x)lo=mid+1;else hi=mid;}
  if(lo&&x-xs[lo-1]<xs[lo]-x)return lo-1;
  return lo;
}
function hasVisiblePair(curves,[left,right]){
  // Nearest neighbours may *both* be outside a drag rectangle. Residuals
  // also have no values outside the gate, despite the full-length X axis.
  return curves.some(c=>{
    let seen=false;
    for(let j=nearest(c.x,left);j<c.x.length&&c.x[j]<=right;j++){
      if(c.x[j]<left||!Number.isFinite(c.y[j]))continue;
      if(seen)return true;
      seen=true;
    }
    return false;
  });
}

// The same vector tree is the interactive plot and the SVG/PNG source.
// Use the original X labels, even when the chosen fit clock is TAC/N.
function plot({curves,xy,zoom,log,gate,read,reset}){
  const L=98,R=859,T=78,B=382,w=R-L,h=B-T;
  let x0=Infinity,x1=-Infinity;
  for(const {x} of curves){x0=Math.min(x0,x[0]);x1=Math.max(x1,x.at(-1));}
  if(zoom)[x0,x1]=zoom;
  const x=x=>L+w*((x-x0)/(x1-x0));
  const inv=x=>x0+((x-L)/w)*(x1-x0);
  let y0=0,y1=0;
  for(const c of curves)for(let j=0;j<c.y.length;j++){
    if(c.x[j]<x0||c.x[j]>x1||c.y[j]==null)continue;
    y0=Math.min(y0,c.y[j]);y1=Math.max(y1,c.y[j]);
  }
  if(y0<0)log=false;
  const trans=log?v=>Math.log1p(v)/Math.LN10:v=>v;
  const reverse=log?v=>Math.expm1(v*Math.LN10):v=>v;
  y0=trans(y0);y1=trans(y1);
  if(y0===y1)y1=1;
  const margin=(y1-y0)*.05;
  y1+=margin;if(y0<0)y0-=margin;
  const y=v=>B-h*((trans(v)-y0)/(y1-y0));
  const svg=el(null,'svg',{xmlns:ns,viewBox:'0 0 900 450',width:900,height:450,
    'font-family':'Segoe UI, Microsoft YaHei UI, Noto Sans CJK SC, sans-serif',
    role:'img','aria-label':xy[1]+' / '+xy[0]});
  el(svg,'rect',{width:900,height:450,fill:'white'});
  let cursor=26;
  for(const c of curves){
    el(svg,'path',{d:`M${cursor},25h25`,stroke:c.color,'stroke-width':3,
      'stroke-dasharray':c.dash||'none'});
    label(svg,cursor+34,30,c.name,'start',ink,16);
    cursor+=Math.max(112,54+10*c.name.length);
  }
  label(svg,L,62,xy[1]+(log?'   ·   log₁₀(1+y)':''),'start',ink,16);
  const ticks=Array.from({length:6},(_,i)=>fmt(x0+(x1-x0)*i/5,5));
  const relative=new Set(ticks).size!==ticks.length;
  label(svg,(L+R)/2,438,xy[0]+(relative?'   ·   刻度为相对 '+x0+' 的增量':''),'middle',ink,16);
  if(gate){
    const a=Math.max(L,x(gate[0])),z=Math.min(R,x(gate[1]));
    if(z>a)el(svg,'rect',{x:a,y:T,width:z-a,height:h,fill:'#edf7f7'});
    label(svg,R,62,gate[2],'end',teal);
  }
  for(let i=0;i<=5;i++){
    const X=L+i*w/5,Y=B-i*h/5;
    el(svg,'path',{d:`M${X},${T}V${B}M${L},${Y}H${R}`,stroke:grid});
    label(svg,X,B+25,relative?fmt((x1-x0)*i/5,5):ticks[i]);
    label(svg,L-10,Y+5,fmt(reverse(y0+i*(y1-y0)/5),4),'end');
  }
  el(svg,'path',{d:`M${L},${y(0)}H${R}`,stroke:'#b2bed0'});
  const clip=el(el(svg,'defs'),'clipPath',{id:'pl1-text-cut'});
  el(clip,'rect',{x:L-1,y:T-1,width:w+2,height:h+2});
  const content=el(svg,'g',{'clip-path':'url(#pl1-text-cut)'});
  for(const c of curves){
    let d='',markers='',open=false;
    const first=nearest(c.x,x0), last=nearest(c.x,x1);
    const dots=last-first<=950;
    for(let j=first;j<=last;j++){
      const v=c.y[j];if(v==null){open=false;continue;}
      const a=x(c.x[j]).toFixed(3),b=y(v).toFixed(3);
      if(!open)d+='M'+a+','+b;
      else if(c.step)d+='H'+a+'V'+b;
      else d+='L'+a+','+b;
      if(dots&&!c.dash)markers+='M'+a+','+b+'h.01';
      open=true;
    }
    if(d)el(content,'path',{d,fill:'none',stroke:c.color,'stroke-width':c.width||2,
      'stroke-linejoin':'round','stroke-linecap':'round','stroke-dasharray':c.dash||'none'});
    if(markers)el(content,'path',{d:markers,stroke:c.color,'stroke-width':3.6,'stroke-linecap':'round'});
  }
  // Pointer interaction is deliberately excluded from the exported figure.
  const guide=el(svg,'g',{class:'txt-guides',visibility:'hidden'});
  const focus=el(guide,'line',{y1:T,y2:B,stroke:'#283c67','stroke-dasharray':'5,4'});
  const selection=el(guide,'rect',{y:T,height:h,fill:'#526cec','fill-opacity':'.16'});
  let start=null;
  const at=e=>Math.min(R,Math.max(L,(e.clientX-svg.getBoundingClientRect().left)*900/svg.getBoundingClientRect().width));
  svg.onpointermove=e=>{
    const a=at(e),t=inv(a);
    guide.setAttribute('visibility','visible');
    focus.setAttribute('x1',a);focus.setAttribute('x2',a);
    if(start!==null){
      selection.setAttribute('x',Math.min(start,a));selection.setAttribute('width',Math.abs(start-a));
    }
    const values=[];
    for(const c of curves){
      if(t<c.x[0]||t>c.x.at(-1))continue;
      const idx=nearest(c.x,t);
      values.push(`${c.name} · #${idx}　${relative?c.x[idx]:fmt(c.x[idx],7)} → ${fmt(c.y[idx],7)}`);
    }
    read(values.join('　 /　 '));
  };
  svg.onpointerdown=e=>{
    if(e.button!==0)return;
    start=at(e);svg.setPointerCapture(e.pointerId);
  };
  svg.onpointerup=e=>{
    if(start===null)return;
    const begin=start,end=at(e);
    start=null;
    if(Math.abs(end-begin)>9){
      const left=inv(Math.min(begin,end)),right=inv(Math.max(begin,end));
      // A sub-pixel zoom must still contain at least two recorded samples.
      if(hasVisiblePair(curves,[left,right]))reset([left,right]);
    }
    selection.setAttribute('width',0);
  };
  svg.onpointercancel=()=>{start=null;selection.setAttribute('width',0);};
  svg.onpointerleave=()=>{if(start===null){guide.setAttribute('visibility','hidden');read('');}};
  svg.ondblclick=()=>reset(null);
  return svg;
}

function number(id,title,value='',min=0,step=1){
  return `<label>${title}<input id="txt-${id}" type="number" min="${min}" step="${step}" value="${value}"></label>`;
}
function choose(id,title,options){
  return `<label>${title}<select id="txt-${id}">${options.map(([v,label])=>
    `<option value="${v}">${label}</option>`).join('')}</select></label>`;
}
function metric(title,value){
  return `<div class="txt-stat"><span>${title}</span><b>${value}</b></div>`;
}
const named=['A','B'];
function histPanel(items){
  const primary=items[0];
  const units=[['','保持原 X · 未标单位'],['ns','已确认：寿命 / ns']];
  if(primary.axis!=='lifetime')units.push(['counts','已确认：光子数 / counts'],['a.u.','已确认：光强 / a.u.']);
  return `<div class="txt-section-head"><h3>原始分布</h3><span class="pill">${items.length} 组</span></div>
    ${items.map((d,i)=>`<div class="txt-box">
       <div><b class="txt-dot txt-${i}">${named[i]}</b>　${d.rows.toLocaleString()} 个 X 位置</div>
       <div class="txt-grid">
        ${metric('频数合计',d.total.toLocaleString())}
        ${metric('首个峰值 X',fmt(d.peak_x,6))}
        ${metric('加权平均 X',fmt(d.weighted_x,6))}
        ${metric('X 间距',d.uniform?fmt(d.step,5):'不等距')}
       </div></div>`).join('')}
    <div class="hint">按原始 X 作图，不重分箱。加权平均由 Σ(X × 频数) / 总频数求得，只概括导出的分布。</div>
    ${primary.unit?'':choose('histunit','X 轴含义',units)}
    <div class="hint">${items.length>1?'叠图前请核对两份资料的含义与单位。分箱宽度不同，建议比较累积分布。':'可同时选择两份同类 TXT 叠图。'}</div>`;
}
function tracePanel(d){
  if(d.fit_block)return `<h3>仅查看</h3><div class="note warn">${d.fit_block}</div>`;
  const [a,z]=d.measured_span, edge=a!==0||z!==d.rows;
  const original=d.reference?.display_span;
  return `<div id="txt-fit-controls">
      <div class="txt-section-head"><h3>重拟合实测计数</h3><span class="pill">Measured</span></div>
      <div class="txt-grid txt-asym">
        ${choose('unit','X 单位',d.unit?[[d.unit,d.unit]]:[['','请选择'],['ns','ns'],['ps','ps'],['us','µs']])}
        ${choose('clock','道宽换算',[['spacing','相邻点距 · N−1'],['tac','整段 TAC · N']])}
      </div>
      <div class="hint" id="txt-dt"></div>
      <label class="toggle txt-confirm" ${edge?'':'hidden'}><input id="txt-exclude" type="checkbox">已核对：首尾 0.1 为占位，叠图与拟合时排除</label>
      <div class="txt-grid">
        ${choose('k','指数项',[['1','单指数'],['2','双指数'],['3','三指数']])}
        ${choose('choice','阶数策略',[['strict','固定阶数'],['bic','同窗择优']])}
      </div>
      ${choose('loss','拟合目标',[['poisson','Poisson · 计数似然'],['measured_wls','实测加权 · 1 / max(y,1)']])}
      ${choose('gate','起点策略',[['local_after','峰后一道'],['local_peak','从峰道起'],['manual','手动输入']])}
      <div class="txt-grid">
        ${number('a','起点 · 含',d.peak??a,a)}
        ${number('z','终点 · 不含',z,a+1)}
      </div>
      ${original?`<button class="text-btn" id="txt-original">套用 Fitted 显示区 ${bounds(...original)}</button>`:''}
      ${choose('bg','常背景 B',[['joint','同窗估计'],['fixed','指定每行期望值'],['window','独立暗窗']])}
      <div id="txt-fixed" hidden>${number('b','固定 B · counts / 行',0,'0','any')}</div>
      <div class="txt-grid" id="txt-dark" hidden>
        ${number('dark-a','暗窗起点 · 含','',a)}
        ${number('dark-z','暗窗终点 · 不含','',a+1)}
      </div>
      <button class="button primary" id="txt-fit">重拟合 Measured</button>
      <div class="hint" id="txt-why"></div>
    </div>`;
}

function toolbar(d){
  if(d.kind==='histogram'){
    return choose('mode','',[['count','原始频数'],['probability','单箱概率'],['cdf','累计概率']]);
  }
  const traces=[['measured','实测曲线'],['residual','PL1 残差 · 计数']];
  if(d.reference)traces.push(['vendor','原 Residual'],['irf','原 IRF'],['fitted','原 Fitted']);
  const r=d.reference;
  const caution=!r?'':r.fitted_to_measured_peak>10?'原 Fitted 峰值偏高':
    r.matching!==r.tested?'原残差不一致':'设备列仅供对照';
  return choose('mode','',traces)+`<label class="toggle" id="txt-log-opt"><input id="txt-log" type="checkbox" checked>对数</label>
    <label class="toggle" id="txt-ref-opt" ${r?'':'hidden'}><input id="txt-ref" type="checkbox">叠加原 Fitted</label>
    ${caution?`<span class="pill warm">${caution}</span>`:''}`;
}
function fitInfo(f){
  if(!f)return '';
  const v=f.values,c=f.settings,g=f.gate_check;
  if(!v.valid)return `<div class="note warn">未报告寿命 · ${f.reason}（状态 ${v.status}）</div>`;
  const wls=c.loss==='measured_wls', delta=f.reference_delta;
  return `<div class="txt-out-head"><span class="pill ok">${v.used_components} 阶</span>
    实际区间 ${bounds(g.start,g.stop)}　 ·　Δt = ${fmt(c.dt_ns,7)} ns　
    ${v.max_relative_se==null?'<span class="pill warm">标准误缺失</span>':v.max_relative_se>=.5?'<span class="pill warm">寿命弱约束</span>':''}</div>
    <div class="txt-stats">
      ${metric('振幅加权 / ns',fmt(v.tau_amp,6))}
      ${metric('强度加权 / ns',fmt(v.tau_int,6))}
      ${metric('B / 行',fmt(v.background,5))}
      ${metric(wls?'WLS / 自由度':'D / 自由度',fmt(wls?v.wls_reduced:v.quality))}
    </div>
    <table class="analytic"><thead><tr><th>分量</th><th>τ / ns</th><th>标准误 / ns</th><th>振幅 A</th><th>积分占比</th></tr></thead>
      <tbody>${Array.from({length:v.used_components},(_,j)=>j+1).map(i=>`<tr><td>${i}</td>
      <td>${fmt(v['tau_'+i],6)}</td><td>${fmt(v['tau_se_'+i])}</td><td>${fmt(v['amp_'+i],6)}</td>
      <td>${per(v['fraction_'+i])}</td></tr>`).join('')}</tbody></table>
    <div class="hint">末道模型 ${fmt(f.background_check.end_expected)}，其中剩余信号 ${fmt(f.background_check.end_signal)} counts。${g.before_peak?'起点早于 T₂ 前的实测最高道，请检查上升沿。':''}</div>
    ${delta?`<div class="hint">原 Fitted 对照区 ${bounds(...delta.span)}：最大绝对差 ${fmt(delta.max_abs,6)}，RMSE ${fmt(delta.rmse,6)}。仅比较两条曲线原值，不代表拟合优度。</div>`:''}
    ${f.comparison?`<details class="txt-aux"><summary>导出轴对照 · 仅供复核</summary>
      <div class="hint">首行外推、按端点标记的强度加权寿命 ${fmt(f.comparison.tau_export_int,7)} ns。快慢分量振幅比因外推改变 ${fmt(f.comparison.span_decades,4)} 个数量级，对短寿命尤其敏感，不是另一项实测值。</div>
    </details>`:''}`;
}


export function openText(ctx,files=[]){
  ctx.modal('TXT · 曲线与分布',`<section id="txt-panel">
    <div class="txt-line">
      <input id="txt-files" type="file" accept=".txt" multiple hidden>
      <button class="button primary" id="txt-open">选择 TXT</button>
      <span id="txt-name">可打开一条实测曲线，或同时选一至两份分布。</span>
      <div id="txt-exports" hidden>导出
        ${['csv','json','svg','png'].map(k=>`<button id="txt-${k}" class="button">${k.toUpperCase()}</button>`).join('')}
      </div>
    </div>
    <div id="txt-message" role="status"></div>
    <div id="txt-empty">
      <div><span class="pill">单点 TRPL</span><h3>复核单条曲线</h3>
        <div class="hint">X-Value、Measured，或 Time (ns)、Counts。设备一并导出的 Fitted、Residual、IRF 可单独查看，不参与求解。</div></div>
      <div><span class="pill ok">直方图</span><h3>比较两次分布</h3>
        <div class="hint">X-Value、Histogram。保留原始分箱位置；也可叠加工作台中已打开的寿命或强度图的数值分布。</div></div>
    </div>
    <div id="txt-body" hidden>
      <div class="txt-chart">
        <div class="txt-line">
          <div id="txt-toolbar"></div><button class="text-btn" id="txt-reset">复原横轴</button>
        </div>
        <div id="txt-plot"></div>
        <div id="txt-read" class="hint"></div>
        <div id="txt-result" aria-live="polite"></div>
        <div id="txt-warnings" class="note" hidden></div>
      </div>
      <div id="txt-sidebar"></div>
    </div>
    <div id="txt-foot" class="hint">本窗口不替换工作台地图。关闭或换文件将清空 TXT 结果，需保留时请先导出。每份上限 8 MiB、65,536 行。</div>
  </section>`,true);
  const root=document.querySelector('#txt-panel'),dialog=root.closest('dialog');
  const get=id=>key(root,id),val=id=>get(id)?.value;
  let inputs=[],items=[],ticket=0,zoom=null;
  dialog.addEventListener('close',()=>{
    if(!dialog.open){++ticket;items=[];inputs=[];root.remove();}
  },{once:true});
  const valid=t=>ticket===t&&root.isConnected&&dialog.open;
  function message(s='',bad=false){
    get('message').textContent=s;get('message').classList.toggle('txt-error',bad);
  }
  function request(file,spec){
    const headers=spec?{'X-PL-Spec':encodeURIComponent(JSON.stringify(spec))}:{};
    return ctx.post('text',{},{body:file,headers});
  }
  function displayUnit(){return items[0]?.unit||val('histunit')||val('unit')||'';}
  function paint(){
    const d=items[0],mode=val('mode'), unit=displayUnit();
    const x=d.columns['X-Value'], f=d.refit, curves=[];
    let gate=null,log=false,axis='X'+(unit?' / '+unit:''),label='';
    if(d.kind==='histogram'){
      label={count:'频数',probability:'单箱概率',cdf:'累计概率'}[mode];
      for(const [i,doc] of items.entries()){
        curves.push({x:doc.columns['X-Value'], y:mode==='count'?doc.columns.Histogram:doc.derived[mode],
          name:doc.map?'B · '+(doc.map.synthetic?'示例 · ':'')+doc.map.label:named[i]+' · TXT',
          color:i?orange:blue,step:mode==='cdf'});
      }
    }else{
      const c=d.columns;
      axis=(unit?'时间标签 / '+unit:'X · 原始标签');
      get('log-opt').hidden=!['measured','irf','fitted'].includes(mode);
      get('ref-opt').hidden=!d.reference||mode!=='measured';
      log=!get('log-opt').hidden&&get('log').checked;
      if(mode==='measured'){
        label='实测 / counts';
        // Keep every source number in JSON/CSV. Do not visually join the
        // confirmed display sentinels to valid measurements or model tails.
        const mask=(y,range)=>range&&get('exclude')?.checked?
          y.map((v,j)=>j>=range[0]&&j<range[1]?v:null):y;
        curves.push({name:'Measured',x,y:mask(c.Measured,d.measured_span),color:blue,width:1.5});
        if(get('ref').checked)curves.push({name:'原 Fitted · 仅对照',x,
          y:mask(c.Fitted,d.reference.display_span),color:plum,dash:'6,5'});
        if(f?.values.valid){
          curves.push({name:'PL1',x,y:f.table.PL1_counts,color:orange,width:2.7});
          curves.push({name:'常背景 B',x,y:f.table.PL1_counts.map(n=>n===null?null:f.values.background),
            color:teal,dash:'4,5'});
        }
      }else if(mode==='residual'){
        label='实测 − PL1 / counts';
        curves.push({name:'PL1 残差',x,y:f.table.PL1_residual_counts,color:teal});
      }else{
        const k={irf:'IRF',fitted:'Fitted',vendor:'Residual'}[mode];
        label='设备原值 · 未换算';
        curves.push({name:k+' · 仅对照',x,y:c[k],color:mode==='irf'?gold:plum});
      }
      if(f?.values.valid&&['measured','residual'].includes(mode)){
        const {start:a,stop:z}=f.gate_check;
        gate=[x[a],x[z]??x.at(-1),'PL1　'+bounds(a,z)];
      }
    }
    const read=s=>{get('read').textContent=s||'悬停读数 · 拖选横轴放大 · 双击复原。序号从 0 开始。';};
    if(zoom&&!hasVisiblePair(curves,zoom))zoom=null;
    read('');
    get('plot').replaceChildren(plot({curves,xy:[axis,label],zoom,log,gate,read,reset:z=>{zoom=z;paint();}}));
    get('reset').disabled=!zoom;
  }
  function warn(d){
    const panel=get('warnings'),r=d.reference;
    const checks=[];
    if(r)checks.push(r.tested?`在 Measured ≥ 1 且 Residual ≠ 0 的对照点中，${r.matching} / ${r.tested} 与 (Measured − Fitted) / √Measured 吻合。`:
      '没有足够的非零原残差供核对。');
    const warnings=[...d.warnings,...checks];
    panel.hidden=!warnings.length;
    panel.classList.toggle('warn',Boolean(r&&r.matching!==r.tested));
    panel.replaceChildren(...warnings.map(text=>{
      const p=document.createElement('div');p.textContent=text;return p;
    }));
  }
  function showHistogram(){
    const d=items[0], previousUnit=displayUnit();
    const compare=items[1]?.map;
    get('sidebar').innerHTML=histPanel(items)+(inputs.length===1?`
      <div class="txt-box" id="txt-map-box">
        <div class="txt-section-head"><h3>对照工作台地图</h3>
          ${ctx.synthetic?'<span class="pill warm">合成示例</span>':''}</div>
        <label>图层 · 仅同一单位<select id="txt-layer"></select></label>
        <button id="txt-compare" class="button">叠加地图分布</button>
        <div id="txt-map-hint" class="hint"></div>
      </div>`:'');
    if(get('histunit'))get('histunit').value=previousUnit;
    const layer=get('layer');
    if(layer){
      const unit=displayUnit();
      const choices=ctx.layers.filter(m=>m.units===unit);
      for(const m of choices)layer.add(new Option(m.label+' / '+m.units,m.key));
      layer.disabled=!choices.length||Boolean(compare);
      if(compare)layer.value=compare.layer;
      get('compare').disabled=!choices.length&&!compare;
      get('compare').textContent=compare?'取消叠加':ctx.synthetic?'叠加合成示例分布':'叠加地图分布';
      get('map-hint').textContent=!unit?'请先确认 TXT 的 X 轴含义。':!choices.length?
        '当前没有同单位图层。请先导入对应数值 TIFF 或完成整图拟合。':
        '按原始单位统计整幅图，不应用显示裁切、色标范围或归一化。不改变地图和拟合。';
      get('compare').onclick=async()=>{
        const t=++ticket;
        message();
        if(compare){items.length=1;showHistogram();return;}
        layer.disabled=get('compare').disabled=true;
        try{
          const b=await request(inputs[0],{action:'compare',key:layer.value,epoch:ctx.epoch,rev:ctx.rev,unit});
          if(!valid(t))return;
          if(b.grid_sha256!==d.sha256)throw Error('TXT 内容已改变，请重新打开。');
          items[1]=b;
          showHistogram();
        }catch(e){
          if(valid(t)){layer.disabled=get('compare').disabled=false;message(e.message,true);}
        }
      };
    }
    if(get('histunit'))get('histunit').onchange=()=>{
      ++ticket;message();items.length=inputs.length;showHistogram();
    };
    get('result').innerHTML=compare?`<div class="txt-out-head"><span class="pill ok">B · 全图</span>
      ${compare.pixels.toLocaleString()} 个像素，单位 ${compare.units}，按 [Xᵢ, Xᵢ₊₁) 分箱，末箱只含最后的 X。</div>
      <div class="txt-stats">${metric('入箱',compare.binned.toLocaleString())}
        ${metric('非有限',compare.nonfinite.toLocaleString())}${metric('小于首 X',compare.below.toLocaleString())}
        ${metric('大于末 X',compare.above.toLocaleString())}</div>
      <div class="hint">${compare.binned?'概率以入箱数为分母。':'没有入箱像素，概率不显示。'}两侧越界不挤入端点。请核对原设备使用的分箱规则。</div>`:'';
    const overflow=compare&&(compare.below||compare.above);
    function addDistance(id,title,diff){
      if(diff)get('result').insertAdjacentHTML('beforeend',`<div id="${id}" class="txt-out-head">
        <span class="pill">${title}</span>总变差 ${fmt(diff.total_variation)} · 累计概率最大差 ${fmt(diff.max_abs_cdf)}
        <span class="hint">仅描述差异，不作显著性检验。</span></div>`);
    }
    addDistance('txt-distances',overflow?'地图仅入箱 · n='+compare.binned.toLocaleString():'同轴分布',
      distances(items,displayUnit()));
    if(overflow){
      addDistance('txt-all-distances',
        '地图全部有限值 · n='+(compare.pixels-compare.nonfinite).toLocaleString()+' · 含左右越界',
        distances(items,displayUnit(),true));
      get('result').insertAdjacentHTML('beforeend',
        '<div class="hint">TXT 只统计表内频数，原设备是否另外截断了两端未知。</div>');
    }
    paint();
  }


  function showTrace(){
    const d=items[0], [a,z]=d.measured_span;
    const needsConfirm=a!==0||z!==d.rows;
    get('sidebar').innerHTML=tracePanel(d);
    const resOpt=get('mode').querySelector('[value=residual]');
    resOpt.disabled=true;
    const overview=`<div class="txt-out-head"><span class="pill">原始标签</span>${d.rows.toLocaleString()} 行
      · 最大计数道 ${d.measured_max??'—'} · 支持峰 ${d.peak??'—'} · 计数区 ${bounds(a,z)}</div>`;
    get('result').innerHTML=overview;
    if(d.fit_block){paint();return;}
    if(d.reference&&d.x_span[0]===0)get('clock').value='tac';
    get('a').max=z-1;
    get('z').max=z;
    function edited(){
      ++ticket;message();
      delete d.refit;
      resOpt.disabled=true;
      if(val('mode')==='residual')get('mode').value='measured';
      get('result').innerHTML=overview;
      const wls=val('loss')==='measured_wls', auto=val('gate')!=='manual';
      if(wls)get('choice').value='strict';
      get('choice').disabled=wls;
      get('a').disabled=auto;
      if(auto)get('a').value='';
      get('a').placeholder=auto?'自动':'必填';
      get('fixed').hidden=val('bg')!=='fixed';
      get('dark').hidden=val('bg')!=='window';
      const unit=displayUnit(),dt=val('clock')==='tac'?d.tac_step:d.step;
      get('dt').textContent=unit?`Δt = ${fmt(dt*{us:1000,ns:1,ps:.001}[unit],7)} ns。拟合用换算时间，图保留原 X。`:
        '表头未给时间单位。请核对设备刻度，再选择 X 单位。';
      const reason=!unit?'先选 X 单位。':needsConfirm&&!get('exclude').checked?'请先核对首尾 0.1 的含义。':'';
      get('fit').disabled=!!reason;
      get('why').textContent=reason||(wls?'实测权重用固定阶数，不与 Poisson BIC 混用。':'起止道从 0 数；右端不含，自动起点在拟合后显示。');
      paint();
    }
    get('fit-controls').oninput=edited;
    if(get('original'))get('original').onclick=()=>{
      get('gate').value='manual';
      [get('a').value,get('z').value]=d.reference.display_span;
      edited();
    };
    get('fit').onclick=async()=>{
      edited();
      const t=ticket;
      function number(id){
        const e=get(id);
        if(!e.value||!e.checkValidity()){
          e.focus();throw Error(`请填写有效的${e.parentElement.textContent.trim()}。`);
        }
        return e.valueAsNumber;
      }
      get('fit').disabled=true;
      try{
        const spec={unit:val('unit'),clock:val('clock'),exclude_edges:get('exclude').checked,
          components:+val('k'),model_choice:val('choice'),loss:val('loss'),gate_mode:val('gate'),stop:number('z')};
        if(spec.gate_mode==='manual')spec.start=number('a');
        if(val('bg')==='fixed')spec.background=number('b');
        else if(val('bg')==='window'){
          spec.background_start=number('dark-a');spec.background_stop=number('dark-z');
        }
        message('正在用 Measured 重拟合…');
        const fresh=await request(inputs[0],spec);
        if(!valid(t))return;
        if(fresh.sha256!==d.sha256)throw Error('TXT 内容已改变，请重新打开。');
        d.refit=fresh.refit;
        resOpt.disabled=!d.refit.values.valid;
        get('mode').value='measured';
        get('result').innerHTML=fitInfo(d.refit);
        message();
        paint();
      }catch(e){if(valid(t))message(e.message,true);}
      finally{if(valid(t))get('fit').disabled=false;}
    };
    edited();
  }
  function init(){
    const d=items[0];
    get('name').textContent=inputs.map((f,i)=>named[i]+' · '+f.name).join('　 /　 ');
    get('toolbar').innerHTML=toolbar(d);
    get('mode').setAttribute('aria-label','图表内容');
    get('toolbar').onchange=paint;
    get('exports').hidden=get('body').hidden=false;
    get('empty').hidden=true;
    get('reset').onclick=()=>{zoom=null;paint();};
    warn(d);
    if(d.kind==='histogram')showHistogram();else showTrace();
  }
  async function load(list){
    const t=++ticket;
    items=[];inputs=[];zoom=null;
    get('exports').hidden=get('body').hidden=true;
    get('empty').hidden=false;
    for(const id of ['plot','toolbar','sidebar','name','result','warnings','read'])get(id).replaceChildren();
    message('正在读取 TXT…');
    try{
      if(!list.length||list.length>2||list.some(f=>!/\.txt$/i.test(f.name)))
        throw Error('请选择一份 TXT 曲线或一至两份 TXT 分布。');
      if(list.some(f=>!f.size||f.size>8*2**20))
        throw Error('TXT 不能为空，且每份不得超过 8 MiB。');
      const docs=await Promise.all(list.map(f=>request(f)));
      if(!valid(t))return;
      if(docs.length===2){
        if(docs.some(d=>d.kind!=='histogram'))throw Error('只有两份 Histogram 可以叠加；请单独打开 Measured。');
        if(docs[0].unit!==docs[1].unit||docs[0].axis!==docs[1].axis)
          throw Error('X 轴含义或单位标注不同，未直接叠图。请逐份核对。');
      }
      items=docs;inputs=list;
      message();init();
    }catch(e){
      if(valid(t)){items=[];inputs=[];get('body').hidden=get('exports').hidden=true;
        get('empty').hidden=false;message(e.message,true);}
    }
  }
  function exportData(type){
    if(!items.length)return;
    const base=items[0].kind+(items[0].refit?'_refit':'');
    if(type==='csv')return download(tableCSV(items,displayUnit()),'text/csv;charset=utf-8',base+'.csv');
    if(type==='json')return download(JSON.stringify({unit:displayUnit()||null,series:items,
      histogram_difference:distances(items,displayUnit()),
      histogram_difference_with_overflow:distances(items,displayUnit(),true),
      ...(items[1]?.map?{comparison_basis:{
        reference:'reported TXT frequencies only; truncation unknown',
        histogram_difference:'map in-range only',
        histogram_difference_with_overflow:'all finite map pixels; two extra bins; no TXT mass assumed outside reported table'
      }}:{})},null,2),
      'application/json;charset=utf-8',base+'.json');
    const clone=get('plot').firstElementChild.cloneNode(true);
    clone.querySelector('.txt-guides')?.remove();
    const text=new XMLSerializer().serializeToString(clone), fig=base+'_'+val('mode');
    if(type==='svg')return download(text,'image/svg+xml',fig+'.svg');
    const t=ticket;
    raster(text).then(blob=>{if(valid(t))download(blob,'image/png',fig+'.png');})
      .catch(e=>{if(valid(t))message(e.message,true);});
  }
  for(const k of ['csv','json','svg','png'])get(k).onclick=()=>exportData(k);
  get('open').onclick=()=>get('files').click();
  get('files').onchange=()=>{
    const list=[...get('files').files];get('files').value='';
    if(list.length)load(list);
  };
  if(files.length)load([...files]);
}

