const labels={vix:'VIX',vvix:'VVIX',skew:'CBOE SKEW',vix9d:'VIX9D',vix3m:'VIX3M',nvda:'NVDA（美元）',sqz_gex:'SPX GEX · Squeezemetrics（十亿美元）',dix:'DIX 暗池指数（%）',dealer_gamma:'Dealer Gamma · 自算（十亿美元/1%）',pc_equity:'股票 Put/Call（Cboe）',pc_total:'总体 Put/Call（Cboe）',pc_index:'指数 Put/Call（Cboe）',dex_obelion:'净 Delta · Obelion（十亿美元）',dex_cboe:'净 Delta · 自算全链（十亿美元）',vixeq:'VIXEQ 成分股波动率（Cboe）',dspx:'DSPX 离散度指数（Cboe）'};
'use strict';
let snapshot, dailyMode = true, busy = false;
const byId = id => document.getElementById(id);
const set = (id, value) => { byId(id).textContent = value };
const finite = Number.isFinite;
const auxRow = (d,k) => d.series[k]?.history?.findLast(r=>finite(r.value));
function liveValues(d) {
  const date = d.model_date;
  if (!date || d.stress?.date !== date || Object.values(d.stress.components).some(c=>c.date!==date))
    throw Error('评分和行情日期不匹配');
  const row = k => d.series[k]?.history.find(r=>r.date===date);
  const v = k => row(k)?.value;
  const s = {
    vix:v('vix'), vvix:v('vvix'), skew:v('skew'),
    vixeqVix:v('vixeq')/v('vix'), vixVxv:v('vix')/v('vix3m'), vix9dVix:v('vix9d')/v('vix'),
    pcEquity:v('pc_equity'), pcIndex:v('pc_index'), pcTotal:v('pc_total'),
    spxGex:v('sqz_gex'), dealerGamma:v('dealer_gamma'),
    netDelta:v('dex_obelion') ?? row('dex_cboe')?.replica
  };
  if(!Object.values(s).every(finite)) throw Error('核心指标同日行情不完整');
  for(const k of ['nvda','dspx']) s[k]=auxRow(d,k)?.value ?? null;
  if(Math.abs(dailyScore(s,d.stress)-d.stress.partial_score)>.11) throw Error('评分复核未通过');
  return s;
}

function dailyScore(s,m) {
  const rows = [[s.vix,14,36,15],[s.vvix,85,135,10],[s.vixVxv,.88,1.12,9],
    [s.vix9dVix,.88,1.12,6],[s.pcEquity,.5,.9,6],[s.pcTotal,.8,1.35,5],
    [s.pcIndex,1,1.4,4],[s.vixeqVix,2.5,1.35,15]];
  for(const [key,x,weight] of [['gex',s.spxGex,12],['dealer_gamma',s.dealerGamma,10],['net_delta',s.netDelta,8]]) {
    const c=m[key+'_calibration'];
    if(m.components[key]) rows.push([x,c.p50,c.p1,weight]);
  }
  if(rows.reduce((t,r)=>t+r[3],0)!==m.available_max) throw Error('分项权重不匹配');
  const score = rows.reduce((t,[x,a,b,w])=>t+Math.round(100*w*clamp((x-a)/(b-a),0,1)),0)/100;
  if(!finite(score)) throw Error('校准门槛无效');
  return score;
}

// 只有一个尚未确定的条件可能改变优先级时，才暂停判定。
function dailyRegime(s,m) {
  const g=m.gex_calibration, d=m.dealer_gamma_calibration, n=m.net_delta_calibration;
  const pending = {stage:0,title:'阶段待验证 · 存档不足',color:'neutral'};
  const macro=(s.pcIndex>=1.25 && s.pcEquity>=.8) || s.dealerGamma<=d.p1;
  if((s.vix>=26 && (s.vixVxv>=1 || s.vvix>=110)) || (s.spxGex<=g.p10 && s.dealerGamma<=d.p10))
    return {stage:3,title:macro?'阶段三升级：宏观全面防御':'阶段三：负反馈翻转与 Vanna 踩踏加速期',color:'red',macroDefense:macro};
  if(s.spxGex<=g.p10 && !finite(d.p10)) return pending;
  if(s.spxGex>=g.p60 && s.vix<18 && s.skew<158) {
    if(!finite(d.p60)) return pending;
    if(s.dealerGamma>=d.p60) return {stage:1,title:'阶段一：缩圈与离散稳态期',color:'green'};
  }
  if(s.vixVxv<1 && s.vvix<110 && s.skew<155 && s.spxGex<g.p60 && s.vixeqVix<2) {
    if(!finite(n.p40)) return pending;
    if(s.netDelta>=n.p40) return {stage:4,title:'阶段四：极端出清与反向 Vanna 修复期',color:'blue'};
  }
  return {stage:2,title:'阶段二：拥挤见顶与先遣撤退期',color:'amber'};
}
function dailyCheck(item,s,m) {
  if(item.id==='risk_3') return finite(m.dealer_gamma_calibration.p1) ? s.dealerGamma<=m.dealer_gamma_calibration.p1 : null;
  if(item.id==='reset_1') return finite(m.net_delta_calibration.p40) ?
    s.spxGex>m.gex_calibration.p20 && s.netDelta>=m.net_delta_calibration.p40 : null;
  return item.checkAuto(s);
}
function dailyStatus(item,v,s) {
  if(item.key==='dspx' && activeScenarioKey==='live' && auxRow(snapshot,'dspx')?.date!==snapshot.model_date)
    return 'pending';
  const k={dealerGamma:'dealer_gamma',spxGex:'gex',netDelta:'net_delta'}[item.key];
  if(!k) return item.evalStatus(v,s);
  const c=snapshot.stress[k+'_calibration'];
  if(!finite(c.p1)) return 'pending';
  return v<=(c.p10??c.p1)?'red':v<c.p50?'amber':'green';
}

function decorate(s,regime) {
  const m=snapshot.stress, d=m.dealer_gamma_calibration,n=m.net_delta_calibration,g=m.gex_calibration;
  const live=activeScenarioKey==='live';
  set('basis',live?snapshot.model_date+' · 核心指标日终':(activeScenarioKey?SCENARIOS[activeScenarioKey].label:'手动推演')+' · 非实际行情');
  for(const k of ['nvda','dspx']) {
    const date=auxRow(snapshot,k)?.date;
    set('hint-'+k,live?'辅助 · '+(date||'暂无'):findIndicatorMeta(k).thresholdText);
  }
  set('aux-dates',live?'辅助指标（不计分）：'+['nvda','dspx','dix'].map(k=>
    k.toUpperCase()+' '+(auxRow(snapshot,k)?.date||'暂无')).join(' ｜ '):'');
  set('mode',live?'每日行情':dailyMode?'手动推演 · 每日分位门槛':'历史推演 · 原版固定门槛');
  set('progress',dailyMode?'Dealer Gamma '+d.window+' / '+d.min_required+' 日 · 净 Delta '+n.window+' / '+n.min_required+' 日。'+
    (m.available_max<100?'存档未满的分项不计分，相关条件待验证。':'全部分项已计入。'):'模拟值不写入存档。');
  if(live) set('stress-score',m.partial_score.toFixed(1));
  if(dailyMode && m.available_max<100) {
    byId('stress-score').className='text-2xl font-bold text-slate-800';
    byId('stress-bar').className='h-full bg-blue-800 rounded-full';
  }
  const floor=dailyMode?d.p1:-8.6;
  const maxD=Math.max(10,Math.ceil(Math.abs(s.dealerGamma)),Math.ceil(Math.abs(floor??0)));
  const maxG=Math.max(dailyMode?25:130,Math.ceil(Math.abs(s.spxGex)));
  const maxN=Math.max(150,Math.ceil(Math.abs(s.netDelta)));
  updateZeroCenteredBar('gauge-dealer-bar',s.dealerGamma,maxD);
  updateZeroCenteredBar('gauge-gex-bar',s.spxGex,maxG);
  updateZeroCenteredBar('gauge-delta-bar',s.netDelta,maxN);
  set('dealer-max','+'+maxD+'B');
  set('gex-min','−'+maxG+'B'); set('gex-max','+'+maxG+'B');
  set('delta-min','−'+maxN+'B'); set('delta-max','+'+maxN+'B');
  set('gauge-delta-val',s.netDelta.toFixed(2)+'B');
  const marker=byId('floor-marker');
  marker.hidden=!finite(floor);
  set('floor-label',finite(floor)?(dailyMode?'P1 ':'底线 ')+floor.toFixed(2)+'B':'P1 待验证');
  if(finite(floor)){
    marker.style.left=50+50*floor/maxD+'%';
    marker.title=byId('floor-label').textContent;
  } else {
    set('dealer-buffer-text','等待 60 日存档');
    byId('dealer-buffer-text').className='text-slate-500';
  }
  for(const [key,c] of [['spxGex',g],['dealerGamma',d],['netDelta',n]]) {
    const meta=findIndicatorMeta(key);
    set('hint-'+key,!dailyMode?meta.thresholdText:finite(c.p1)?
      (finite(c.p10)?'P10 ':'P1 ')+(c.p10??c.p1).toFixed(2)+'B · P50 '+c.p50.toFixed(2)+'B':'分位门槛待验证');
  }
  for(const item of [...CHECKLIST_RISK,...CHECKLIST_RESET]) {
    const row=byId('row-'+item.id);
    if(item.id==='risk_3' || item.id==='reset_1'){
      const risk=item.id==='risk_3';
      row.querySelector('span').textContent=dailyMode?(risk?'Dealer Gamma 跌至存档 P1':'GEX 与净 Delta 同时修复'):item.text;
      row.querySelector('.flex-1 > div:last-child').textContent=dailyMode?(risk?'Dealer Gamma ≤ P1':'GEX > P20 且净 Delta ≥ P40'):(risk?item.sub:'GEX > −30B 且净 Delta ≥ 0');
    }
    const pending=dailyMode && dailyCheck(item,s,m)===null;
    const check=byId('chk-'+item.id);
    check.indeterminate=pending && manualChecklistState[item.id]===undefined;
    if(pending) set('auto-'+item.id,'待验证');
  }
  for(const [key,items] of [['risk',CHECKLIST_RISK],['reset',CHECKLIST_RESET]]) {
    const count=dailyMode?items.filter(i=>dailyCheck(i,s,m)===null).length:0;
    if(count) byId('checklist-'+key+'-count').textContent+=' · '+count+' 待验证';
  }
}

function node(tag,text,css='') {
  const el=document.createElement(tag); el.textContent=text; el.className=css; return el;
}
function details(d) {
  set('snapshot',d.generated_at.slice(0,16).replace('T',' ')+' UTC');
  byId('notes').replaceChildren(...d.summary.map(r=>node('p',r.text,'text-slate-700')));
  const parts=byId('parts'); parts.replaceChildren();
  for(const c of Object.values(d.stress.components)) parts.append(node('div',c.label+' · '+c.input+' ｜ '+c.score.toFixed(2)+' / '+c.max+' · '+c.rule));
  const dg=d.series.dealer_gamma.history.find(r=>r.date===d.model_date);
  parts.append(node('p',d.model_date+' · SPX '+dg.spot+' · Gamma Flip '+(dg.flip??'扫描范围内未找到')+' · '+dg.contracts+' 份合约'));
  const history=byId('history'); history.replaceChildren();
  for(const [k,name] of Object.entries(labels)){
    const series=d.series[k], a=series?.history||[], last=a.at(-1);
    const card=node('article',''); history.append(card);
    card.append(node('div',name,'text-slate-600'),node('strong',last?last.value.toFixed(2):'暂无','block text-lg'),node('div',last?.date??''));
    if(!last) continue;
    const values=a.slice(-60).map(r=>r.value), min=Math.min(...values), span=Math.max(...values)-min;
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 180 46');
    const line=document.createElementNS(svg.namespaceURI,'polyline');
    line.setAttribute('points',values.map((y,i)=>(i*178/(values.length-1||1)+1)+','+(span?42-(y-min)*38/span:23)).join(' '));
    line.setAttribute('fill','none'); line.setAttribute('stroke','#1e40af');line.setAttribute('stroke-width',1.8);
    svg.append(line); card.append(values.length>1?svg:node('div','仅 1 日存档','py-3 text-slate-500'));
    const link=node('a','数据来源');link.href=series.source;link.target='_blank';link.rel='noopener';card.append(link);
    const c=series.check;
    if(c) {
      const label=c.error?'核验失败':!c.consistent?'超出容差':!c.current?'最新日未对齐':'一致';
      const link=node('a','Yahoo '+label+(c.dates?' · '+c.dates.length+' 日至 '+c.dates.at(-1)+' · 最大偏差 '+c.max_abs_diff_pct+'%':''),'block');
      link.href=c.source; link.target='_blank';link.rel='noopener';card.append(link);
    }
  }
}
function setupInputs(values) {
  for(const [k,x] of Object.entries(values)){
    const meta=findIndicatorMeta(k);
    meta.decimals=['vixeqVix','vixVxv','vix9dVix','spxGex','dealerGamma'].includes(k)?3:2;
    for(const type of ['range','num']){
      const el=byId(type+'-'+k);
      el.min=finite(x)?Math.min(meta.min,Math.floor(x*1000)/1000):meta.min;
      el.max=finite(x)?Math.max(meta.max,Math.ceil(x*1000)/1000):meta.max;
      el.step=10**(-meta.decimals); el.setAttribute('aria-label',meta.name);
    }
  }
}
async function refresh(reset=false) {
  if(busy) return;
  busy=true;
  try {
    const res=await fetch('data.json?t='+Date.now(),{cache:'no-store'});
    if(!res.ok) throw Error('HTTP '+res.status);
    const next=await res.json(), values=liveValues(next);
    const initial=!snapshot;
    const warnings=[...next.errors];
    if(Date.now()-Date.parse(next.model_date+'T21:00:00Z')>4*86400000) warnings.push('行情超过 4 天未更新，请核查。');
    if(Date.now()-Date.parse(next.generated_at)>72*3600000) warnings.push('快照超过 72 小时未更新。');
    snapshot=next;
    SCENARIOS.live={label:'每日行情 '+next.model_date,values};
    if(initial) {
      buildIndicatorPanels();buildChecklists();
      document.querySelector('header').hidden=false;document.querySelector('main').hidden=false;
      initCharts();
    }
    setupInputs(values);
    if(initial || reset || activeScenarioKey==='live') {
      if(reset || initial || SCENARIOS.live.label!==byId('basis').dataset.loaded) manualChecklistState={};
      byId('basis').dataset.loaded=SCENARIOS.live.label;
      dailyMode=true; activeScenarioKey='live';state={...values};
      updateDashboard();
    }
    details(next);
    set('warnings',warnings.join('；'));
    byId('boot').hidden=true;
  } catch(err) {
    console.error(err);
    if(snapshot && byId('boot').hidden){
      if(reset) applyScenario('live');
      set('warnings','更新失败，保留上次快照：'+err.message);
    } else {
      document.querySelector('header').hidden=true;document.querySelector('main').hidden=true;
      byId('boot').replaceChildren('无法加载日终行情：'+err.message+'。',node('button','重新加载','underline'));
      byId('boot').querySelector('button').onclick=()=>location.reload();
    }
  } finally {busy=false}
}
if(typeof document!=='undefined'){
  document.querySelectorAll('.scenario-btn').forEach(btn=>btn.onclick=()=>applyScenario(btn.dataset.scenario));
  byId('btn-reset').onclick=()=>refresh(true);
  byId('reload').onclick=()=>refresh(false);
  refresh();
  setInterval(()=>refresh(),3600000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
}
