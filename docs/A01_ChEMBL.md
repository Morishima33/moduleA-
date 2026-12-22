# A01 入血成分补充查询

在 A01 上传入血成分时，默认勾选自动补查。已有入血清单可在「入血成分靶点」中启动一次。关闭页面不影响后台任务。刷新和打开历史研究不启动查询。STP 手动导入独立保留。

## 安装和运行

使用工作台 science_python 对应的 Python 环境。除原有 RDKit 和 NumPy，还需安装 CPU 版 ONNX Runtime。本次验证使用 Python 3.13 和 onnxruntime 1.32.0。可在该环境执行 `python -m pip install onnxruntime==1.32.0` 或用 `--target` 安装在工作台 runtime_dir 下的 `chembl/deps` 目录。模型在首次需要时从 [ChEMBL 官方仓库](https://github.com/chembl/chembl_multitask_model/tree/872a38a6457364dd2478168a991fb1a7be0c811f/trained_models/chembl_36_model) 下载，核对固定 SHA-256。离线准备时将原版 chembl_36_multitask.onnx 和 targets_36_all.json 放入 runtime_dir 下的 chembl 目录。数据库查询仍需联网。模型和研究资料均不随代码提交。

## 证据口径

- 仅核对明确结构、缺少人类靶点且尚未导入 STP 的入血条目。按完整 InChIKey 查询，保留结构未决原因。
- [ChEMBL 数据服务](https://chembl.gitbook.io/chembl-interface-documentation/web-services/chembl-data-web-services)按完整结构键检索分子，再核对人源结合实验。仅统计可唯一映射当前 HGNC 的直接人类单蛋白测量，要求 B 型实验、D 型关系、置信度 9、标准等值 nM 和有效 pChEMBL。排除变体、潜在重复及异常记录。记录测量强度，未设临床有效性阈值。
- 无合格测量的成分才运行官方 36 版模型。用 RDKit 生成半径 2 的 1024 位 Morgan 指纹。逐个核实全部输出标签，沿用[官方二分类评估](https://github.com/chembl/chembl_multitask_model/blob/872a38a6457364dd2478168a991fb1a7be0c811f/train_chembl_multitask.py)分数大于 0.5 的规则，仅计唯一人源 HGNC。模型输出属于预测线索，未经本批天然产物适用性验证，可能有假阳性。
- 下载表每行代表一条实验测量或一条预测关系。按 HGNC 去重统计，实验与预测重合时只计一次。三库外新增数按差集计算。该补充层不改变 A01 原结果、A03 输入或审核状态。
- 失败保留同版本成功页，重试时复核指纹。版本变化、分页缺失、模型不符或原件损坏阻断发布。研究目录 decisions/a01_blood_chembl 下保存原始响应、来源、全量模型分数、剔除原因与映射记录。
