// 旧版试算只读保留矩阵、已选位点与历史复核记录。
import {Alert, Button, Collapse, Modal, Progress, Table, Tag} from 'antd';
import {useEffect, useState} from 'react';
import type {DockingTrialInfo, TrialReceptor} from '../api/types';
import DockingScoreMatrix from './DockingScoreMatrix';
import {useApp} from '../lib/appContext';

const modeLabel: Record<string, string> = {
  fixed_site: '预先固定的共晶位点', predicted_sites: '预测位点探索', partitioned_blind: '分区盲搜',
};

/** 每个分数保留区域、原精度及NA原因，宽矩阵只在容器内滚动。 */
function Scores({info, heatmap = false}: {info: DockingTrialInfo; heatmap?: boolean}) {
  const matrix = info.matrix;
  if (!matrix) return null;
  if (heatmap && matrix.heatmap_svg) return <div style={{overflowX: 'auto'}}>
    <div style={{minWidth: 670, maxWidth: 940, margin: '0 auto'}}
      className="bilingual-heatmap" dangerouslySetInnerHTML={{__html: matrix.heatmap_svg}}/>
  </div>;
  const targets = heatmap ? matrix.columns.filter(c => matrix.heatmap_targets.includes(c.id)) : matrix.columns;
  const rows = heatmap ? matrix.rows.filter(r => matrix.heatmap_compounds.includes(r.id)) : matrix.rows;
  return <DockingScoreMatrix heatmap={heatmap} columns={targets.map(c=>({id:c.id,label:c.label,grade:c.grade}))}
    rows={rows.map(row=>({id:row.id,label:row.label,labelZh:row.label_zh,labelEn:row.label_en,cells:row.cells.map(cell=>({
      targetId:cell.target_id,score:cell.score,displayScore:cell.display_score,highlight:cell.highlight,
      color:cell.color,textColor:cell.text_color,tooltip:cell.score==null?cell.reason_zh:
        `${cell.score} kcal/mol；${modeLabel[cell.mode]}；${cell.region_id}${cell.partial_regions?'；部分区域失败':''}`,
    }))}))}/>;
}

/** 结构与处理集中在同一窗口，证据默认折叠，不要求用户判断原子参数。 */
export default function DockingTrial({info}: {info: DockingTrialInfo}) {
  const {bumpRefresh} = useApp();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (info.state === 'completed' || info.state === 'interrupted') return;
    const timer = window.setInterval(bumpRefresh, 15000);
    return () => window.clearInterval(timer);
  }, [info.trial_id, info.state, bumpRefresh]);
  /** 按原归档查看来源记录，不再提供采用旧位点的操作。 */
  function evidence(row: TrialReceptor) {
    return <Collapse size="small" items={[{key: 'facts', label: '查看来源、修补和区域证据', children: <>
      <p>{row.processing_zh || row.reason_zh}</p>
      <p>来源：{row.source?.path || '未成功准备'}；原质控：{row.history_quality_zh || '未通过'}
        {row.history_rmsd_A != null && `；原Top-1 RMSD ${row.history_rmsd_A.toFixed(3)} Å`}</p>
      {row.repair && <p>新增侧链原子 {row.repair.added_atoms.length} 个；已解析重原子坐标
        {row.repair.original_coordinates_unchanged ? '保持不变' : '未验证'}；未补建缺失主链。</p>}
      <p>区域集合在计算前固定，同一受体的 15 个成分一致。详细盒参数和失败诊断随导出归档。</p>
      <pre style={{whiteSpace: 'pre-wrap', fontSize: 11}}>{JSON.stringify({spec: row.spec,
        regions: row.regions, environment: row.environment, attempts: row.attempts}, null, 2)}</pre>
    </>}]}/>;
  }
  const columns = [
    {title: '受体', render: (_: unknown, r: TrialReceptor) => <>{r.symbol}<br/><Tag>{r.candidate_grade}</Tag></>},
    {title: '结构', dataIndex: 'structure_id'},
    {title: '评分来源', render: (_: unknown, r: TrialReceptor) => modeLabel[r.mode]},
    {title: '处理与适用范围', render: (_: unknown, r: TrialReceptor) => <>{r.state === 'ready' ?
      <Tag color="blue">扩展试算</Tag> : <Tag>NA</Tag>}{r.reason_zh}{evidence(r)}</>},
  ];
  return <section id="a06-trial" className="card" style={{border: '2px solid #0F5E6E', marginBottom: 16}}>
    <h3>15×15 结合能试算表</h3><p>{info.note_zh}</p>
    {info.stale && <Alert type="warning" message="上游版本已改变，此试算仅供历史核查，不能作为当前结果。"/>}
    {info.state !== 'completed' ? <>
      {info.state === 'interrupted' && <Alert type="warning" message="旧版试算未完整结束，原文件已保留。新对接请先复核结合口袋。"/>}
      <Alert type="info" message={info.progress.step_zh}/>
      <Progress percent={Math.round(info.progress.pairs_done / 225 * 100)}/>
      <p>组合 {info.progress.pairs_done}/225；区域 {info.progress.regions_done}/{info.progress.regions_total || '待准备确定'}。</p>
      <p className="small">可在后台任务中查看原运行日志。</p>
    </> : <>
      <p><Tag color="blue">真实评分 {info.summary?.completed}/225</Tag><Tag>NA {info.summary?.NA}</Tag>
        <Button onClick={() => setOpen(true)}>查看原试算证据</Button></p>
      <h4>重点展示：8×8 热图</h4><Scores info={info} heatmap/>
      <p className="small">红蓝渐变：评分越负红色越深，越不负蓝色越深；NA灰色。完整同批范围：
        {info.matrix?.score_range?.join(' ～ ') || '无有效评分'} kcal/mol。</p>
      <h4>扩展筛查：15×15 表</h4><Scores info={info}/>
      <p className="small">{info.matrix?.annotation_legend}</p>
      <p>{info.downloads.map(file => <Button key={file.url} href={file.url}>{file.name}</Button>)}</p>
      {info.review && <Alert type="success" message={info.review.confirmed ?
        '试算核查已保存；正式科研结果仍独立复核。' : '旧版核查草案已保留。'}/>}
    </>}
    <Modal title="旧版试算核查记录" open={open} onCancel={() => setOpen(false)} width={1150}
      styles={{body: {maxHeight: '70vh', overflowY: 'auto'}}} footer={<Button onClick={() => setOpen(false)}>返回</Button>}>
      <Alert type="info" message="仅显示原结构、位点、用途和 NA 原因。新一轮需重新审核结合口袋。"/>
      <Table rowKey="target_id" pagination={false} size="small" columns={columns} scroll={{x:700}} dataSource={info.receptors}/>
      {info.review && <p>原核验人 {info.review.reviewer} · {info.review.note}</p>}
    </Modal>
  </section>;
}
