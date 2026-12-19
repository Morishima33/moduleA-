// 文件用途：保留旧版连接明细和已归档评分，不再授权直接对接。
import { Alert, Button, Collapse, Table } from 'antd';
import type { AutomaticDockingInfo } from '../api/types';
import { hrefFor } from '../lib/route';
import AutomaticResults from './AutomaticResults';

/** 连接记录仅说明当时的资料范围，当前策略以结合口袋审核表为准。 */
export default function AutomaticDocking({studyId,info,moduleId,readOnly}: {
  studyId:string;info:AutomaticDockingInfo;moduleId:string;readOnly:boolean;
}) {
  const {connection, latest} = info;
  if (!connection && !latest) return null;
  return <section className="card stack" id="module-automatic-docking">
    <h2>原自动对接记录</h2>
    {moduleId === 'A06_PREP' && connection && <>
      <Alert type="info" showIcon message={`连接完成：成分${connection.summary.connected_compounds}/${info.counts.compounds}，受体${connection.summary.connected_receptors}/${info.counts.receptors}；异常${connection.summary.exceptions}项。`}/>
      <Collapse items={[{key:'objects',label:'连接对象、构型和集中异常',children:<Table rowKey="id" size="small" scroll={{x:650}} dataSource={connection.objects} columns={[
        {title:'对象',dataIndex:'name'},{title:'状态',render:(_,r)=>({connected:'连接完成',failed:'连接失败',unavailable:'资料待核对'}[r.state]||r.state)},
        {title:'来源与构型',render:(_,r)=>r.cid?`PubChem CID ${r.cid}`:r.structures.map(s=>`${s.pdb_id||s.model_id}／链${s.chains.join(',')}／${s.source_type==='alphafold'?'预测模型':s.pocket==='reference'?'共晶位点':'预测口袋探索'}`).join('；')},{title:'异常原因',dataIndex:'reason_zh'}]}/>},{key:'policy',label:'原批次规则与适用范围',children:<ul>{info.policy.details_zh.map(t=><li key={t}>{t}</li>)}</ul>} ]}/>
    </>}
    {latest && (moduleId === 'A06_PREP'
      ? <Button href={hrefFor({page:'study',studyId,moduleId:'A06'})}>查看 A06 原批次结果</Button>
      : <AutomaticResults key={latest.id} studyId={studyId} latest={latest} readOnly={readOnly}/>)}
  </section>;
}
