// The editor holds user-specified starts. Fitted values are separate and
// only become starts when explicitly copied (or fixed) by the user.
import {candidateOf,hasModel,lastIterationOf} from './plots.js';
const $=id=>document.getElementById(id);
const keys=['tau','amp'];
export function candidateSummary(t){
  const c=candidateOf(t);
  if(!c)return '';
  const kind=c.status===4?'触界':'退化';
  const state=c.evaluation_only?'固定模型评估':c.last_iteration?'未收敛·末次迭代':c.converged?'已收敛':'未收敛';
  return [kind+'候选 · 未通过','状态 '+c.status,c.components+' 指数',state,
          c.ill_conditioned?'整体信息矩阵病态':''].filter(Boolean).join(' · ');
}
export function componentIssue(c,i){
  if(!c)return '';
  const mask=c['component_flags_'+i];
  const tags=['τ下限','τ上限','A下限','A上限','窗内低贡献'].filter((_,b)=>mask&(1<<b));
  const near=c.pairs.filter(pair=>pair.includes(i)).map(pair=>pair.find(k=>k!==i));
  if(near.length)tags.push('与 '+near.join('、')+' 近重合');
  return tags.join(' · ');
}
export const sameSetting=(a,b)=>a===b||(
  Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>v===b[i]));
export const emptyStarts=()=>({tau_init:[],amp_init:[],tau_fix:[],amp_fix:[]});
export const evaluationOnly=cfg=>cfg.background!=null&&keys.every(p=>
  cfg[p+'_fix']?.length===cfg.components&&cfg[p+'_fix'].every(Boolean));
export function cudaHint(available,ws,cfg){
  const supported=available&&ws.width*ws.height>=65536&&ws.n===1024&&cfg.rebin===4&&
    cfg.components===3&&cfg.model_choice==='strict'&&cfg.loss==='measured_wls'&&cfg.gate_mode==='manual'&&
    cfg.radius===0&&!cfg.export_axis&&!cfg.tau_init?.length&&!cfg.amp_init?.length&&
    cfg.amp_min==null&&cfg.amp_max==null&&cfg.tau_min_ns==null&&cfg.tau_max_ns==null&&
    cfg.background==null&&cfg.background_start==null;
  return supported?'CUDA · GPU（开发机试测较快）':'CUDA · GPU';
}
export function resizeStarts(cfg,k){
  const out=emptyStarts();
  for(const key of Object.keys(out))
    out[key]=Array.from({length:k},(_,i)=>cfg[key]?.[i]??(key.endsWith('_fix')?false:null));
  return keys.some(p=>out[p+'_init'].some(v=>v!=null))?out:emptyStarts();
}
export function parameterEditor({app,num,changed,say,redraw}){
  const body=$('parameter-rows');
  const toggle=$('seed-toggle');
  function expand(open){
    $('parameter-panel').classList.toggle('edit-starts',open);
    toggle.setAttribute('aria-expanded',String(open));
  }
  toggle.onclick=()=>{
    expand(toggle.getAttribute('aria-expanded')!=='true');
    requestAnimationFrame(redraw);
  };
  body.addEventListener('invalid',()=>expand(true),true);
  let replay=false;
  const count=()=>body.rows.length;
  const seed=(p,i)=>$(p+'-init-'+i);
  const fix=(p,i)=>$(p+'-fix-'+i);
  const number=(p,i)=>app.trace?.values?.[p+'_'+i];
  const usable=()=>app.trace?.values.valid&&app.trace.source===app.traceSource&&
    app.trace.center[0]===app.point.x&&app.trace.center[1]===app.point.y&&
    app.trace.settings.components===app.cfg.components&&
    keys.every(p=>Array.from({length:count()},(_,i)=>number(p,i+1)).every(Number.isFinite));
  function cells(p,i){
    const name=p==='tau'?'Tau':'Amplitude';
    return `<td id="${p}-result-${i}"></td>
      <td><input type="number" id="${p}-init-${i}" form="controls" step="any" min="0" placeholder="自动"
        aria-label="${name} ${i} 初值" title="留空时每个像素独立估计。${p==='tau'?'单位 ns':'T₁ 处实际空间支持的每原生道计数'}"></td>
      <td><input type="checkbox" id="${p}-fix-${i}" form="controls" aria-label="固定 ${name} ${i}"
        title="固定填写的值。留空时使用当前拟合值"></td>`;
  }
  function load(cfg,readOnly=false){
    replay=readOnly;
    if(count()!==cfg.components){
      body.innerHTML=Array.from({length:cfg.components},(_,j)=>{
        const i=j+1;
        return `<tr><th scope="row">${i}</th>${cells('tau',i)}${cells('amp',i)}
          <td id="fraction-result-${i}"></td><td id="alpha-result-${i}"></td>
          <td class="component-issue" id="issue-${i}"></td></tr>`;
      }).join('');
    }
    for(let i=1;i<=count();i++)for(const p of keys){
      const input=seed(p,i);
      input.value=cfg[p+'_init']?.[i-1]??'';
      input.setCustomValidity('');
      fix(p,i).checked=!!cfg[p+'_fix']?.[i-1];
    }
    render(null);
  }
  function read(){
    if(replay)return resizeStarts(app.cfg,app.cfg.components);
    const out=emptyStarts();
    for(let i=1;i<=count();i++)for(const p of keys){
      const input=seed(p,i);
      out[p+'_init'].push(input.value===''?null:input.valueAsNumber);
      out[p+'_fix'].push(fix(p,i).checked);
    }
    return resizeStarts(out,count());
  }
  function render(t){
    if(!app.ws?.has_trace)return;
    const map=t?.source==='map';
    if(t&&map!==replay)load(map?t.settings:app.cfg,map);
    const v=t?.values,diagnosis=t?.candidate,c=candidateOf(t);
    const cfg=map?t.settings:app.cfg,iss=cfg.engine==='iss';
    const fixed=[...(cfg.tau_fix||[]),...(cfg.amp_fix||[])].filter(Boolean).length;
    const supplied=keys.some(p=>cfg[p+'_init']?.some(x=>x!=null));
    toggle.firstChild.textContent=(fixed?'已固定 '+fixed+' 项':supplied?'已设初值':iss?'手动初值':'初值与 Fix')+' ';
    toggle.title=iss?'ISS 支持初值，不能固定单个分量。':'展开或收起初值和固定参数。收起不改变已填写的设置。';
    toggle.classList.toggle('has-starts',supplied);
    $('result-engine').textContent=iss?'ISS Tail':'Native';
    $('parameter-table').classList.toggle('has-candidate',!!diagnosis);
    const locked=replay||!!app.job||!!app.cfg.export_axis||app.cfg.model_choice==='bic';
    for(let i=1;i<=count();i++){
      const issue=$('issue-'+i);
      issue.textContent=componentIssue(diagnosis,i)||'—';
      issue.title=diagnosis?.component_reasons?.[i-1]?.join(' · ')||'';
      const mask=diagnosis?.['component_flags_'+i]||0;
      for(const p of keys){
        seed(p,i).disabled=locked;
        fix(p,i).disabled=locked||(iss&&!fix(p,i).checked);
        seed(p,i).classList.toggle('fixed',fix(p,i).checked);
      }
      for(const name of [...keys,'fraction','alpha']){
        const cell=$(name+'-result-'+i);
        const value=(v?.valid||hasModel(t))?v[name+'_'+i]:null;
        const warn=name==='tau'?mask&(1|2|32):name==='amp'?mask&(4|8):0;
        cell.classList.toggle('flagged',!!warn);
        cell.textContent=num(value,7);
        cell.title=Number.isFinite(value)?[String(value),warn?issue.title:''].filter(Boolean).join(' · '):'无有效结果';
      }
    }
    $('seed-clear').disabled=locked;
    $('seed-point').disabled=!!app.job||!t||!usable()||!!app.cfg.export_axis||
      app.cfg.model_choice==='bic'||count()!==app.cfg.components;
    const state=$('parameter-state');
    state.classList.toggle('failed',!!t&&!v.valid);
    state.textContent=c?(map?'整图回放 · ':'即时 · ')+candidateSummary(t):
      (map?'整图回放 · ':app.cfg.model_choice==='bic'?'实验性选阶 · ':app.cfg.export_axis?'外推对照 · ':'')+
      (v?.evaluation_only?'固定模型评估 · ':'')+
      (lastIterationOf(t)?'未收敛·末次迭代 · ':'')+
      (!t?'等待拟合':!v.valid?'无返回值 · '+t.reason:`有返回值 · 状态 ${v.status} · ${t.background_check.pixels} px · 窗首计数/道`);
    state.title=state.textContent;
  }
  body.addEventListener('input',e=>{
    const field=e.target;
    if(field.type==='number'){
      field.setCustomValidity(field.value!==''&&field.valueAsNumber<=0?'初值必须大于零。':'');
      $('seed-point').disabled=true;
    }
  });
  body.addEventListener('change',e=>{
    const [p,action,i]=e.target.id.split('-');
    const input=seed(p,i),box=fix(p,i);
    if(action==='fix'&&box.checked&&!input.value){
      if(!usable()||!Number.isFinite(number(p,i))){
        box.checked=false;
        input.focus();
        return say('请先填入要固定的初值。',true);
      }
      input.value=number(p,i);
    }
    if(!input.value)box.checked=false;
    input.classList.toggle('fixed',box.checked);
    if(!input.validity.valid)input.reportValidity();
    changed();
  });
  $('seed-clear').onclick=()=>{load({...app.cfg,...emptyStarts()});changed();};
  $('seed-point').onclick=()=>{
    if(!usable())return;
    const cfg={...app.cfg,...resizeStarts(app.cfg,app.cfg.components)};
    for(const p of keys)cfg[p+'_init']=Array.from({length:cfg.components},(_,j)=>
      cfg[p+'_fix'][j]?cfg[p+'_init'][j]:number(p,j+1));
    load(cfg);
    changed();
  };
  return {load,read,render,expand};
}
