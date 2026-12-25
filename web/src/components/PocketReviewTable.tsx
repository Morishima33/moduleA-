// 结合口袋审核表仅显示后端逐位点记录，人工选择按蛋白分组。
import { Radio, Table } from 'antd';
import type { PocketReviewInfo, PocketRow, PocketStrategy } from '../api/types';

export const strategies: { key: PocketStrategy; name: string; detail: string }[] = [
  {key:'experimental', name:'实验结合位点', detail:'A/B 级实验证据可直接定位，且质控合格'},
  {key:'priority', name:'优先预测位点', detail:'有 A/B 级证据支持，P2Rank 概率 ≥ 50%，且质控合格'},
  {key:'standard', name:'常规预测位点', detail:'有 A/B 级证据支持，30% ≤ P2Rank 概率 < 50%，且质控合格'},
];

const labels: Record<keyof PocketReviewInfo['counts'], string> = {
  total:'候选蛋白总数', a:'A 级证据', b:'B 级证据', insufficient:'证据不足',
  quality:'质控通过', included:'最终可对接', excluded:'排除', pairs:'预计对接组合',
};

/** 缺失值保持空缺，悬停可核对后端原始比例。 */
function percent(value: number | null) {
  if (value == null) return '—';
  return <span title={String(value)}>{value.toLocaleString('zh-CN', {style:'percent', maximumFractionDigits:6})}</span>;
}

/** 仅提供公开网页链接。非网址的来源名称原样显示。 */
function Source({url, label}: {url: string; label?: string}) {
  try {
    const link = new URL(url);
    if (['https:', 'http:'].includes(link.protocol)) {
      return <a href={link.href} target="_blank" rel="noopener noreferrer" title={url}>{label || link.hostname}</a>;
    }
  } catch { /* 非链接来源仅展示原文。 */ }
  return <>{label || url}</>;
}

/** 同一口袋可能有多条参考记录，每条保留原编号。 */
function References({row}: {row:PocketRow}) {
  return <>
    <strong>{row.grade === 'insufficient' ? '证据不足' : row.grade + ' 级'}</strong>
    <div>来源 {row.sources.length ? row.sources.map((url, i) =>
      <span key={i}>{i ? '、' : ''}<Source url={url}/></span>) : '—'}</div>
    <div>PMID {row.pmids.length ? row.pmids.map((id, i) => <span key={i}>
      {i ? '、' : ''}<Source label={id} url={'https://pubmed.ncbi.nlm.nih.gov/' + encodeURIComponent(id) + '/'}/>
    </span>) : '—'}</div>
    <div>DOI {row.dois.length ? row.dois.map((id, i) => <span key={i}>
      {i ? '、' : ''}<Source label={id} url={'https://doi.org/' + id}/>
    </span>) : '—'}</div>
  </>;
}

/** 展示两组残基、交集及两种比例，未报告时不推算。 */
function Residues({row}: {row:PocketRow}) {
  const overlap = row.overlap;
  return <>
    <div>关键功能残基 {row.critical_positions?.join('、') || '未标注'}</div>
    {row.key_residues.length > 0 && <details><summary>实验残基与序列映射</summary>{row.key_residues.join('、')}</details>}
    <div>实验 {overlap.experimental ?? '—'} · 预测 {overlap.predicted ?? '—'}</div>
    {row.rank != null && <div>重叠 {overlap.count ?? overlap.common.length} 个
      {overlap.common.length > 0 && <details><summary>查看重叠残基</summary>{overlap.common.join('、')}</details>}
      {row.spatial != null && <div>空间位置{row.spatial ? '一致' : '待复核'}</div>}</div>}
    <div>占实验位点 {percent(overlap.coverage)} · 占预测口袋 {percent(overlap.ratio)}</div>
    <div>覆盖全部已知关键残基 {overlap.critical == null ? '—' : overlap.critical ? '是' : '否'}</div>
  </>;
}

/** 选择控件与证据在同一行，只有后端指定的蛋白可人工择一。 */
export default function PocketReviewTable({info, choices, onChoose}: {
  info:PocketReviewInfo; choices:Record<string,string>; onChoose?:(target:string, row:string)=>void;
}) {
  return <>
    <h3>结合口袋审核表{info.compound_count!=null && ` · 候选成分 ${info.compound_count} 个`}</h3>
    <dl className="pocket-counts">{(Object.keys(labels) as (keyof typeof labels)[]).map(key =>
      <div key={key}><dt>{labels[key]}</dt><dd>{info.counts[key] ?? '—'}</dd></div>)}</dl>
    <p className="small muted">按蛋白去重，兼有 A、B 证据的计入 A 级。每个蛋白最多选一个位点。<span className="pocket-scroll-hint">横向滚动可查看证据和质控详情。</span></p>
    <Table<PocketRow> rowKey="id" size="small" dataSource={info.rows}
      pagination={{hideOnSinglePage:true, pageSize:10, showSizeChanger:false, simple:true}}
      scroll={{x:1320}} tableLayout="fixed" columns={[
        {title:'蛋白与身份', width:160, render:(_,r)=><>
          <strong>{r.symbol || r.target_id}</strong>
          <div>{r.protein_name || '—'}</div>
          <div>UniProt {r.uniprot || '—'}</div><div>物种 {r.species || '—'}</div>
        </>},
        {title:'策略与判定理由', width:224, render:(_,r)=>{
          const manual = info.required_choices.includes(r.target_id) && r.eligible;
          const selected = choices[r.target_id] === r.id;
          return <>
            <strong>{r.strategy==='predicted'?'独立预测':strategies.find(item=>item.key===r.strategy)?.name || r.strategy || '未匹配策略'}</strong>
            <div>{manual && onChoose && !info.fixed_choices?.[r.target_id]
              ? <Radio name={'site-' + r.target_id} checked={selected}
                  aria-label={r.symbol + ' ' + r.structure_id + ' ' + r.ligand + ' 口袋 ' + (r.rank ?? r.id)}
                  onChange={()=>onChoose(r.target_id,r.id)}>{selected ? '已选此位点' : '选用此位点'}</Radio>
              : r.included || (manual && selected) ? '纳入' : manual && !choices[r.target_id] ? '待选择' : '未纳入'}</div>
            {manual && <div className="small">{r.structure_id} · 链 {r.chains.join('、') || '—'} · {r.ligand || '—'}{r.rank != null && ' · 口袋 ' + r.rank}</div>}
            <div>{r.reason_zh}</div>
          </>;
        }},
        {title:'结构与配体', width:160, render:(_,r)=><>
          {r.structure_grade && <div>{r.structure_grade}</div>}<strong>{r.structure_source || '—'} {r.structure_id}</strong>
          <div>链号 {r.chains.join('、') || '—'}</div><div>配体 {r.ligand || '—'}</div>
        </>},
        {title:'证据等级与出处', width:198, render:(_,r)=><References row={r}/>},
        {title:'预测口袋与质控', width:198, render:(_,r)=><>
          <strong>质控{r.quality_ok ? '通过' : '未通过'}</strong>
          {r.rmsd != null && <div>Top-1 RMSD {r.rmsd.toFixed(3)} Å</div>}
          <div>口袋编号 {r.rank ?? '—'}</div>
          <div>P2Rank 概率 {percent(r.probability)}</div>
          <div>平均 pLDDT {r.mean_plddt ?? '—'}</div>
          <div>最低 pLDDT {r.min_plddt ?? '—'}</div>
          <div>最大 PAE {r.max_pae == null ? '—' : r.max_pae + ' Å'}</div>
        </>},
        {title:'关键残基与重叠', width:280, render:(_,r)=><Residues row={r}/>},
      ]}/>
  </>;
}
