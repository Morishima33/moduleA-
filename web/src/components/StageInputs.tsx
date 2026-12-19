// 补充资料始终回到可写入的来源阶段，保留往下游传递时的原件、版本和审批检查。
import { Button } from 'antd';
import type { ModuleView } from '../api/types';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';
import { locateStage } from '../lib/locateStage';

export default function StageInputs({ studyId, view, onImport }: {
  studyId: string; view: ModuleView; onImport: () => void;
}) {
  const id = view.module.module_id;
  const capabilities = useApp().session?.capabilities;
  const sourcesAvailable: ('formula'|'disease')[] = [];
  if ((id === 'A00' || id === 'A01') && capabilities?.system_acquisition) sourcesAvailable.push('formula');
  if ((id === 'A00' || id === 'A02') && capabilities?.system_disease_acquisition) sourcesAvailable.push('disease');
  const local: [string, string][] = [];
  const upstream: Record<string, string> = {
    A01:'方剂、入血成分和靶点', A02:'疾病资料和范围', A03:'交集输入',
    A03_SELECT:'候选成分', A04:'网络与受体名单', A05:'富集分析', A06_PREP:'对接准备', A06:'评分与缺项',
  };
  if (id === 'A01') {
    if (view.run) local.push(['blood-upload','上传入血成分'], ['a01-pending-inputs','核对靶点身份']);
    local.push(['supplemental-targets','补充靶点']);
  }
  if (id === 'A02') {
    if (view.source_uploads) local.push(['disease-source-inputs','疾病原件']);
    if (view.disease_scope) local.push(['disease-scope-review','疾病范围']);
    if (view.normalization) local.push(['normalization-review','基因身份']);
  }
  if (id === 'A03') local.push(['supplemental-targets','补充交集与独立富集']);
  if (id === 'A03_SELECT' && view.plan_compounds) local.push(['plan-compounds','核对候选名单']);
  if (id === 'A04' && view.special.ppi_identity) local.push(['ppi-identity-evidence','核对蛋白身份']);
  if (id === 'A05') local.push(['independent-a05','另导入基因做独立富集']);
  if (view.plan_selection_ui) local.push(['plan-selection','受体名单与对接输入']);
  if (view.plan_preparation_ui) local.push(['plan-preparation','核对准备参数']);
  if (id === 'A06' || id === 'A06_PREP') local.push(['a06-pocket-review','结合口袋筛选策略']);
  if (view.automatic_docking?.connection || view.automatic_docking?.latest) local.push(['module-automatic-docking','原对接资料与缺项']);
  if (view.plan_reports) local.push(['plan-reports','核对报告输入']);
  const sources = id === 'A03_SELECT' ? ['A01','A03'] : view.module.depends_on;
  if (!local.length && !sourcesAvailable.length && !sources.some(source => source !== 'A00')) return null;
  return <details id="stage-inputs" className="stage-inputs">
    <summary>补充资料</summary>
    <div>
      {local.map(([target, label]) => <Button key={target} data-input={target} onClick={() => {
        if (target === 'independent-a05' || target === 'supplemental-targets') onImport();
        if (!locateStage(target)) locateStage('stage-inputs');
      }}>{label}</Button>)}
      {sourcesAvailable.map(sourceSection =>
        <Button key={sourceSection} href={hrefFor({page:'creation-sources',studyId,sourceSection})}>
          {sourceSection === 'formula' ? '方剂来源' : '疾病来源'}
        </Button>)}
      {sources.filter(source => source !== 'A00').map(source => <Button key={source}
        href={hrefFor({page:'study', studyId, moduleId:source, focus:'inputs'})}>{source} {upstream[source]}</Button>)}
    </div>
    <p className="small muted">修改来源后，按新版资料核验。旧结果保留，受影响的步骤需重新计算。</p>
  </details>;
}
