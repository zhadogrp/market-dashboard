const fs=require('node:fs'), assert=require('node:assert/strict'), vm=require('node:vm');
const d=JSON.parse(fs.readFileSync(process.argv[2] || 'data.json','utf8'));
const html=fs.readFileSync('index.html','utf8');
const inline=html.split('<script>')[1].split('</script>')[0];
const engine=vm.runInNewContext(inline+'\n'+fs.readFileSync('daily.js','utf8')+
  '\n;({liveValues,dailyRegime,dailyCheck,dailyScore,detectRegime,SCENARIOS,CHECKLIST_RISK,CHECKLIST_RESET})');
const s=engine.liveValues(d), m=d.stress;
assert.equal(Object.keys(s).length,14);
assert.equal(engine.CHECKLIST_RISK.length+engine.CHECKLIST_RESET.length,8);
assert.equal(m.available_max,82+(m.dealer_gamma_calibration.window>=60?10:0)+(m.net_delta_calibration.window>=60?8:0));
assert.ok(Math.abs(engine.dailyScore(s,m)-m.partial_score)<.11);
assert.throws(()=>engine.liveValues({...d,model_date:'1900-01-01'}));
for(const [key,stage] of Object.entries({stage1:1,stage2:2,stage3_ext:3,stage4:4}))
  assert.equal(engine.detectRegime(engine.SCENARIOS[key].values).stage,stage,key);
const empty={gex_calibration:{p1:-3,p10:1,p20:2,p50:5,p60:6},dealer_gamma_calibration:{window:59},net_delta_calibration:{window:59}};
const full={...empty,dealer_gamma_calibration:{p1:-9,p10:-5,p50:0,p60:2,window:60},net_delta_calibration:{p1:-120,p40:-10,p50:0,window:60}};
const base={...s,spxGex:7,dealerGamma:2,netDelta:0,vix:17,vvix:90,skew:145,vixVxv:.9,vixeqVix:1.8};
const stage=(diff,c=full)=>engine.dailyRegime({...base,...diff},c).stage;
assert.equal(stage({},empty),0);
assert.equal(stage({vix:26,vvix:110},empty),3);
assert.equal(stage({}),1);
assert.equal(stage({skew:166}),2);
assert.equal(stage({spxGex:1,dealerGamma:-5}),3);
assert.equal(stage({spxGex:3,netDelta:-10}),4);
assert.equal(stage({spxGex:3},empty),0);
assert.equal(engine.dailyCheck(engine.CHECKLIST_RISK[2],base,empty),null);
assert.equal(engine.dailyCheck(engine.CHECKLIST_RESET[0],base,empty),null);
assert.equal(engine.dailyCheck(engine.CHECKLIST_RISK[2],{...base,dealerGamma:-9},full),true);
assert.equal(engine.dailyCheck(engine.CHECKLIST_RESET[0],base,full),true);
assert.equal(engine.dailyScore({...base,vix:36,vvix:135,vixVxv:1.12,vix9dVix:1.12,pcEquity:.9,
  pcTotal:1.35,pcIndex:1.4,vixeqVix:1.35,spxGex:-3,dealerGamma:-9,netDelta:-120},
  {...full,available_max:100,components:{gex:{},dealer_gamma:{},net_delta:{}}}),100);
console.log('Verified',d.model_date,m.partial_score,m.available_max,engine.dailyRegime(s,m).title);
