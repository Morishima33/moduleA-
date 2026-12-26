// 使用真实组件和客户端，以合成记录检查审核表、冻结条件及两种入口的请求绑定。
import { after, test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

// 仅转换内存中的测试模块，不打开网站端口，不向研究服务发请求。
const server = await createServer({
  configFile:false, plugins:[react()], appType:'custom', optimizeDeps:{noDiscovery:true},
  server:{middlewareMode:true, hmr:false, watch:null},
});
after(()=>server.close());
const { ReviewForm, LayerReports } = await server.ssrLoadModule('/src/components/PocketReview.tsx');
const { api } = await server.ssrLoadModule('/src/api/client.ts');
const row = {
  id:'p1',target_id:'target',symbol:'TEST',protein_name:'示例蛋白',species:'示例物种',
  uniprot:'TEST-ID',structure_source:'示例来源',structure_id:'S1',chains:['A'],ligand:'LIG',
  grade:'B',sources:['https://example.org/source','javascript:invalid'],pmids:['123'],dois:['10.12/demo'],
  key_residues:['A:RES1'],rank:1,probability:0.5,mean_plddt:86,min_plddt:74,max_pae:8,
  overlap:{experimental:1,predicted:2,common:['A:RES1'],count:1,coverage:1,ratio:0.5,critical:true},
  quality_ok:true,eligible:true,included:true,strategy:'priority',reason_zh:'示例证据',
};
const checked = {
  state:'review',historical:false,reason_zh:'核查完成',context_hash:'input',review_hash:'record',
  required_choices:[],choices:{},strategies:['priority'],can_freeze:true,rows:[row],
  counts:{total:1,a:0,b:1,insufficient:0,quality:1,included:1,excluded:0,pairs:37},
};

/** 实际渲染组件并核对服务端没有收到提交。 */
function render(info) {
  return renderToStaticMarkup(createElement(ReviewForm,{info,submit:()=>assert.fail('读取时不得提交')}));
}

/** 检查指定按钮自身的状态，避免页面上另一个按钮的属性误判。 */
function disabled(html,label) {
  const button=html.match(/<button\b[^>]*>.*?<\/button>/gs)?.find(item=>item.includes(label));
  assert.ok(button,label);
  return /\bdisabled=/.test(button);
}

test('首次核查和历史记录不预选策略，手动核查前不放行评分',()=>{
  for(const state of ['ready','historical','waiting','failed']){
    const html=render({...checked,state,strategies:[],review_hash:'',rows:[],can_freeze:false});
    const boxes=html.match(/<input[^>]+type="checkbox"[^>]*>/g);
    assert.equal(boxes.length,3);
    assert.ok(boxes.every(item=>!item.includes('checked=')));
    for (const label of ['实验结合位点','优先预测位点','常规预测位点']) assert.ok(html.includes(label));
    assert.ok(disabled(html,'核查候选口袋'));
    assert.ok(disabled(html,'确认冻结并启动对接'));
    assert.match(html,/未选策略/);
    if(state==='historical') assert.match(html,/旧规则下的结果需重新复核/);
  }
});

test('审核表显示后端数量、来源、残基、质控和判定，拒绝非网页链接',()=>{
  const html=render(checked);
  assert.equal(disabled(html,'确认冻结并启动对接'),false);
  for(const text of ['候选蛋白总数','证据不足','最终可对接','预计对接组合','>37<','示例蛋白','TEST-ID',
    '示例物种','S1','LIG','A:RES1','50%','100%','示例证据','平均 pLDDT','最低 pLDDT','最大 PAE',
    'href="https://example.org/source"','href="https://pubmed.ncbi.nlm.nih.gov/123/"','href="https://doi.org/10.12/demo"'])
    assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/href="javascript:/);
});

test('多位点未选和无合格位点均不可冻结，冻结后只允许按原选择继续',()=>{
  const multiple={...checked,required_choices:['target'],rows:[{...row,included:false},{...row,id:'p2',included:false}]};
  const html=render(multiple);
  assert.ok(disabled(html,'确认冻结并启动对接'));
  assert.match(html,/请为以下蛋白各选一个位点。TEST/);
  assert.equal(html.match(/type="radio"/g)?.length,2);
  const blocked=render({...checked,can_freeze:false,reason_zh:'没有合格口袋',rows:[{...row,eligible:false,included:false}]});
  assert.ok(disabled(blocked,'确认冻结并启动对接'));
  assert.match(blocked,/没有合格口袋/);
  const frozen=render({...multiple,state:'frozen',choices:{target:'p2'}});
  assert.equal(disabled(frozen,'按已冻结位点继续对接'),false);
  assert.doesNotMatch(frozen,/type="radio"|核查候选口袋（不对接）/);
  assert.doesNotMatch(render({...checked,state:'completed'}),/确认冻结并启动对接/);
});

test('正式和独立试跑分别绑定版本，冻结只提交复核版本与人工选择',async t=>{
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,options)=>{
    if(url.endsWith('/session'))return Response.json({token:'test-token'});
    calls.push({url:new URL(url).pathname+new URL(url).search,options});
    return Response.json(options.method==='GET'?checked:{task:{state:'queued'}});
  });
  for (const scope of [{},{trial_id:'task_trial'}]){
    const path='/api/v1/studies/study_test/analysis-plan/pocket-review';
    const input={context_hash:'input',...scope};
    const prepare={...input,action:'prepare',strategies:['priority','standard']};
    const freeze={...input,action:'freeze',review_hash:'record',choices:{target:'p2'}};
    await api.pocketReview('study_test',scope.trial_id);
    await api.submitPocketReview('study_test',prepare);
    await api.submitPocketReview('study_test',freeze);
    const [get,execute,confirm]=calls.splice(0);
    assert.equal(get.url,path+(scope.trial_id?'?trial_id=task_trial':''));
    assert.equal(get.options.method,'GET');
    assert.equal(get.options.body,undefined);
    for(const [entry,body] of [[execute,prepare],[confirm,freeze]]){
      assert.equal(entry.url,path);
      assert.equal(entry.options.method,'POST');
      assert.equal(entry.options.headers['X-ModuleA-Token'],'test-token');
      assert.deepEqual(JSON.parse(entry.options.body),body);
    }
  }
});

const {countHits}=await server.ssrLoadModule('/src/components/LayerMatrix.tsx');
test('按母体去重、严格小于阈值、D 和 NA 不纳入',()=>{
  const rows=[['one','A',-8],['one','B',-7],['other','C*',-8.001],['skip','D',-10],['na','NA',null],['equal','A',-6]]
    .map(([parent,grade,score])=>({parent,grade,score}));
  assert.equal(countHits(rows,['A','B'],-6),1);
  assert.equal(countHits(rows,['A','B'],-8),0);
  assert.equal(countHits(rows,['A','B','C','C*'],-8),1);
});

const {AppContext}=await server.ssrLoadModule('/src/lib/appContext');
test('A07 的每个模式分别下载本批两份文档，保留独立试跑的编号',()=>{
  const reports=['strict','standard','extended'].map(mode=>({mode,job:'run_'+mode,summary:'计数'}));
  const html=renderToStaticMarkup(createElement(AppContext.Provider,{value:{refreshTick:1}},
    createElement(LayerReports,{review:{reports},studyId:'study_1',trialId:'task_2'})));
  for(const row of reports){
    for(const kind of ['main','brief']){
      assert.ok(html.includes('/studies/study_1/analysis-plan/pocket-review?job='+row.job+
        '&amp;trial_id=task_2&amp;report='+kind));
    }
  }
  assert.equal(html.split('下载主报告').length,4);
});
