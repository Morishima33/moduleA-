// 文件用途：在分析工作台和 A01 页首使用同一个后台启动入口。
import { Button } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { api, ApiError, errorText } from '../api/client';
import type { AutomaticPipelineInfo } from '../api/types';
import { useApp } from '../lib/appContext';
import { hrefFor } from '../lib/route';

/** 读取服务端的启动资格，并用当前输入指纹提交一次。 */
export function useAutomaticStart(studyId: string) {
  const { refreshTick, bumpRefresh, trackTasks, openTasks } = useApp();
  const [info, setInfo] = useState<AutomaticPipelineInfo | null>(null);
  const [readError, setReadError] = useState('');
  const [startError, setStartError] = useState('');
  const [legacy, setLegacy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [reloadCount, setReloadCount] = useState(0);
  const startLock = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let polling = false;
    let reading = false;

    /** 有后台任务时继续读取，任务结束后刷新启动资格。 */
    async function read() {
      if (document.visibilityState === 'hidden' || reading) return;
      window.clearTimeout(timer);
      reading = true;
      try {
        const value = await api.automaticPipeline(studyId);
        if (!active) return;
        // 工作台从运行转为结束时同步研究页，避免侧栏和当前结果停留在旧任务。
        const finished = polling && value.state !== 'running' && !value.task_id;
        polling = value.state === 'running' || Boolean(value.task_id);
        if (finished) bumpRefresh();
        setLegacy(!value.supported);
        setInfo(value);
        setReadError('');
      } catch (error) {
        if (!active) return;
        if (error instanceof ApiError && error.status === 404) {
          setLegacy(true);
          return;
        }
        setReadError(errorText(error));
      } finally {
        reading = false;
      }
      if (active && polling) timer = window.setTimeout(() => { void read(); }, 4000);
    }

    const refreshOnReturn = () => { void read(); };
    document.addEventListener('visibilitychange', refreshOnReturn);
    void read();
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', refreshOnReturn);
    };
  }, [studyId, refreshTick, reloadCount, bumpRefresh]);

  const activeTask = !info?.can_start && info?.task_id ? info.task_id : undefined;
  const canStart = Boolean(info?.can_start && info.expected_input_hash && !readError && !info.retry_preparation);

  /** 重复点击由本页拦截，服务端再校验任务占用和输入版本。 */
  async function start() {
    const hash = info?.expected_input_hash;
    if (!canStart || !hash || startLock.current) return;
    startLock.current = true;
    setStarting(true);
    setStartError('');
    try {
      const result = await api.startAutomaticPipeline(studyId, hash);
      trackTasks([result.task]);
      if (result.task.state === 'running' || result.task.state === 'queued') {
        setInfo(old => old && ({ ...old, state: 'running', can_start: false,
          task_id: result.task.task_id, message_zh: result.message_zh }));
      } else if (result.task.state === 'failed') {
        setStartError(result.task.error_zh ?? result.message_zh);
      }
    } catch (error) {
      setStartError(errorText(error));
    } finally {
      bumpRefresh();
      startLock.current = false;
      setStarting(false);
    }
  }

  return { studyId, info, readError, startError, legacy, starting, activeTask, canStart, start, openTasks,
    reload: () => setReloadCount(value => value + 1) };
}

/** 有活动任务时将主按钮切换为查看进度。 */
export function AutomaticStartButton({ control }: { control: ReturnType<typeof useAutomaticStart> }) {
  if (control.activeTask) {
    return <Button type="primary" onClick={() => control.openTasks(control.activeTask)}>查看后台任务</Button>;
  }
  if (control.info?.retry_preparation) {
    return <Button type="primary" href={hrefFor({page:'study',studyId:control.studyId,moduleId:'A06',focus:'action'})}>
      补算前核查结合口袋
    </Button>;
  }
  return <Button type="primary" loading={control.starting} disabled={!control.canStart}
    onClick={() => { void control.start(); }}>
    {control.info?.state === 'partial' && control.canStart
      ? '继续分析'
      : '开始分析'}
  </Button>;
}

/** A01 页首提供同一个启动按钮和简短的资料提示。 */
export function FormulaAutomaticStart({ studyId }: { studyId: string }) {
  const control = useAutomaticStart(studyId);
  if (control.legacy) return null;
  return <>
    <AutomaticStartButton control={control} />
    <span className="small muted" role="status">{control.activeTask ? '后台处理中' : 'TCMSP、HERB、BATMAN-TCM 由后台获取'}</span>
    {(control.readError || control.startError || (control.info && !control.canStart && !control.activeTask)) &&
      <span className="small muted" role="status">{control.readError || control.startError || control.info?.message_zh}</span>}
    {control.readError && <Button size="small" onClick={control.reload}>刷新状态</Button>}
  </>;
}
