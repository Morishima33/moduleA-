// 默认蛋白按行，仍允许手动转置核查。
import ProteinHeatmap from '../ProteinHeatmap';
import { Button, Space, Switch } from 'antd';
import { useMemo, useState } from 'react';
import type { Heatmap as HeatmapData } from '../../api/types';
import { SectionHead } from '../common';

/** 被选中的格子 */
interface Picked { compound: string; receptor: string }

/** A06 热图 */
export default function Heatmap({ data }: { data: HeatmapData }) {
  const [transposed, setTransposed] = useState(true); // 是否转置（行=受体）
  const [picked, setPicked] = useState<Picked | null>(null); // 选中的格子

  // 受体按接口给出的 order 排序
  const receptors = useMemo(() => [...data.receptors].sort((a, b) => a.order - b.order), [data.receptors]);
  // 查表：成分编号 → 受体名 → 数值
  const lookup = useMemo(() => {
    const m = new Map<string, Map<string, number | null>>(); // 二级索引
    for (const r of data.rows) m.set(r.compound_id, new Map(r.cells.map((c) => [c.receptor, c.value])));
    return m;
  }, [data.rows]);
  const compounds = data.rows; // 成分顺序按接口
  const recByName = useMemo(() => new Map(receptors.map((r) => [r.name, r])), [receptors]); // 受体信息索引
  const nameOf = (cid: string) => compounds.find((c) => c.compound_id === cid)?.compound_name || cid; // 成分名
  const receptorName = (key: string) => recByName.get(key)?.display_name || key; // 显示名称不替换稳定查值键

  /** 取某格数值；接口未给出的格子视为 null */
  const valueOf = (cid: string, rec: string): number | null => {
    const v = lookup.get(cid)?.get(rec); // 查表
    return v === undefined ? null : v;
  };

  const proteins=receptors.map(r=>({id:r.name,name:receptorName(r.name),group:r.role_zh}));
  const compoundsAxis=compounds.map(c=>({id:c.compound_id,name:nameOf(c.compound_id)}));

  // 选中格子的详情
  const detail = picked && (() => {
    const v = valueOf(picked.compound, picked.receptor); // 数值
    const r = recByName.get(picked.receptor); // 受体
    const rmsd = r?.rmsd === null || r?.rmsd === undefined ? '无数值（见受体限制表）' : `${r.rmsd.toFixed(3)} Å`; // RMSD 显示
    return (
      <div style={{ padding: '14px 16px', border: '1px solid #A9C8EA', background: '#F3F7FC', borderRadius: 8, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 14 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
          <strong>{nameOf(picked.compound)} × {receptorName(picked.receptor)}</strong>
          <Button size="small" type="text" onClick={() => setPicked(null)}>关闭</Button>
        </div>
        <span>{v === null ? '无有效评分（NA）：按规则不补 0、不改选其他姿势；原因见受体限制表和运行记录。' : `Vina 评分 ${v.toFixed(3)} ${data.unit}`}</span>
        <span style={{ color: '#3A4651' }}>
          受体结构：PDB {r?.pdb || '—'} · 重对接 RMSD {rmsd} · {r?.status_zh || '—'}{r?.role_zh ? ` · ${r.role_zh}受体` : ''}
        </span>
        <span className="small muted">只表示本次统一 Vina 设置下的预测评分，跨受体不直接比较药效。</span>
      </div>
    );
  })();

  return (
    <section className="card">
      <SectionHead title={`结合能矩阵（${data.unit}）`} extra="点击格子查看组合详情" />
      {/* 转置开关 */}
      <Space style={{ marginBottom: 10 }} wrap>
        <Switch checked={transposed} onChange={setTransposed} />
        <span className="small">{transposed ? '行 = 受体，列 = 成分' : '行 = 成分，列 = 受体'}</span>
      </Space>
      <ProteinHeatmap label="结合能热图" range={[data.min,data.max]}
        compounds={transposed?compoundsAxis:proteins} proteins={transposed?proteins:compoundsAxis}
        cell={(x,y)=>{
          const compound=transposed?x:y,receptor=transposed?y:x;
          return {score:valueOf(compound,receptor),pick:()=>setPicked({compound,receptor})};
        }}/>
      {detail}
      {/* 图下说明：未展示的行/列与配色规则 */}
      <div className="small muted" style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 4 }}>
        {data.omitted.length > 0 && (
          <div>
            图中未展示（整行或整列没有有效评分）：
            <ul style={{ margin: '4px 0 0', paddingLeft: 20 }}>
              {data.omitted.map((o) => (
                <li key={o.kind + o.name}>{o.kind === 'receptor' ? '受体' : o.kind === 'compound' ? '成分' : o.kind} {o.name}：{o.reason_zh}</li>
              ))}
            </ul>
          </div>
        )}
        <div>灰色 NA 表示没有可用评分。</div>
      </div>
    </section>
  );
}
