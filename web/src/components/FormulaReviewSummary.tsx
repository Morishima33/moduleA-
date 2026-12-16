// A01 复核入口只展示当前运行已归档的数量，入血证据单列。
import { locateStage } from '../lib/locateStage';
import type { ModuleView } from '../api/types';

/** 只有实际提供的数字才展示，保留明确为零的项目。 */
function Count({ label, count, unit }: { label: string; count?: number | null; unit: string }) {
  if (count == null) return null;
  return <div><dt>{label}</dt><dd>{count.toLocaleString('zh-CN')} {unit}</dd></div>;
}

/** 从摘要定位同一页的证据或决定，不修改表单。 */
function locate(id: string) {
  const area = document.getElementById(id);
  if (!area) return;
  if (id === 'blood-component-evidence') {
    const details = area.querySelector('details:has(table)');
    if (details instanceof HTMLDetailsElement) details.open = true;
  }
  area.tabIndex = -1;
  area.focus({ preventScroll: true });
  area.scrollIntoView({ block: 'start' });
}

/** 复核对象是交给 A03 的方剂靶点，关联证据与候选分组分开说明。 */
export default function FormulaReviewSummary({ view }: { view: ModuleView }) {
  const formula = view.input_audit?.formula;
  if (!view.run || !formula || formula.run_id !== view.run.run_id) return null;
  const blood = view.blood_component_evidence?.a01_run_id === formula.run_id ? view.blood_component_evidence : null;
  return <section className="card formula-summary" aria-label="A01 复核摘要">
    <h2>本批方剂结果</h2>
    <p>请确认是否同意 A03 使用本批方剂靶点与疾病靶点取交集。</p>
    <dl>
      <Count label={formula.component_label_zh} count={formula.component_count} unit="组" />
      <Count label="成分与人类基因关系" count={formula.relationship_count} unit="条" />
      <Count label="方剂标准化靶点" count={formula.target_count} unit="个" />
      <Count label="已排除的靶点身份问题" count={formula.excluded_identity_count} unit="组" />
      <Count label="靶点身份待核" count={formula.unresolved_identity_count} unit="组" />
    </dl>
    {blood && <>
      <h3>入血成分证据</h3>
      <dl>
        <Count label="已关联原成分" count={blood.linked_count} unit="项" />
        <Count label="新增候选" count={blood.added_count} unit="项" />
        <Count label="入血成分待核" count={blood.pending_count} unit="项" />
      </dl>
      <p className="small muted">新增候选单独登记。只有已核实的靶点关系参与交集。</p>
      <button type="button" onClick={() => locate('blood-component-evidence')}>查看入血成分和来源</button>
    </>}
    <div><button type="button" onClick={() => locateStage('a01-pending-inputs')}>查看靶点核验记录</button></div>
    <button type="button" className="formula-go" onClick={() => locate('formula-decision')}>填写复核决定 ↓</button>
  </section>;
}
