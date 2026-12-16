// Time-domain studies use a common explicit gate and one trace per pixel.
const el=id=>document.getElementById(id);
function download(file,data,type='application/json'){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([data],{type}));
  a.download=file;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}
async function read(id){
  const f=el(id).files[0];
  if(!f||f.size>120*1024)throw Error('请选小于 120 KiB 的 JSON 记录');
  return JSON.parse(await f.text());
}

export function openStudio(ctx){
  const {app,dialog,modal,post,num,htmlEscape,applyControls,updateLayerList,refreshMap}=ctx;
  const ws=app.ws,c=app.cfg,p=app.point,f=ws.meta.frame+1;
  const [x,y,X,Y]=p.roi||[p.x,p.y,p.x,p.y];
  const active=ws.meta.active_bins||[0,ws.n];
  const field=(name,label,value,min,max,step=1)=>`<label>${label}<input type="number" id="ks-${name}" value="${value}" min="${min}" max="${max}" step="${step}" required></label>`;
  const t1=app.trace?.gate_check?.start??c.start;
  modal('动力学与工作区',`<section id="kinetics">
    <div class="ks-head"><strong>${p.roi?'ROI 共享参数':'单像素分析'} · ${(X-x+1)*(Y-y+1)} 像素</strong>
    <span>通道 ${ws.channel+1}　帧 ${f}　${num(ws.dt,6)} ns / 道</span></div>
    <p class="hint">共同窗 [T₁, T₂) · 原生道。各帧、各像素独立估计振幅和背景，只共享动力学参数。CPU Poisson 固定阶数。请先核对位置配准和共同时间零点。</p>
    <div class="ks-grid">
    <label class="double">动力学模型<select id="ks-model">
      <option value="exp">指数尾拟合 · 1–3 项</option>
      <option value="stretched">拉伸指数 · 经验分布</option>
      <option value="rise">上升与衰减 · 指数差</option>
      <option value="reconvolution">实测 IRF 再卷积</option></select></label>
    ${field('order','项数',c.components,1,3)}
    ${field('width','分组宽度',c.rebin,1,ws.n)}
    ${field('start','共同 T₁',t1,active[0],active[1]-1)}
    ${field('stop','共同 T₂',c.stop,active[0]+1,active[1])}
    <label class="double">采集帧 · 从 1 开始，逗号分隔<input id="ks-frames" value="${f}"></label>
    <label class="double">每道背景 · 留空联合估计<input type="number" id="ks-bg" min="0" step="any" value="${c.background??''}"></label>
    <div class="double ks-meta">范围 (${x}, ${y}) – (${X}, ${Y})<br>不使用空间求和或暗窗</div>
    </div>
    <div id="ks-irf-options" class="ks-grid" hidden>
      <label class="double">独立校准记录 · PL1.IRF/1<input id="ks-irf" type="file" accept=".json"></label>
      ${field('shift','IRF 偏移 / 道',0,-1,1,'any')}
      <label>周期 ns · 可空<input id="ks-period" type="number" step="any" min="0"></label>
    </div>
    <p class="ks-note" id="ks-note"></p>
    <div class="ks-actions"><button class="button primary" id="ks-fit">拟合并对照</button><span id="ks-state" role="status"></span></div>
    <div id="ks-result" hidden></div>
    <details id="ks-session"><summary>保存与重开分析工作区</summary>
    <p class="hint">保存本页主工作台的选点、ROI、即时和整图配方及图层。重开时先载入相同原始数据，将选回原帧和通道、重算并验证整图。请另存高级结果和参考图。</p>
    <div class="ks-actions"><button class="button" id="ks-save">保存工作区</button>
    <input type="file" id="ks-file" accept=".json"><button class="button" id="ks-open">重开并验证</button></div>
    </details></section>`,true);
  const model=()=>el('ks-model').value;
  const notes={
    exp:'适用脉冲后指数尾段。振幅以共同 T₁ 为参考。选区应具有可共享的寿命。',
    stretched:'经验形式 A exp[−(t/τ)ᵝ] + B，0.1 ≤ β ≤ 1。T₁ 定义时间零点。τ 是尺度参数，不能直接作为平均寿命。',
    rise:'A [exp(−t/τd) − exp(−t/τr)] + B，τr < τd。T₁ 须对准激发起点并包含上升沿。未计入仪器展宽。',
    reconvolution:'原生 IRF 按 ADC 零点对齐，正偏移向后。周期留空表示单次脉冲，填写时须确认完整记录恰为一个周期。仅接受独立校准 JSON，禁止直接采用 TXT 列。'
  };
  function describe(){
    el('ks-note').textContent=notes[model()];
    const fixed=['stretched','rise'].includes(model());
    el('ks-order').disabled=fixed;
    if(fixed)el('ks-order').value=1;
    el('ks-irf-options').hidden=model()!=='reconvolution';
  }
  describe();el('ks-model').onchange=describe;
  let busy=false;
  function action(id,fn){
    el(id).onclick=async()=>{
      if(busy)return;
      const root=el('kinetics'),btn=el(id);
      el('dialog-error').textContent='';busy=true;btn.disabled=true;
      el('ks-state').textContent='正在处理…';
      try{await fn(root);}
      catch(e){if(root.isConnected)el('dialog-error').textContent=e.message;}
      finally{busy=false;btn.disabled=false;if(root.isConnected)el('ks-state').textContent='';}
    };
  }
  const val=k=>el('ks-'+k).valueAsNumber;
  bindSession(ctx,action);
  el('kinetics').addEventListener('input',ev=>{
    if(ev.target.id==='ks-file')return;
    el('ks-result').hidden=true;
  });
  action('ks-fit',async root=>{
    const spec={point:p,model:model(),components:val('order'),start:val('start'),
      stop:val('stop'),rebin:val('width'),frames:el('ks-frames').value.split(/[,，]/).map(x=>Number(x)-1),
      background:el('ks-bg').value===''?null:val('bg')};
    if(model()==='reconvolution'){
      spec.irf=await read('ks-irf');spec.shift=val('shift');
      spec.period_ns=el('ks-period').value===''?null:val('period');
    }
    if(!root.isConnected)return;
    const {report:r,figure}=await post('studio',{action:'study',spec});
    if(!root.isConnected)return;
    const i=r.position_index,curve=r.curves[i],ctrl=curve.independent_tail;
    const out=el('ks-result');
    const fmt=v=>num(v,5);
    const cols=Object.entries(r.parameters).map(([k,v])=>`<tr><td>${htmlEscape(k)}</td><td>${fmt(v)}</td><td>${fmt(r.local_se[k])}</td><td>${fmt(r.independent_model?.parameters[k])}</td></tr>`).join('');
    out.hidden=false;
    out.innerHTML=`<h3>${r.valid?'已收敛 · 探索性结果':'无有效解 · 仅列候选'}${r.weak?' · 参数弱约束':''}</h3>
      <p>${htmlEscape(r.flags.join(', '))}　${r.curves.length} 条曲线　偏差 / 自由度 ${fmt(r.deviance/r.dof)}</p>
      <table class="analytic"><thead><tr><th>参数</th><th>估计</th><th>局部 SE</th><th>单独同模型</th></tr></thead><tbody>${cols}</tbody></table>
      <p class="hint">帧 ${curve.frame+1} · (${curve.x}, ${curve.y})，独立指数尾拟合 τᵢₙₜ ${fmt(ctrl.tau_int)} ns · 状态 ${ctrl.status}。局部标准误以所选模型、共同窗和校准为条件。无效候选不可用于定量。</p>
      <img width="800" height="470" alt="实测、模型和残差" id="ks-preview">
      <div class="ks-actions"><button class="button" id="ks-json">完整 JSON</button><button class="button" id="ks-csv">曲线 CSV</button><button class="button" id="ks-svg">矢量图 SVG</button></div>`;
    el('ks-preview').src='data:image/svg+xml;charset=UTF-8,'+encodeURIComponent(figure);
    el('ks-json').onclick=()=>download('study.json',JSON.stringify(r,null,2));
    el('ks-svg').onclick=()=>download('trace.svg',figure,'image/svg+xml');
    el('ks-csv').onclick=()=>{
      const rows=['frame_0based,x,y,time_ns,width_bins,observed_counts,predicted_counts,residual_counts,valid'];
      for(const curve of r.curves)r.time_ns.forEach((t,j)=>rows.push([curve.frame,curve.x,curve.y,t,r.widths[j],curve.observed[j],curve.predicted[j],curve.residual[j],r.valid].join(',')));
      download('curves.csv',rows.join('\r\n'),'text/csv');
    };
    out.scrollIntoView({block:'start'});
  });
}


function bindSession(ctx,action){
  const {app,post,readControls,dialog,applyControls,updateLayerList,refreshMap}=ctx;
  action('ks-save',async()=>{
    if(app.invalidSettings||!readControls())throw Error('请先完成当前参数编辑。');
    const {styles,figures,traceView,histSettings,yscale,paperStyle,paperPoints,markPoor,badColor}=app;
    const data=await post('studio',{action:'save',settings:app.cfg,point:app.point,
      trace_source:app.traceSource,layer:el('layer').value,
      display:{styles,figures,traceView,histSettings,yscale,paperStyle,paperPoints,markPoor,badColor}});
    download('PL1-workspace.json',JSON.stringify(data,null,2));
  });
  action('ks-open',async()=>{
    const saved=await post('studio',{action:'restore',record:await read('ks-file')});
    await ctx.activate(saved.workspace,false,true);
    app.cfg=saved.settings;delete app.cfg.dt_ns;
    app.point=saved.point;app.select=app.point.roi?'area':'point';
    for(const key of ['styles','figures','traceView','histSettings','yscale','paperStyle','paperPoints']){
      if(saved.display[key]!=null)app[key]=saved.display[key];
    }
    app.paperStyle=saved.display.paperStyle||{};
    app.traceView.showBackground ??= true;
    app.markPoor=!!saved.display.markPoor;
    app.badColor=saved.display.badColor||'#ff2d87';
    ctx.syncPoor?.();
    ctx.syncEngine?.();
    ctx.syncBackground?.();
    ctx.seg('yscale',app.yscale);
    ctx.seg('select-mode',app.select);ctx.setTraceSource(saved.trace_source);
    updateLayerList(saved.layer);applyControls();ctx.pointFields();ctx.runStatus();
    await Promise.all([refreshMap(0),refreshMap(1),ctx.getPoint()]);
    dialog.close();
    ctx.say('已核对原始计数'+(app.ws.fit?'和整图结果':'')+'，恢复'+(saved.trace_source==='map'?'整图回放':'即时拟合')+'与出图设置。');
  });
}

export function openWorkspace(ctx){
  const {app,modal,dialog}=ctx;
  if(!app.ws.has_trace)throw Error('请先打开含原始衰减曲线的文件。');
  modal('分析工作区',`<section id="ks-session">
    <h3>保存当前分析</h3>
    <p class="hint">保存通道、帧、选点、即时与整图的参数和固定值、当前曲线来源、引擎、候选和标记开关、背景线及绘图样式。文件不包含安装目录和原始采集数据，请与原件一起保留。</p>
    <button class="button primary" id="ks-save">保存工作区 JSON</button>
    <div class="separator"></div>
    <h3>从本机恢复</h3>
    <p class="hint">先打开原测量文件，再选择工作区。将恢复之前的帧与通道；如有整图，使用保存的设置重算并核对。ISS 工作区请先启用原厂目录。旧工作区沿用旧寿命范围和已保存的候选设置。成功后替换当前分析。外部参考图和独立实验报告请另存。</p>
    <div class="ks-actions"><input type="file" id="ks-file" accept=".json"><button class="button" id="ks-open">重开并验证</button></div>
    <div id="ks-state" role="status"></div>
  </section>`);
  bindSession(ctx,(id,fn)=>{
    el(id).onclick=async()=>{
      const message=el('ks-state'),buttons=[el('ks-save'),el('ks-open'),el('d-close')];
      const pause=e=>e.preventDefault();
      dialog.addEventListener('cancel',pause);
      message.textContent=id==='ks-open'?'正在还原并复算…':'正在保存…';
      for(const b of buttons)b.disabled=true;
      el('dialog-error').textContent='';
      try{await fn();message.textContent='已交给浏览器保存。';}
      catch(e){message.textContent='';ctx.error(e);}
      finally{for(const b of buttons)b.disabled=false;dialog.removeEventListener('cancel',pause);}
    };
  });
}
