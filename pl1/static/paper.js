import {paletteLut,gradient,isCategory,markableMap,lastIterationOf} from './plots.js';
const $=id=>document.getElementById('pub-'+id);
const val=id=>$(id).valueAsNumber;
const split=txt=>txt.trim().split(/[\s,，]+/).map(s=>s.replace(/^#/,'').toLowerCase());
const number=(id,label,value,min,max,step='any')=>`<label>${label}<input id="pub-${id}" type="number" value="${value}" min="${min}" max="${max}" step="${step}" required></label>`;
const toggle=(id,label,on=true)=>`<label class="toggle"><input type="checkbox" id="pub-${id}" ${on?'checked':''}>${label}</label>`;
const styles=['legend','log','model','components','points','residual','background'];
const fonts=['Arial','Times New Roman','Segoe UI','Microsoft YaHei'];
const pick=(id,label,entries)=>`<label>${label}<select id="pub-${id}">${entries.map(([k,t])=>`<option value="${k}">${t}</option>`).join('')}</select></label>`;
const choices=items=>items.map(v=>[v,v]);
const full=(w,h)=>[0,0,w-1,h-1];

export function openPaper(ctx){
  const {app,modal,post,dialog,htmlEscape:esc,num,refreshMap,isStale}=ctx;
  const {ws}=app, maps=app.maps, m=maps[app.active]||maps[0];
  if(!m)throw Error('请先打开数据。');
  const saved=app.paperStyle||{}, preset=saved.style||{};
  const series=app.paperPoints||[];
  const pid=pt=>pt.roi?'ROI '+pt.roi.join(','):'('+pt.x+', '+pt.y+')';
  const max=ws.width-1,high=ws.height-1;
  const palette=Object.entries(app.meta.palettes).map(([k,v])=>[k,esc(v.label)]);
  let points=series.length?structuredClone(series):[structuredClone(app.point)];
  let map=m,previewURL=null;
  modal('科研绘图',`<div id="pub-root">
    <div class="pub-fields">
      <div class="pub-row">
      ${pick('kind','内容',[...(ws.has_trace?[['trace','TRPL 曲线']]:[]),['map','空间分布图'],['bar','独立色条']])}
      <label>图题<input id="pub-title" maxlength="100" placeholder="留空不显示"></label></div>
      <div id="pub-trace">
        <div class="pub-row">${pick('time_unit','时间单位',choices(['ns','ps','µs']))}
        ${pick('ordinate','纵轴单位',[['bin','计数 / 原生道'],['ns','计数 / ns']])}</div>
        <div class="pub-flags">${toggle('points','实测点')}${toggle('model','总拟合')}${toggle('components','分量')}${toggle('background','图中背景线')}${toggle('residual','残差')}${toggle('log','对数 Y')}</div>
        <p class="hint" id="pub-screening" hidden></p>
        <div class="pub-row pub-limits">
          ${pick('y-mode','Y 范围',[['auto','自动 · 实测'],['full','全范围'],['manual','手动']])}
          ${number('y-min','下限',1,0,1e100)}${number('y-max','上限',1000,0,1e100)}
        </div>
        <p class="hint" id="pub-limit-note"></p>
        <div class="pub-sub"><b>多点叠加</b><span>来源 · ${app.traceSource==='map'?'整图回放':'即时 CPU'}</span></div>
        <div id="pub-chips"></div>
        <div class="pub-row pub-add">${number('x','X',app.point.x,0,max,1)}${number('y','Y',app.point.y,0,high,1)}
          <button class="button" id="pub-add">添加</button><button class="text-btn" id="pub-current">仅当前</button></div>
        <div class="hint">最多 6 条，使用同一套拟合设置。对数坐标不画非正值，CSV 保留零计数。图中残差为实测减模型。</div>
      </div>
      <div id="pub-map">
        <div class="pub-row">${pick('layer','地图',maps.flatMap((a,i)=>a?[[i,esc(a.label)]]:[]))}
          <label>色条标题<input id="pub-label" maxlength="80" placeholder="自动"></label></div>
        <div class="pub-row">${pick('cmap','色板',[...palette,['custom','自定义色板']])}
          <div>${toggle('reverse','反转颜色',false)}<div id="pub-ramp"></div></div></div>
        <label id="pub-custom-box">2–12 个 RGB 色值，从低到高<input id="pub-custom" value="#17325c, #07988e, #f6d169"></label>
        <div class="pub-row">${number('lo','显示下限',0,-1e308,1e308)}${number('hi','显示上限',1,-1e308,1e308)}</div>
        <div class="pub-actions"><button class="text-btn" id="pub-link">统一同单位色标</button>
          <button class="text-btn" id="pub-use">应用到本层</button></div>
        <div id="pub-crop">
          <div class="pub-sub"><b>裁切与区域统计</b><button class="text-btn" id="pub-roi">取框选</button><button class="text-btn" id="pub-full">全图</button></div>
          <div class="pub-row pub-four">${number('x0','X₀',0,0,max,1)}${number('y0','Y₀',0,0,high,1)}${number('x1','X₁',max,0,max,1)}${number('y1','Y₁',high,0,high,1)}</div>
          <p class="hint" id="pub-stats"></p>
          <div class="pub-row">${toggle('scale','标尺 µm',false)}<label>长度 · 留空自动<input type="number" min="0" step="any" id="pub-scale-um"></label></div>
          <div class="pub-row">${number('pitch-x','X 步长 µm',ws.meta.pixel_size_um?.[0]??'',0,1e12)}${number('pitch-y','Y 步长 µm',ws.meta.pixel_size_um?.[1]??'',0,1e12)}</div>
        </div>
      </div>
      <div class="pub-sub"><b>版式</b>${toggle('legend','图例 / 色条')}</div>
      <div class="pub-row">${pick('font','字体',choices(fonts))}
        ${number('font_pt','字号 pt',9,6,14,.5)}${number('line_pt','线宽 pt',1.1,.25,4)}</div>
      <div class="pub-row">${number('width_mm','图宽 mm',145,85,220)}
        ${pick('dpi','分辨率 DPI',choices([150,300,450,600]))}</div>
      <div class="pub-actions"><button class="text-btn" id="pub-keep">记住样式</button><button class="text-btn" id="pub-reuse">套用样式</button></div>
    </div>
    <div class="pub-proof"><div class="pub-preview"><img id="pub-image" alt="图件预览" hidden><p id="pub-guide">生成预览后再导出，可先调整左侧选项。</p></div>
      <div class="pub-actions"><button class="button" id="pub-preview">刷新预览</button>
        <button class="button" id="pub-svg">SVG</button><button class="button primary" id="pub-png">PNG</button></div>
      <div class="pub-actions" id="pub-table"><button class="button" id="pub-origin">Origin CSV</button>
        <button class="button" id="pub-summary">参数汇总</button><button class="button" id="pub-zip">完整 ZIP</button></div>
      <div class="pub-actions" id="pub-values"><button class="button" id="pub-region">区域 CSV</button>
        <button class="button" id="pub-matrix">原值矩阵 CSV</button><button class="button" id="pub-tiff">数值 TIFF</button></div>
      <p class="hint" id="pub-hint" role="status"></p>
    </div></div>`,true);
  const root=$('root');
  const drawPoints=()=>{
    $('chips').replaceChildren();
    points.forEach((p,i)=>{
      const b=document.createElement('button');b.textContent=pid(p)+' ×';b.title='移除';
      b.onclick=()=>{points.splice(i,1);drawPoints();clear();};
      $('chips').append(b);
    });
    const trace=app.trace, current=points.some(p=>pid(p)===pid(app.point));
    const c=current&&trace?.candidate, raw=current&&trace?.iss;
    const note=$('screening');
    const notes=[];
    if (raw) {
      notes.push('ISS Tail Fitting · '+(raw.stop_reason||'未报告停止原因')+'。'+
        (raw.comparable?'科研图按原生道显示，原始组计数与原厂残差另列。':'无法确认原生道换算，保留原厂返回。')+
        (raw.reason||''));
    }
    const v=current&&trace?.values;
    if(v?.valid&&!raw&&(v.status||v.evaluation_only||lastIterationOf(trace))) {
      const state=lastIterationOf(trace)?'未收敛·末次迭代':v.evaluation_only?'全固定评估':v.converged?'已收敛':'未收敛';
      notes.push([`当前点 · 有返回值 · status ${v.status} · ${state}`,
        ...(c?.reasons||[]).filter(r=>r!==state)].join('。')+'。');
    } else if(c&&!v?.valid) {
      const state=c.last_iteration?'未收敛·末次迭代':c.evaluation_only?'全固定评估':c.converged?'已收敛':'未收敛';
      notes.push([`当前点 · ${c.available?'异常候选，非有效解':'无可用候选'} · status ${c.status} · ${state}`,
        ...c.reasons.filter(r=>r!==state),...(c.available?['仅供诊断，不提供标准误']:[])].join('。')+'。');
    }
    note.hidden=!notes.length;
    note.textContent=notes.join(' ');
  };
  const coords=['x0','y0','x1','y1'];
  const setBox=xy=>coords.forEach((k,i)=>$(k).value=xy[i]);
  const box=()=>{
    const xy=coords.map(val);
    if(!coords.every(k=>$(k).checkValidity())||xy[0]>xy[2]||xy[1]>xy[3])throw Error('请检查区域边界');
    return xy;
  };
  function stats(){
    if($('kind').value!=='map')return;
    try{
      const [x,y,z,w]=box();
      let n=0,mean=0,m2=0,lo=Infinity,hi=-Infinity;
      for(let i=y;i<=w;i++)for(let j=x;j<=z;j++){
        const v=map.data[i*ws.width+j];
        if(!Number.isFinite(v))continue;
        n++;const d=v-mean;mean+=d/n;m2+=d*(v-mean);
        lo=Math.min(lo,v);hi=Math.max(hi,v);
      }
      const p=ws.fit;
      const note=p&&p.metrics.includes(map.key.replace(/^delta__/,''))?
        `${p.settings.engine==='iss'?'ISS':'PL1'} · 全图有返回值 ${p.valid} · 未收敛·末次迭代 ${p.last_iteration_count} · 无解 ${p.unavailable_count}`+
        (p.candidate_count?` · 旧版候选 ${p.candidate_count}。`:'。'):'';
      const marking=app.markPoor&&markableMap(map,ws)?'图片按工作台颜色标出拟合不良点，统计与数值表保留原值。':'';
      $('stats').textContent=note+marking+(n?`区域有限值 ${n}/${(z-x+1)*(w-y+1)} · 均值 ${num(mean,6)} · 总体标准差 ${num(Math.sqrt(m2/n))} · 范围 ${num(lo)}–${num(hi)} ${map.normalized?'归一化':map.units}`:'区域无有限值');
    }catch(e){$('stats').textContent=e.message;}
    $('region').disabled=!!map.normalized;
  }
  function style(){
    const out={title:$('title').value,font:$('font').value,time_unit:$('time_unit').value,ordinate:$('ordinate').value};
    for(const k of ['width_mm','dpi','font_pt','line_pt']){
      if(!$(k).reportValidity())throw Error('请检查字体、线宽、图宽与 DPI');
      out[k]=+$(k).value;
    }
    for(const k of styles)out[k]=$(k).checked;
    out.y_mode=$('y-mode').value;
    if(out.y_mode==='manual'){
      out.y_min=val('y-min');out.y_max=val('y-max');
      if(isTrace()&&(!(out.y_min>=0&&out.y_max>out.y_min)||out.log&&out.y_min===0))throw Error('请检查 Y 轴范围，对数下限必须大于零');
    }
    return out;
  }
  function fill(s){
    for(const k of ['title','font','font_pt','line_pt','width_mm','dpi','time_unit','ordinate'])
      if(s[k]!=null)$(k).value=s[k];
    for(const k of styles)if(s[k]!=null)$(k).checked=s[k];
    if(s.y_mode)$('y-mode').value=s.y_mode;
    if(s.y_min!=null)$('y-min').value=s.y_min;
    if(s.y_max!=null)$('y-max').value=s.y_max;
  }
  function color(){
    const code=$('cmap').value;
    return ($('reverse').checked?'reverse:':'')+(code==='custom'?'custom:'+split($('custom').value).join(','):code);
  }
  function colors(v){
    const c=v.cmap.replace(/^reverse:/,'');
    $('reverse').checked=v.cmap.startsWith('reverse:');
    $('cmap').value=c.startsWith('custom:')?'custom':c;
    if(c.startsWith('custom:'))$('custom').value=c.slice(7);
    $('lo').value=v.vmin;$('hi').value=v.vmax;
  }
  function view(){
    if(isCategory(map.key)||map.key==='warning_flags')throw Error('分类图请使用地图本身的离散图件设置');
    const cmap=color();paletteLut(cmap,app.meta.palettes);
    const vmin=val('lo'),vmax=val('hi');
    if(!Number.isFinite(vmax-vmin)||vmin>=vmax)throw Error('色标上限须大于下限');
    return {mode:'manual',vmin,vmax,cmap,normalized:!!map.normalized};
  }
  const isTrace=()=>$('kind').value==='trace';
  function clear(){
    $('guide').hidden=false;$('image').hidden=true;$('hint').textContent='';
    const mode=$('y-mode').value;
    $('y-min').disabled=$('y-max').disabled=mode!=='manual';
    $('limit-note').textContent=mode==='full'?'全范围含启用的理论分量尾部。':
      (mode==='auto'&&$('log').checked?'自动下限取实测最小正值所在数量级。':'')+'超界部分只裁图，图中标注 Y clipped。';
    $('custom-box').hidden=$('cmap').value!=='custom';
    try{$('ramp').style.background=gradient(paletteLut(color(),app.meta.palettes));}
    catch{$('ramp').style.background='transparent';}
    if(['x0','x1','y0','y1'].some(k=>document.activeElement===$(k)))stats();
  }
  function update(){
    $('trace').hidden=$('table').hidden=!isTrace();
    $('map').hidden=isTrace();$('crop').hidden=$('values').hidden=$('kind').value!=='map';
    $('legend').disabled=$('kind').value==='bar';
    clear();stats();
  }
  function options(){
    const out={style:style()};
    if(isTrace()){
      if(!points.length)throw Error('请添加至少一个点');
      if(app.traceSource==='map'&&points.some(pt=>pt.roi))throw Error('整图回放仅支持单个像素坐标，请移除 ROI 或切回即时。');
      out.points=points;
    }else{
      out.label=$('label').value;
      if($('kind').value==='map'){
        out.crop=box();out.scale=$('scale').checked;
        out.scale_um=$('scale-um').value===''?null:val('scale-um');
        if($('pitch-x').value!==''||$('pitch-y').value!==''){
          out.pitch=[val('pitch-x'),val('pitch-y')];
          if(!out.pitch.every(d=>Number.isFinite(d)&&d>0))throw Error('请输入 X 与 Y 的正像素步长');
        }
      }
    }
    return out;
  }
  function keep(){
    const priorMap=app.paperStyle?.mapOptions;
    app.paperStyle={style:style(),view:isTrace()?app.paperStyle?.view:view()};
    app.paperPoints=structuredClone(points);
    if(!isTrace())app.paperStyle.mapOptions=options();
    else app.paperStyle.mapOptions=priorMap;
  }
  function use(){
    const data=app.paperStyle||{};
    fill(data.style||{});
    if(data.view&&!isTrace())colors(data.view);
    if(data.mapOptions&&!isTrace()){
      $('label').value=data.mapOptions.label||'';
      $('scale').checked=!!data.mapOptions.scale;
      $('scale-um').value=data.mapOptions.scale_um??'';
    }
    update();
  }
  function error(e){elError().textContent=e.message;}
  const elError=()=>document.getElementById('dialog-error');
  function act(id,fn){
    $(id).onclick=async()=>{
      elError().textContent='';
      try{await fn();}catch(e){if(root.isConnected)error(e);}
    };
  }
  function applyMapSettings(all){
    const v=view(),units=map.units;
    const keys=all?ws.metrics.filter(a=>a.units===units&&!isCategory(a.key)&&a.key!=='warning_flags'&&
      !a.key.startsWith('delta__')&&!a.key.startsWith('reference__')).map(a=>a.key):[map.key];
    if(all&&(!units||v.normalized))throw Error('请在未归一化、有明确单位的图层统一色标');
    if(!keys.includes(map.key))keys.push(map.key);
    for(const k of keys){
      app.styles[k]={...v};
      if(app.figures[k])app.figures[k].view={...v};
    }
    keep();
    return Promise.all(maps.map((m,i)=>m&&keys.includes(m.key)?refreshMap(i):null)).then(()=>{
      map=app.maps[+$('layer').value];$('hint').textContent='已统一 '+keys.length+' 个图层的色板和范围。';
    });
  }
  async function output(kind){
    const preview=kind==='preview', trace=isTrace(), spec=options();
    const format=preview?'png':kind;
    const raw=['csv','tif','roi'].includes(kind);
    const key=trace?ws.native[0].key:map.key;
    if(!trace&&ctx.isStale(key))throw Error('请先重算整图，再导出此图层。');
    const req={key,settings:app.cfg,point:app.point,trace_source:app.traceSource,paper:spec,
      view:trace||raw?{}:{...view(),mark_bad:!!app.markPoor&&markableMap(map,ws),bad_color:app.badColor||'#ff2d87'},
      format:raw?(kind==='roi'?'paper_roi':kind):
        'paper_'+(trace?'':$('kind').value+'_')+format};
    if(!raw)keep();
    const buttons=root.querySelectorAll('.pub-proof button');
    buttons.forEach(b=>b.disabled=true);
    $('hint').textContent='正在生成…';
    try{
      const data=await post('export',req,null,preview?'blob':true);
      if(!root.isConnected)return;
      if(preview){
        if(previewURL)URL.revokeObjectURL(previewURL);
        previewURL=URL.createObjectURL(data.blob);
        $('image').src=previewURL;$('image').hidden=false;$('guide').hidden=true;
        $('hint').textContent='实际 PNG 预览 · '+spec.style.dpi+' DPI';
      }else $('hint').textContent='已交给浏览器保存 '+data;
    }finally{buttons.forEach(b=>b.disabled=false);stats();}
  }
  $('layer').value=maps.indexOf(m);
  $('layer').onchange=()=>{map=maps[+$('layer').value];colors(map.view);update();};
  $('kind').onchange=update;
  $('root').addEventListener('input',clear);
  act('link',()=>applyMapSettings(true));act('use',()=>applyMapSettings(false));
  act('add',()=>{
    if(!$('x').reportValidity()||!$('y').reportValidity())return;
    const pt={x:val('x'),y:val('y')};
    if(points.length>=6)throw Error('最多叠加 6 条曲线');
    if(points.some(q=>pid(pt)===pid(q)))throw Error('已包含此点');
    points.push(pt);drawPoints();clear();
  });
  act('current',()=>{points=[structuredClone(app.point)];drawPoints();clear();});
  act('roi',()=>{if(!app.point.roi)throw Error('先在地图中框选一个区域');setBox(app.point.roi);update();});
  act('full',()=>{setBox(full(ws.width,ws.height));update();});
  act('keep',()=>{keep();$('hint').textContent='已记住，可在工作区保存并在以后复用。';});
  act('reuse',use);
  for(const kind of ['preview','svg','png','origin','summary','zip'])act(kind,()=>output(kind));
  act('region',()=>output('roi'));act('tiff',()=>output('tif'));act('matrix',()=>output('csv'));
  dialog.addEventListener('close',()=>{if(previewURL)URL.revokeObjectURL(previewURL);},{once:true});
  fill({dpi:300,...preset});colors(map.view);drawPoints();update();
}
