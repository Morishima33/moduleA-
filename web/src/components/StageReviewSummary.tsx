// 复核只显示接口返回的本批结果。详情、待核证据及决定沿用各阶段原有操作。
import type { ModuleView } from '../api/types';
import { locateStage } from '../lib/locateStage';

const titles: Record<string, string> = {
  A00: '研究登记和方案', A01: '方剂成分与靶点', A02: '疾病范围与靶点', A03: '交集与候选成分',
  A03_SELECT: '对接候选名单', A04: '蛋白互作网络', A05: 'GO 和 KEGG 富集',
  A06_PREP: '对接对象与准备结果', A06: '评分、构象与未评分原因', A07: '报告及结论',
};

export default function StageReviewSummary({ view }: { view: ModuleView }) {
  const id = view.module.module_id;
  const pending = view.focus.filter(item => item.tier === 'must_handle');
  const special = view.special;
  const target = id === 'A00' && view.creation_plan ? 'creation-plan-summary'
    : id === 'A07' && special.report_files?.length ? 'module-report-downloads'
    : id === 'A03_SELECT' && view.plan_compounds ? 'plan-compounds'
    : id === 'A03_SELECT' && view.compound_selection ? 'module-compound-selection'
    : id === 'A05' && special.plan_enrichment && !view.display_revision?.current?.matches_input && !view.display_revision?.module_current?.record ? 'plan-a05-results'
    : (view.automatic_docking?.connection || view.automatic_docking?.latest) ? 'module-automatic-docking'
    : id === 'A06' && view.docking_review && !view.docking_trial ? 'module-docking-matrix'
    : id === 'A06_PREP' && view.plan_preparation_ui ? 'plan-preparation'
    : 'module-results';
  return <section className="card formula-summary" aria-label={id + ' 复核摘要'}>
    <h2>{titles[id] || view.module.title_zh}</h2>
    {view.kpis.length > 0 && <dl>{view.kpis.map((k, i) =>
      <div key={i}><dt>{k.label_zh}</dt><dd title={k.note_zh}>{k.text}</dd></div>)}</dl>}
    {view.review.blocked_reason_zh && <p>{view.review.blocked_reason_zh}</p>}
    {pending.map((item, i) => <p key={i}><strong>{item.title_zh}</strong> {item.body_zh}</p>)}
    <div style={{display:'flex',gap:14,flexWrap:'wrap'}}>
      <button type="button" onClick={() => locateStage(target) || locateStage('module-results')}>{target === 'module-report-downloads' ? '下载本批报告' : '查看本批结果'}</button>
      <button type="button" onClick={() => locateStage('module-details')}>明细与来源</button>
      {special.ppi_identity && <button type="button" onClick={() => locateStage('ppi-identity-evidence')}>查看蛋白身份依据</button>}
      {!!pending.length && <button type="button" onClick={() => locateStage('module-focus')}>查看待核依据</button>}
    </div>
    <button type="button" className="formula-go" onClick={() => locateStage('formula-decision')}>查看复核决定 ↓</button>
  </section>;
}
