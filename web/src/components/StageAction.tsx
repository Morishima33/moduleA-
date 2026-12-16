import { Button, message } from 'antd';
import { locateStage } from '../lib/locateStage';
import type { ModuleView } from '../api/types';

/** 只定位页面现有操作。决定、提交资格和阶段状态沿用服务器结果。 */
function action(view: ModuleView, dirty: boolean): [string, string] {
  const id = view.module.module_id;
  const review = view.review;
  const code = view.state.code;
  if (view.trial_preparation) return ['trial-preparation-summary', '查看准备摘要'];
  if (view.tasks.some(t => ['queued', 'running'].includes(t.state))) return ['module-tasks', '查看任务进度'];
  if (id === 'A02' && dirty) return ['disease-scope-review', '保存范围前核对'];
  if (id === 'A02' && view.disease_workflow && !review.already_approved) {
    const step = view.disease_workflow.current_step;
    if (step === 1) return ['disease-workflow-guide', '检查疾病资料'];
    if (step === 2 && view.disease_scope) return ['disease-scope-review', '核对疾病范围'];
    if (step === 3 && view.normalization) return ['normalization-review', '前往身份核查'];
    if (step === 4 && view.normalization?.preview) return ['normalization-confirmation', '核对身份处理'];
  }
  if (review.can_review && !review.already_approved && review.run_id && !['idle','ready','stale','failed','running','incomplete','unavailable','history'].includes(code)) {
    return ['module-review-panel', review.allowed_decisions.includes('approved') ? '复核 ' + id : '查看待处理事项'];
  }
  if (id === 'A07' && !review.already_approved && code !== 'stale' && view.special.report_files?.length) return ['module-report-downloads', '下载报告'];
  if (review.already_approved || ['approved','published'].includes(code)) return ['module-review-panel', '查看复核结果'];
  if (view.plan_stages?.stages.some(s => s.stage === id && s.enabled)) return ['plan-stages', '前往执行 ' + id];
  if (id === 'A03' && view.plan_stages?.plan_mode === 'personalized' && (!view.run || code === 'stale')) {
    return ['intersection-input-review', '核对交集输入'];
  }
  if (code === 'idle' && view.module.depends_on.length) return ['stage-prerequisites', '查看前置步骤'];
  if (id === 'A03_SELECT' && view.plan_compounds) return ['plan-compounds', '核对成分名单'];
  if (id === 'A05' && view.plan_a05) return ['plan-a05-tasks', '前往富集分析'];
  if (id === 'A06_PREP' && view.plan_preparation_ui) return ['plan-preparation', '查看对接准备'];
  if (id === 'A07' && view.plan_reports) return ['plan-reports', '查看报告生成条件'];
  if (id === 'A06' && view.automatic_docking) return ['module-automatic-docking', '查看对接和缺项'];
  if (id === 'A06' && view.plan_scoring) return ['a06-plan-scoring', '查看评分条件'];
  if (id === 'A01' && view.plan_a01 && !view.special.system_component_publication) return ['plan-a01-tasks','查看方剂计算条件'];
  if (code !== 'idle' && view.operation_guide && !view.special.system_component_publication && !view.special.historical_disease_source) {
    return ['module-operation-guide', '查看下一步'];
  }
  return ['module-review-panel', '查看当前状态'];
}

export default function StageAction({ view, dirty = false }: { view: ModuleView; dirty?: boolean }) {
  if (view.historical) return null;
  const [target, label] = action(view, dirty);
  function locate() {
    if (!locateStage(target) && !locateStage('module-review-panel')) message.info('正在读取本批结果。');
  }
  return <Button id="stage-action" data-target={target} type="primary" onClick={locate}>{label}</Button>;
}
