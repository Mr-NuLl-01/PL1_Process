/* TRPL: explicit parameter transfer and local perturbations. Never run a map
 * or choose an order by agreement with a reference image from this dialog. */
import {resizeStarts} from './workbench.js';
// Merely a placeholder for manual edits. The solver uses the actual support.
export const independentGate=mode=>['raw_peak','group_peak','pulse','near_reference'].includes(mode);
export function nominalStart(ws,mode,r,offset=0){
  const last=ws.defaults.stop-1;
  if(ws.peak<0)return last;
  if(independentGate(mode))return Math.max(ws.meta.active_bins?.[0]??0,Math.min(last,ws.peak+offset));
  const t=mode==='local_aligned'?(Math.floor(ws.peak/r)+1)*r:ws.peak+(mode==='local_peak'?0:r);
  return Math.min(last,t);
}

export function openProtocol({app, modal, post, dialog, apply, num, htmlEscape}) {
  const $ = id => document.getElementById('p-'+id);
  const esc=htmlEscape, ws=app.ws, {x,y,roi}=app.point;
  const [lo,hi]=ws.meta.active_bins||[0,ws.n];
  const opt=(value,text)=>`<option value="${esc(value)}">${esc(text)}</option>`;
  const pair=(id,title)=>`<label>${title}<input id="p-${id}" type="number" step="1" required></label>`;
  modal('选窗与对照', `<section id="protocol-panel">
    <div class="pt-tools">
      <span>${roi?'矩形选区':('X '+x+' · Y '+y)}　/　${ws.n} 道　/　${num(ws.dt*1000,6)} ps　/　有效 [${lo}, ${hi})</span>
      <span><button id="p-science" class="text-btn" title="单像素 Poisson，在同一拟合窗比较单指数和双指数">单/双指数科学预设</button>
      <button id="p-sparse" class="text-btn">少光子试配 · 3 × 3</button>
      <button id="p-read" class="text-btn">读取配方</button>
      <button id="p-save" class="text-btn">保存配方</button></span>
      <input id="p-file" type="file" accept=".json" hidden>
    </div>
    <div class="pt-columns">
      <form id="p-form" autocomplete="off">
        <div class="row">
          <label>拟合方法<select id="p-loss"><option value="poisson">Poisson</option><option value="measured_wls">实测加权</option></select></label>
          <label>模型<select id="p-order"><option value="1">单指数</option><option value="2">双指数</option><option value="3">三指数</option></select></label>
        </div>
        <div class="row">
          <label>时间分辨率<select id="p-rebin">${ws.resolutions.map(({res,rebin})=>opt(rebin,res+' 道 · ×'+rebin)).join('')}</select></label>
          <label>空间求和<select id="p-radius">${[0,1,2,3,4].map(r=>opt(r,r?(2*r+1)+' × '+(2*r+1):'单像素')).join('')}</select></label>
        </div>
        <label>区间<select id="p-gate">${document.getElementById('gate-mode').innerHTML}</select></label>
        <div id="p-search" class="hint"></div>
        <div class="row">${pair('first','T₁ · 含')}${pair('last','T₂ · 不含')}
          <label>单位<select id="p-unit"><option value="1">原生道</option><option value="group">组号</option></select></label>
        </div>
        <div id="p-window" class="mono"></div>
        <button id="p-align" class="text-btn" type="button">从 T₂ 前的全图峰后第一完整组起</button>
        <div class="row"><label>背景 B<select id="p-bg">
          <option value="joint">联合估计</option><option value="zero">固定为零</option>
          <option value="fixed">标定值</option><option value="reference">沿用参考暗窗</option>
        </select></label><label>迭代上限<input type="number" min="2" max="800" value="80" step="1" id="p-iter" required></label></div>
        <label id="p-bline">B · 每像素每原生道<input id="p-value" type="number" min="0" step="any" required></label>
        <label class="toggle"><input id="p-project" type="checkbox">另算对照寿命 · 外推到零时刻</label>
        <label class="toggle"><input id="p-bic" type="checkbox">在同一窗口用 BIC 比较阶数</label>
        <div id="p-fixed" class="hint"></div>
      </form>
      <div id="p-examine">
        <h3>换一组起点，结果还稳吗？</h3>
        <p class="hint">试算只用当前点、邻域或选区。改变起点、末段和背景分别拟合，再移到同一时刻比较。不会覆盖已完成的整图。</p>
        <div id="p-summary" aria-live="polite"></div>
        <div id="p-explanation" class="note"></div>
        <div id="p-extrapolation" class="note warn"></div>
        <div class="hint">配方只保存分析设置，不含测量值、图像或文件路径；不自动切换通道、帧和计算后端。</div>
      </div>
    </div>
    <div class="pt-bottom">
      <span role="status" id="p-msg"></span>
      <button id="p-test" class="button">试算敏感性</button>
      <button id="p-use" class="button primary">应用到当前点</button>
    </div>
  </section>`,true);
  const box=$('form');
  let base={...app.cfg}, scale=1, stamp=0, report;
  const active=()=>dialog.open&&box===$('form')&&app.ws.epoch===ws.epoch;
  const notify=(text,bad=false)=>{
    if(!active())return;
    $('msg').textContent=text;$('msg').classList.toggle('pt-error',bad);
  };
  const raw=() => [$('first').valueAsNumber*scale,$('last').valueAsNumber*scale];
  const r=()=>+$('rebin').value;
  const refresh=()=>{
    const compare=$('project').checked, weighted=$('loss').value==='measured_wls';
    const constrained=base.tau_init?.length||base.amp_init?.length||base.amp_min!=null||base.amp_max!=null;
    $('project').disabled=$('science').disabled=$('sparse').disabled=!!constrained;
    const fixed=$('bg').value==='fixed';
    $('bline').hidden=!fixed;$('value').disabled=!fixed;
    $('gate').disabled=compare;
    if(compare)$('gate').value='manual';
    $('bic').disabled=!!constrained||compare||weighted||$('order').value==='1';
    if($('bic').disabled)$('bic').checked=false;
    $('first').disabled=$('gate').value!=='manual';
    $('search').hidden=!independentGate($('gate').value);
    $('search').textContent=`寻峰 [${base.peak_start??lo}, ${base.peak_stop??hi}) · 组宽 ${base.peak_rebin??r()} · 偏移 ${base.peak_offset??0} · 参考 ±${base.reference_radius??16} 道。可在主界面调整。`;
    const [a,b]=raw();
    $('first').min=Math.ceil(lo/scale);$('first').max=Math.floor((hi-1)/scale);
    $('last').min=Math.ceil((lo+1)/scale);$('last').max=Math.floor(hi/scale);
    const aligned=Number.isInteger(a/r())&&Number.isInteger(b/r());
    $('window').textContent=$('first').disabled?'自动定位起点 · T₂ = '+b:
      !Number.isFinite(a+b)?'请输入整数区间':
      `道 [${a}, ${b}) · ${aligned?('组 ['+(a/r())+', '+(b/r())+')'):'未对齐整组'}`;
    $('fixed').textContent='阈值 '+base.min_counts+' · τ 范围 '+(base.tau_min_ns??'自动')+'–'+(base.tau_max_ns??'自动')+' ns'+
      ($('bg').value==='reference'?' · 暗窗 ['+base.background_start+', '+base.background_stop+')':'')+
      (constrained?'。沿用手填初值、Fix 或振幅范围。需要自动选阶或外推请先恢复自动初值并清除振幅范围。':'');
    $('explanation').textContent=weighted?
      '实测加权适合高计数对照。每组残差平方除以 max(实测, 1)，零计数也参与。固定阶数，不用 Poisson BIC。':
      'Poisson 直接按计数拟合。缺少独立暗场时，先联合估计 B。峰前可能留有上个脉冲的慢尾，最后几组也不一定是暗场。';
    $('extrapolation').hidden=!compare;
    $('extrapolation').textContent='对照层按完整分组、首末刻度和零时刻外推计算。短寿命会被放大。原生时间轴与门起点 τᵢ 仍保留，不用对照层代替物理结论。';
  };
  function reset(){
    stamp++;report=null;$('summary').replaceChildren();notify('');refresh();
  }
  function fill(c){
    base={...c};delete base.dt_ns;scale=1;
    $('unit').value='1';$('loss').value=c.loss||'poisson';
    $('order').value=c.components;$('rebin').value=c.rebin;$('radius').value=c.radius;
    $('gate').value=c.gate_mode||'manual';$('first').value=c.start;$('last').value=c.stop;
    $('bg').querySelector('[value="reference"]').disabled=c.background_start==null;
    $('bg').value=c.background===0?'zero':c.background!=null?'fixed':c.background_start!=null?'reference':'joint';
    $('value').value=c.background??'';$('iter').value=c.max_iter;
    $('bic').checked=c.model_choice==='bic';$('project').checked=!!c.export_axis;
    reset();
  }
  function collect(){
    refresh();
    if(!box.reportValidity())throw new Error('请先填完左边的数值。');
    const [first,last]=raw(), mode=$('gate').value, bg=$('bg').value;
    const peak_offset=independentGate(mode)?base.peak_offset??0:0;
    const start=mode==='manual'?first:nominalStart(ws,mode,r(),peak_offset);
    if($('project').checked && (start%r()||last%r()))throw new Error('对照层需要完整时间组。请先对齐或手动输入组号。');
    return {...base,...resizeStarts(base,+$('order').value),start,stop:last,rebin:r(),gate_mode:mode,peak_offset,
      occupied_stop:!!base.occupied_stop&&last===base.stop,
      loss:$('loss').value, components:+$('order').value, radius:+$('radius').value,
      model_choice:$('bic').checked?'bic':'strict', export_axis:$('project').checked,
      max_iter:$('iter').valueAsNumber, background:bg==='zero'?0:bg==='fixed'?$('value').valueAsNumber:null,
      background_start:bg==='reference'?base.background_start:null,
      background_stop:bg==='reference'?base.background_stop:null};
  }
  const request=(action,data)=>post('protocol',{action,...data});
  function method(button,fn){
    $(button).onclick=async e=>{
      e.preventDefault();
      const id=stamp, el=e.currentTarget;
      const ok=()=>active()&&id===stamp;
      el.disabled=true;
      try{await fn(ok);}
      catch(err){if(ok())notify(err.message,true);}
      finally{el.disabled=false;}
    };
  }
  function save(name,data){
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }
  fill(base);
  $('science').onclick=()=>{
    try{
      const cfg=collect();
      fill({...cfg,components:2,model_choice:'bic',loss:'poisson',export_axis:false,radius:0});
      notify('Poisson · 同窗单/双指数 BIC，保留门和背景设置。'+(roi?'当前选区仍求和。':'单像素 1 × 1。'));
    }catch(err){notify(err.message,true);}
  };
  $('sparse').onclick=()=>{
    // Do not turn an inferred zero-padding edge into a confirmed endpoint,
    // or let a hand-entered or confirmed right cutoff drift as a side effect.
    const end=raw()[1], keep=Number.isInteger(end)&&end>lo&&end<=hi;
    if(!keep)return notify('请先核对 T₂。',true);
    fill({...ws.defaults,backend:base.backend,gate_mode:'local_aligned',components:3,
          model_choice:'bic',loss:'poisson',radius:1,max_iter:160,stop:end,
          occupied_stop:!!base.occupied_stop&&end===base.stop});
    notify('仅试配：联合 B，峰后按整组，BIC 选 1–3 阶。保留 T₂，其他参数回到推荐值。'+
           (roi?' 矩形选区仍按选区求和。':' 3 × 3 会混入邻像素。'));
  };
  box.onsubmit=e=>e.preventDefault();
  box.onchange=e=>{
    const id=e.target.id;
    if(id==='p-unit'||id==='p-rebin'){
      const [a,b]=raw(), target=$('unit').value==='group'?r():1;
      if(id==='p-unit'&&(a%target||b%target)){
        $('unit').value=scale===1?'1':'group';
        return notify('当前边界未对齐。请先调整 T₁、T₂ 或点「第一完整组」。',true);
      }
      if(id==='p-rebin')$('unit').value='1';
      scale=$('unit').value==='group'?r():1;
      $('first').value=a/scale;$('last').value=b/scale;
    }
    reset();
  };
  box.oninput=e=>{if(e.target.type==='number')reset();};
  method('align',async ok=>{
    const stop=raw()[1];
    const p=await request('align',{rebin:r(),stop});
    if(!ok())return;
    if(p.start==null)throw new Error('T₂ 之前无可靠峰，或峰后不足一整组。');
    $('first').value=p.start/scale;$('last').value=p.stop/scale;$('gate').value='manual';reset();
    notify('全图峰在第 '+p.peak+' 道，已选 '+p.full_groups+' 整组。');
  });
  $('read').onclick=()=>$('file').click();
  $('file').onchange=async()=>{
    const file=$('file').files[0],id=stamp;
    $('file').value='';if(!file)return;
    try{
      if(file.size>16384)throw new Error('请选择小于 16 KiB 的 PL1 参数配方。');
      const result=await request('import',{recipe:await file.text(),backend:app.cfg.backend});
      if(!active()||stamp!==id)return;
      fill(result.settings);notify('已读取参数。先试算，再决定是否应用。');
    }catch(err){if(active()&&stamp===id)notify(err.message,true);}
  };
  method('save',async ok=>{
    const recipe=await request('export',{settings:collect()});
    if(ok())save('PL1_fit_recipe.json',recipe);
  });
  method('use',async ok=>{
    const settings=collect();
    await request('export',{settings});
    if(ok()){dialog.close();apply(settings);}
  });
  method('test',async ok=>{
    const settings=collect();
    notify('在本机 CPU 上试算…');
    const result=await request('sensitivity',{settings,point:app.point});
    if(!ok())return;
    report=result;
    const first=result.rows[0], held=result.rows.find(z=>z.prediction)?.prediction,h=result.holdout;
    const projected=settings.export_axis;
    const f=(value,n=5)=>value==null?'—':num(value,n);
    const html=result.rows.map(z=>{
      const cols=[z.label,'['+z.start+', '+z.stop+')',z.rebin,z.used_components??'—',
        f(z.tau_common),f(z.background),...(projected?[f(z.tau_export_int)]:[]),f(z.wls_reduced??z.quality,4)];
      return z.valid?'<tr>'+cols.map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>':
        `<tr><td>${esc(cols[0])}</td><td>${esc(cols[1])}</td><td>${esc(z.rebin)}</td><td colspan="${cols.length-3}" class="pt-fail">${esc(z.reason)}</td></tr>`;
    }).join('');
    const leverage=projected&&first.valid?
      `<p class="hint">外推前后快慢分量相对振幅变化 ${f(first.origin_decades,3)} 个数量级，外推寿命局部标准误 ${f(first.tau_export_se,3)} ns。对分量不稳、贴边的解应另查。</p>`:'';
    const badges=[['实际 T₁',first.start],['本点支持峰',result.local.peak??'—'],
      ['共同起点',result.common_start??'—'],['计数 <5 的组数',first.valid?first.low_groups+'/'+first.n_groups:'—']];
    const metrics=badges.map(([k,v])=>`<span><small>${esc(k)}</small><b>${esc(v)}</b></span>`).join('');
    $('summary').innerHTML=`<div class="pt-metrics">${metrics}</div>
      <table class="pt-table"><thead><tr><th>试算</th><th>原生区间</th><th>组宽</th><th>阶</th><th>同起点 τᵢ</th><th>B / 道</th>
      ${projected?'<th>外推 τ</th>':''}<th title="按该行拟合目标，分别为 Poisson D 或实测加权残差平方和除以自由度。不可跨目标比较大小。">目标 / ν</th></tr></thead>
      <tbody>${html}</tbody></table>
      <p class="hint">寿命单位 ns。τᵢ 向后换算到共同起点，B 是 ${result.pixels} 像素合计。不同区间、不同目标的末列不能直接比大小。</p>
      ${leverage}
      ${first.valid&&(first.max_relative_se>=.5||projected&&first.tau_export_se>=.5*first.tau_export_int)?
        '<div class="note warn">有分量或外推值的局部标准误已达到估计值的一半。先看实测范围内的残差，再比低一阶或邻域；不要只凭外推值下结论。</div>':''}
      ${held?`<div class="pt-held">留出的 [${held.start}, ${held.stop}) 道：实测 <b>${f(held.measured,8)}</b>，由前段预测 <b>${f(held.predicted,7)}</b>，差 ${f(held.difference)} 光子。</div>`:''}
      ${h?`<div id="p-holdout" class="${h.valid?'pt-held':'note warn'}">光子留出 80/20 · 种子 ${esc(h.seed)} · ${h.valid?
        `训练拟合有效，窗口 [${h.start}, ${h.stop})，训练 ${f(h.train_counts,9)} 光子。留出实测 <b>${f(h.test_counts,9)}</b>，预测 <b>${f(h.expected,7)}</b>，偏差 D = ${f(h.deviance)}（${h.groups} 组）。`:
        `训练拟合不可用 · ${esc(h.reason)}`} 固定当前选点和设置。若启用自动寻峰或择阶，仅使用训练光子。此项为内部预测检查。</div>`:''}
      <p class="hint">三次拆分，训练集实际阶数 / T₁　${result.photon_splits.map(z=>z.valid?z.order+' 阶 / '+z.start:'无有效解').join('　·　')}。拆分复用原始光子，仅供稳定性检查。</p>
      ${result.pooled_reference?.drift||result.pre?.pooled_drift||result.late?.pooled_drift?
        `<div class="note warn">逐像素只计一次，整帧${[result.pooled_reference?.drift?'参考暗窗':'',result.pre?.pooled_drift?'峰前':'',result.late?.pooled_drift?'末段':''].filter(Boolean).join('、')}仍有趋势。不要直接当作暗场。峰前也可能有上一周期的余辉。</div>`:''}
      <div class="dual pt-save"><small>峰前均值 ${f(result.pre?.mean)} · 末段均值 ${f(result.late?.mean)} / 道</small>
      <button class="text-btn" id="p-report">保存本点报告</button></div>`;
    $('report').onclick=()=>save('PL1_gate_sensitivity.json',report);
    notify('试算完成，只更新了这个窗口。');
  });
}
