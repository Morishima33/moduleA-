---
name: module-a
description: 在同一台电脑上调用 Module A 的本机工作台。用户说“调用 Module A”、查询研究、运行方剂网络药理学、分子对接、补交 GeneCards 或 OMIM、获取 A06 结果或下载 A07 报告时使用。只做分析与查询，不用于改代码、改权限或发布 GitHub。
---

# 使用 Module A

在本机用 Python 3.10+ 运行本技能目录下的 scripts/module_a.py。Windows PowerShell 示例

```powershell
$client = Join-Path $HOME '.codex/skills/module-a/scripts/module_a.py'
$python = Join-Path $HOME 'scoop/apps/python/current/python.exe'
& $python -I -B -X utf8 $client list
```

如没有该解释器，改用本机已核对的 Python 3.10 或更新版本。下列命令均接在 `$client` 后。使用真实返回的 ID，勿改写 CODEX_THREAD_ID。服务固定为 http://127.0.0.1:8780/ 。连接失败先检查工作台是否已开，若未开请用户启动本机 Module A。若沙箱限制本机连接，按当前环境正常申请执行该客户端的许可。不能联网时不得假装完成。无需用户发送密钥或密码。

## 从用户的研究开始

- `list` 快速列登记。核对方剂、药味、疾病、项目编号，重名不猜测。`status SID` 读取正式自动流程、耗时阶段和报告列表。`status SID --stage A03` 可预览 A03/A04/A05/A06。`card SID` 完整校验该项的状态和待办，按需调用。
- 对话只可写本对话通过此客户端创建的独立研究。其他研究可查看和下载。收到只读提示不能代签、复制后强行续算或直接改研究包。用户要继续原研究时引导其回到创建对话或工作台。
- 用户要求计算时复用工作台原流程，不自行拼接外部算法或改科学规则。只查询时不创建、不重跑。禁止用网页管理令牌、改源码、跨对话换绑、提交 Git 或上传研究资料到 GitHub。

## 新建与计算

1. 按研究者资料准备 UTF-8 JSON，`preflight PLAN.json` 只做预检。以下为格式示例，不能照抄占位值。疾病的 MeSH 英文名和编号需对应，研究用途只用用户确定的 formal_research 或 workflow_test。个性化要求使用工作台支持的 specification，不能悄悄退回标准方案。
```json
{"intake":{"formula":"方剂名称","herbs":"药味一、药味二","disease":"疾病中文名","mesh_term":"英文主题词","mesh_id":"D123456","operator":"登记人","analysis_purpose":"workflow_test"},"specification":{"mode":"standard"}}
```
2. 在用户已授权建档的范围内，用返回的预检编号和原始指纹执行 `create PREFLIGHT_ID INPUT_HASH --confirmed`。保存返回的 study_id。超时先查 list，重复同一预检可找回原研究，不重复生成。
3. `sources SID` 查缺项。只上传用户指定的原件。命令为 `source SID META.json FILE`。元信息 JSON 必须包含 author、note、database、format、query、retrieved_at、version、encoding、query_quoted、export_completeness。按实际来源填写，缺项不得编造。常用组合为 GeneCards 与 genecards_csv、OMIM 与 omim_xlsx_v2。编码 utf-8-sig 或 gbk，引号 yes/no/unknown，完整性 complete/partial/unknown。等待上一份入库后再传下一份。发现同库已有原件时停下核对。
4. `status SID` 显示 can_start 为 true，且用户要求执行时，用该次 expected_input_hash 运行 `start SID EXPECTED_INPUT_HASH`。后台按已登记规则接续。若 false，查看 message_zh、blockers、任务或待办，不盲目重试。
5. `wait SID TASK_ID --seconds 90` 查看任务，等待结束后再查 status。等待超时不取消任务，运行中勿重复启动。后台可脱离对话运行，记录研究和任务编号。失败时报告实际阶段与原因，不把任务入队当成计算完成。

## 口袋和报告

- 需要位点策略时先 `pockets SID`。严格筛选、标准探索、扩展探索分别为 strict、standard、extended。仅按用户选择执行 `prepare SID CONTEXT_HASH --mode MODE --strategy experimental priority standard`，删去未选的策略。三个名称依次为实验、优先预测、常规预测。补算可用 `--previous JOB`，沿用已冻结选择。
- 等任务完成后再查 pockets，核对 counts、rows、required_choices、can_freeze。存在多位点选择要由研究者决定。获得对应授权后执行 `freeze SID CONTEXT_HASH REVIEW_HASH --confirmed`，需要时用 `--choices FILE.json` 传入研究者确认的选择映射。未冻结禁止评分。不得从分数反选口袋。
- A07 的批次从 status 的 downloads 中读取，沿用下载地址里的 autorun 编号。分层报告从 pockets 的 reports 选择 job。执行 `report SID main OUTPUT.docx --run AUTORUN_ID` 或 `report SID brief OUTPUT.docx --job JOB`。main 为主报告，brief 为简略版。Windows 选择 E 盘对应项目 outputs 下新的绝对路径。结果附下载位置、批次和缺项，区分已完成、部分完成、待核，NA 不能算零。
