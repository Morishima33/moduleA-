// 文件用途：独立上传或粘贴基因，查看后台计算和下载本次 GO/KEGG 报告。
import { Alert, Button, Collapse, Input, InputNumber, Segmented, Select, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { api, errorText } from '../api/client';
import type { Task } from '../api/types';
import { useApp } from '../lib/appContext';

export interface IndependentA05Info {
  enabled: boolean;
  blockers: string[];
  tasks: Task[];
}

export interface IndependentA05Preview {
  upload_id: string;
  filename: string;
  sheets: string[];
}

export type IndependentA05Request = {
  mode: 'excel';
  upload_id: string;
  sheet: string;
  gene_column: string;
  id_column: string;
  header_row: number;
} | {
  mode: 'supplement';
  revision_id: string;
} | {
  mode: 'paste';
  text: string;
};

interface GroupSummary {
  group: string;
  background_count: number;
  effective_count: number;
  missing_count: number;
  tested_count: number;
  significant_count: number;
}

export interface IndependentA05Result {
  task_id: string;
  input: {revision_id?: string; filename?: string; sheet?: string; input_count: number; mapped_count: number; duplicate_count: number; issue_count: number};
  groups: GroupSummary[];
  kegg: {original: number; retained: number; excluded: number; unresolved: number; unresolved_ids?: string[]};
  pending_translations: string[];
  pending_translation_terms?: {id: string; english: string; group: string}[];
  kegg_full_report?: boolean;
  files: {key: string; name: string; bytes: number; download_url: string}[];
}

const fileLabels: Record<string, string> = {
  report: '富集报告（Excel）',
  pdf_zh: '中文富集图（PDF）',
  pdf_en: '英文富集图（PDF）',
  statistics: '完整原统计与校正核验（JSON）',
};

const columns = [
  {title: '分类', dataIndex: 'group'},
  {title: '背景基因', dataIndex: 'background_count'},
  {title: '有效输入', dataIndex: 'effective_count'},
  {title: '检验条目', dataIndex: 'tested_count'},
  {title: '原显著条目', dataIndex: 'significant_count'},
];

/** 摘要保留原显著数量，KEGG 报告范围使用服务端记录。 */
export function Results({value}: {value: IndependentA05Result}) {
  const unresolved = value.kegg.unresolved_ids ?? [];
  const missing = value.pending_translation_terms;
  return <div className="stack">
    <p>
      {value.input.filename ? `${value.input.filename} · ${value.input.sheet}` : '粘贴的基因列表'}，
      输入 {value.input.input_count} 项，映射到 Entrez 的不同基因 {value.input.mapped_count} 个，
      重复 {value.input.duplicate_count} 项，身份未纳入 {value.input.issue_count} 项。
    </p>
    <Table size="small" rowKey="group" dataSource={value.groups} columns={columns} pagination={false} scroll={{x:435}} />
    <p>KEGG 原显著 {value.kegg.original} 条。报告保留 {value.kegg.retained} 条，
      排除人类疾病分类 {value.kegg.excluded} 条，分类待核 {value.kegg.unresolved} 条。
      {value.kegg_full_report && ' 工作簿的「KEGG 显著性全表」列有原 P 值、BH 校正 P 值及报告范围判定。'}
    </p>
    {unresolved.length > 0 && <details>
      <summary>查看 KEGG 分类待核编号（{unresolved.length}）</summary>
      <ul>{unresolved.map(id => <li key={id}>{id}</li>)}</ul>
    </details>}
    {value.pending_translations.length > 0 && <details>
      <summary>查看中文图待核译条目（{value.pending_translations.length}）</summary>
      <ul>{missing?.length
        ? missing.map(term => <li key={`${term.group}-${term.id}`}>{term.id} · {term.english}</li>)
        : value.pending_translations.map(id => <li key={id}>{id}</li>)}</ul>
    </details>}
    <Space wrap>{value.files.map(file => <Button key={file.key} href={file.download_url}>{fileLabels[file.key] || file.name}</Button>)}</Space>
  </div>;
}

/** 由用户选择工作表与基因列后才提交实际计算。 */
export default function IndependentA05({studyId, importRequest}: {studyId: string; importRequest?: number}) {
  const app = useApp();
  const [opened, setOpened] = useState(false);
  useEffect(() => { if (importRequest) setOpened(true); }, [importRequest]);
  const [info, setInfo] = useState<IndependentA05Info | null>(null);
  const [mode, setMode] = useState<'excel' | 'paste'>('excel');
  const [upload, setUpload] = useState<IndependentA05Preview | null>(null);
  const [sheet, setSheet] = useState<string>();
  const [geneColumn, setGeneColumn] = useState('A');
  const [idColumn, setIdColumn] = useState('');
  const [header, setHeader] = useState(1);
  const [paste, setPaste] = useState('');
  const [selectedTask, setSelectedTask] = useState<string>();
  const [result, setResult] = useState<IndependentA05Result | null>(null);
  const [error, setError] = useState('');
  const [resultError, setResultError] = useState('');
  const [notice, setNotice] = useState('');
  const [working, setWorking] = useState(false);

  useEffect(() => {
    if (!opened) return;
    let current = true;
    api.independentA05(studyId).then(value => {
      if (current) setInfo(value);
    }).catch(reason => { if (current) setError(errorText(reason)); });
    return () => { current = false; };
  }, [opened, studyId, app.refreshTick]);

  const recent = info?.tasks ?? [];
  const chosen = recent.find(task => task.task_id === selectedTask) ?? recent[0];
  const currentId = chosen?.task_id;
  const currentState = chosen?.state;
  useEffect(() => {
    setResult(null);
    setResultError('');
    if (!opened || !currentId || currentState !== 'succeeded') return;
    let current = true;
    api.independentA05Result(studyId, currentId).then(value => {
      if (current) setResult(value);
    }).catch(reason => { if (current) setResultError(errorText(reason)); });
    return () => { current = false; };
  }, [opened, studyId, currentId, currentState]);

  /** 预上传仅返回文件的工作表。 */
  async function preview(file: File) {
    setWorking(true);
    setError('');
    setNotice('');
    setUpload(null);
    setSheet(undefined);
    const form = new FormData();
    form.append('upload', file);
    try {
      setUpload(await api.previewIndependentA05(studyId, form));
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setWorking(false);
    }
  }

  /** 独立结果和进度沿用全局任务抽屉。 */
  async function submit() {
    let request: IndependentA05Request;
    if (mode === 'excel') {
      if (!sheet || !upload) return;
      request = {mode, upload_id: upload.upload_id, sheet, gene_column: geneColumn.trim(),
        id_column: idColumn.trim(), header_row: header};
    } else {
      request = {mode, text: paste};
    }
    setError('');
    setWorking(true);
    try {
      const value = await api.runIndependentA05(studyId, request);
      setSelectedTask(value.task.task_id);
      setNotice(value.message_zh);
      setInfo(previous => previous && ({...previous, enabled:false,
        tasks:[value.task, ...previous.tasks.filter(task => task.task_id !== value.task.task_id)]}));
      app.trackTasks([value.task]);
      app.bumpRefresh();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setWorking(false);
    }
  }

  const missingInput = mode === 'excel' ? !upload || !sheet || !geneColumn.trim() : !paste.trim();
  return <Collapse activeKey={opened ? ['independent'] : []} onChange={keys => setOpened(keys.includes('independent'))} items={[{
    key:'independent', label:'上传基因运行传统 GO/KEGG 富集', children:<div className="stack">
      <p>可上传 Excel 或粘贴人类基因符号、HGNC 编号。KEGG 报告按官方分类去除人类疾病条目，完整原统计和 BH 校正值随结果保存。</p>
      <Segmented<'excel' | 'paste'> value={mode} onChange={setMode} options={[
        {label:'上传 Excel', value:'excel'}, {label:'粘贴基因列表', value:'paste'},
      ]} />
      {mode === 'excel' ? <>
        <label className="stack">选择 .xlsx 文件（不超过 16 MiB）
          <input type="file" accept=".xlsx" disabled={working} onChange={event => {
            const file = event.currentTarget.files?.[0];
            if (file) void preview(file);
            event.currentTarget.value = '';
          }} />
        </label>
        {upload && <>
          <span className="small">{upload.filename}</span>
          <label className="stack">工作表
            <Select aria-label="工作表" value={sheet} placeholder="请选择本次基因所在工作表"
              onChange={setSheet} options={upload.sheets.map(value => ({value, label:value}))} />
          </label>
          <Space wrap>
            <label className="stack">基因列
              <Input aria-label="基因列" value={geneColumn} onChange={event => setGeneColumn(event.target.value)} maxLength={3} />
            </label>
            <label className="stack">HGNC 核对列（可空）
              <Input aria-label="HGNC 核对列" value={idColumn} onChange={event => setIdColumn(event.target.value)} maxLength={3} />
            </label>
            <label className="stack">表头行（无表头填 0）
              <InputNumber aria-label="表头行" value={header} onChange={value => setHeader(value ?? 0)} min={0} max={99999} precision={0} />
            </label>
          </Space>
          <span className="small">基因列使用 Excel 列字母，例如 A。选择基因符号列时，可另选一列 HGNC 编号交叉核对。</span>
        </>}
      </> : <label className="stack">基因符号或 HGNC 编号
        <Input.TextArea aria-label="粘贴基因列表" rows={5} maxLength={200000} value={paste} onChange={event => setPaste(event.target.value)}
          placeholder={'AKT1\nHGNC:11998'} />
        <span className="small">支持换行、空格、逗号或分号分隔。</span>
      </label>}
      {!!info?.blockers.length && <Alert type="info" showIcon message={info.blockers.join(' ')} />}
      {error && <Alert type="error" showIcon message={error} />}
      {notice && <Alert type="info" showIcon message={notice} />}
      <Button type="primary" loading={working} disabled={!info?.enabled || missingInput} onClick={() => void submit()}>
        开始独立富集
      </Button>
      {!!recent.length && <label className="stack">独立富集任务
        <Select aria-label="独立富集任务" value={chosen?.task_id} onChange={setSelectedTask}
          options={recent.map(task => ({value:task.task_id, label:`${task.created_at} · ${task.state_zh}`}))} />
      </label>}
      {chosen && chosen.state !== 'succeeded' && <Space wrap>
        <span>{chosen.error_zh || chosen.progress?.step_zh || chosen.state_zh}</span>
        <Button onClick={() => app.openTasks(chosen.task_id)}>查看后台任务</Button>
      </Space>}
      {resultError && <Alert type="error" showIcon message={resultError} />}
      {result && result.task_id === chosen?.task_id && <Results value={result} />}
    </div>,
  }]} />;
}
