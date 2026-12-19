// 文件用途：只读显示原批次评分条件、结果和下载。启动计算统一使用结合口袋审核表。
import { Button, Descriptions } from 'antd';
import { api } from '../api/client';
import type { PlanScoringInfo } from '../api/types';

/** 旧协议中的可执行状态不再用作本轮的执行授权。 */
export default function PlanScoring({ studyId, moduleId, info }: { studyId: string; moduleId: string; info: PlanScoringInfo }) {
  if (!info.supported || (!info.parameters && !info.summary)) return null;
  return <section className="card" id="a06-plan-scoring">
    <h2>原批次评分记录</h2>
    {info.parameters && <Descriptions size="small" column={1} style={{ marginTop: 12 }} items={[
      {key:'pairs',label:'固定组合／准备可用／准备NA',children:`${info.pair_count} ／ ${info.ready_pairs} ／ ${info.na_pairs}`},
      {key:'parameters',label:'本批Vina参数',children:`搜索投入 ${info.parameters.exhaustiveness}；最多姿势 ${info.parameters.num_modes}；能量差 ${info.parameters.energy_range_kcal_mol} kcal/mol；随机种子 ${info.parameters.seed}`},
    ]} />}
    {info.summary && <div className="small" id="a06-plan-scoring-summary" style={{ marginTop: 8 }}>
      有效评分 {info.summary.scored_pairs}；评分失败 {info.summary.failed_pairs}；准备NA {info.summary.na_pairs}；
      严格组合 {info.summary.strict_scored_pairs}；探索组合 {info.summary.exploratory_scored_pairs}。
      <div style={{ display:'flex',flexWrap:'wrap',gap:8,marginTop:10 }}>
        <Button href={api.a06PlanScoringExport(studyId)}>下载本批完整评分 CSV</Button>
        {moduleId !== 'A06' && <Button href={`#/studies/${studyId}/A06`}>查看本批评分与人工复核</Button>}
      </div>
    </div>}
  </section>;
}
