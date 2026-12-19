# P2Rank预测口袋适配器；旧协议取首位，新协议按证据选择并从相邻残基原子范围建立搜索盒。
import csv  # 读取P2Rank官方预测表。
import hashlib  # 核对重复运行和工具包指纹。
import math  # 检查坐标与尺寸均为有限值。
from pathlib import Path  # 管理固定版本工具和输出目录。
import re  # 解析P2Rank残基身份。
import subprocess  # 以参数列表调用固定P2Rank版本。

from contracts import fingerprint, require  # 复用项目统一阻断规则。
from storage import file_record, now, read_json, verified_file, write_json  # 保存来源、版本和运行记录。


SCHEMA_VERSION = "A06.p2rank.pocket.3"  # 新计算绑定结构方法和模型，旧版按原归档读取。
P2RANK_VERSION = "2.5"  # 使用稳定版，不采用2.6 alpha。
PREDICTION_FIELDS = ("rank", "score", "probability", "center_x", "center_y", "center_z", "residue_ids")


def _sha256(path):  # 计算工具或原始输出指纹。
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _prediction_rows(path):  # 读取官方CSV并按rank稳定排序。
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:  # P2Rank输出为UTF-8 CSV。
        rows = [{str(key).strip(): str(value).strip() for key, value in row.items()} for row in csv.DictReader(stream)]  # 清理字段空白。
    require(rows, "P2Rank没有输出任何预测口袋")  # 空预测不能建立搜索盒。
    require(set(PREDICTION_FIELDS) <= set(rows[0]), "P2Rank预测表缺少必要字段")  # 不猜列名或列位置。
    return sorted(rows, key=lambda row: int(row["rank"]))  # 官方rank决定口袋顺序。


def _pdb_atoms(pdb_text):  # 读取PDB中可用于口袋包络的蛋白重原子。
    atoms = []  # 保存链、残基、原子名及三维坐标。
    for line in pdb_text.splitlines():  # PDB固定列便于与P2Rank残基标识对应。
        if not line.startswith("ATOM  "):  # 只使用蛋白原子，不让配体或水扩大搜索盒。
            continue  # 跳过非蛋白记录。
        element = line[76:78].strip().upper() if len(line) >= 78 else ""  # 读取元素字段。
        if element == "H":  # 氢不决定口袋几何包络。
            continue  # 跳过氢原子。
        chain = line[21:22].strip()  # 使用作者链标识。
        residue = line[22:27].strip()  # 保留插入码以避免错位。
        xyz = [float(line[30:38]), float(line[38:46]), float(line[46:54])]  # 读取三维坐标。
        require(all(math.isfinite(value) for value in xyz), "PDB含无效原子坐标")  # 坏结构立即停止。
        atoms.append({"chain": chain, "residue": residue, "atom": line[12:16].strip(), "xyz": xyz})  # 保存可追溯身份。
    require(atoms, "PDB没有可用蛋白重原子")  # 空蛋白不能预测口袋。
    return atoms  # 返回全部重原子。


def _residue_keys(value):  # 将P2Rank残基列表转换为链与残基编号集合。
    keys = set()  # 使用集合避免重复残基扩大统计。
    for token in re.split(r"[\s,;]+", str(value).strip()):  # 兼容空格、逗号和分号分隔。
        if not token:  # 跳过空片段。
            continue  # 继续解析。
        match = re.match(r"^([^_:\s]+)[_:](-?\d+[A-Za-z]?)$", token)  # 接受A_45或A:45等官方常见形式。
        if match:  # 只接收身份明确的条目。
            keys.add((match.group(1), match.group(2)))  # 保存作者链与残基号。
    require(keys, "P2Rank首位口袋残基标识无法解析")  # 不用中心加固定尺寸代替真实包络。
    return keys  # 返回唯一残基集合。


def box_from_prediction(pdb_text, prediction_row, padding=5.0):  # 从首位口袋相邻残基重原子建立外包络搜索盒。
    require(isinstance(padding, (int, float)) and math.isfinite(padding) and padding > 0, "口袋外扩值必须是正数")  # 不使用隐式默认值。
    keys = _residue_keys(prediction_row["residue_ids"])  # 解析官方预测残基。
    atoms = [row for row in _pdb_atoms(pdb_text) if (row["chain"], row["residue"]) in keys]  # 只取首位口袋相邻残基。
    require(atoms, "P2Rank首位口袋残基在输入PDB中没有匹配原子")  # 身份不一致时停止。
    lower = [min(row["xyz"][axis] for row in atoms) for axis in range(3)]  # 计算每个方向下界。
    upper = [max(row["xyz"][axis] for row in atoms) for axis in range(3)]  # 计算每个方向上界。
    center = [round((low + high) / 2, 3) for low, high in zip(lower, upper)]  # 中心来自真实原子范围。
    size = [round(high - low + 2 * padding, 3) for low, high in zip(lower, upper)]  # 每侧外扩5 Å。
    require(all(value > 0 for value in size), "预测口袋搜索盒尺寸无效")  # 非正盒子不能运行Vina。
    reported_center = [float(prediction_row[key]) for key in ("center_x", "center_y", "center_z")]  # 保存P2Rank直接报告的中心供复核。
    require(all(math.isfinite(value) for value in reported_center), "P2Rank报告的口袋中心无效")  # 防止坏CSV进入记录。
    return {"center": center, "size": size, "padding_angstrom": float(padding), "envelope_atom_count": len(atoms), "adjacent_residue_count": len(keys), "adjacent_residues": [f"{chain}:{residue}" for chain, residue in sorted(keys)], "p2rank_reported_center": reported_center, "box_rule": "adjacent_residue_heavy_atom_envelope_plus_5A_each_side"}  # 返回完整计算依据。


def model_for_method(structure_method):
    """按 P2Rank 预测配置分流，未识别和混合方法都不能推断为 X 射线。"""
    require(isinstance(structure_method, str), "P2Rank 缺少结构来源方法")
    method = " ".join(structure_method.upper().split())
    if method in ("X-RAY DIFFRACTION", "X-RAY"):
        return "default"
    if method in ("ALPHAFOLD", "ELECTRON MICROSCOPY", "CRYO-EM", "CRYOEM",
                  "CRYO-ELECTRON MICROSCOPY", "NMR", "SOLUTION NMR", "SOLID-STATE NMR"):
        return "alphafold"
    raise ValueError("P2Rank 未识别结构来源方法，不能选择模型：" + (method or "未提供"))


def structure_method_from_cif(block, source_type="experimental"):
    """从原始 mmCIF 读取实验方法。已核验的 AlphaFold 预测来源使用独立标识。"""
    if source_type == "alphafold":
        return "AlphaFold"
    require(source_type == "experimental", "P2Rank 结构来源类型不明")
    methods = block.get_mmcif_category("_exptl.").get("method", [])
    require(len(methods) == 1, "P2Rank 需要唯一的 _exptl.method，缺失或混合方法须核查")
    method = methods[0]
    model_for_method(method)
    require(method.strip().upper() != "ALPHAFOLD", "实验结构不能标为预测模型")
    return method.strip()


def model_arguments(structure_method):
    """2.5 默认配置包含 B 因子，非晶体模型显式加载不含此特征的配置。"""
    return [] if model_for_method(structure_method) == "default" else ["-c", "alphafold"]


def _model_files(model):
    """2.5 先加载默认配置，再按需覆盖模型、特征和口袋、残基的分值转换。"""
    names = ["bin/p2rank.jar", "config/default.groovy", f"models/{model}/model.zst",
             f"models/{model}/features.txt"]
    if model == "alphafold":
        names.append("config/alphafold.groovy")
    return names + [f"models/_score_transform/{folder}{model}_{suffix}.json"
                    for folder in ("", "residue/")
                    for suffix in ("ZscoreTpTransformer", "ProbabilityScoreTransformer")]


def _model_evidence(tool, method):
    """保留运行时实际读取的配置、权重及校准文件指纹，重放不依赖当前安装。"""
    model = model_for_method(method)
    if model == "alphafold":
        require(not any((tool / name).exists() for name in
                        ("alphafold", "alphafold.groovy", "config/alphafold")),
                "P2Rank 存在同名配置，不能确认实际加载的 alphafold.groovy")
    files = {}
    for name in _model_files(model):
        path = tool / name
        require(path.is_file() and path.stat().st_size, "P2Rank 配置或模型文件缺失：" + name)
        files[name] = _sha256(path)
    return {"structure_method": method, "model": model, "p2rank_version": P2RANK_VERSION,
            "model_evidence": {"files_sha256": files, "config_sha256": fingerprint(files),
                               "arguments": model_arguments(method)}}


def _verify_output(directory, model, pdb):
    """用工具实际输出核对版本、模型、B 因子特征和单线程参数，不能只信命令行。"""
    params = (directory / "params.txt").read_text(encoding="utf-8").splitlines()
    features = "[chem, volsite, protrusion" + (", bfactor]" if model == "default" else "]")
    expected = {"version:": P2RANK_VERSION, "model =": model, "threads =": "1",
                "visualizations =": "false", "features =": features}
    for suffix, folder in (("", ""), ("_res", "residue/")):
        for key, filename in (("probatp", "ProbabilityScoreTransformer"), ("zscoretp", "ZscoreTpTransformer")):
            expected[f"{key}{suffix}_transformer ="] = (
                f"{{models_dir}}/_score_transform/{folder}{model}_{filename}.json")
    for key, value in expected.items():
        rows = [line.strip() for line in params if line.strip().startswith(key)]
        require(rows == [f"{key} {value}"], "P2Rank 实际运行参数与所选模型不符：" + key)
    log = (directory / "run.log").read_text(encoding="utf-8").replace("\\", "/")
    input_path = str(pdb).replace("\\", "/")
    loaded = [line.strip() for line in log.splitlines() if "Model - Loading model from directory" in line]
    require(len(loaded) == 1 and loaded[0].endswith("/models/" + model)
            and f"Protein - loading protein [{input_path}]" in log
            and "Console - Finished successfully" in log, "P2Rank 加载模型或运行完成记录不符")


def _arguments(method, pdb_path, folder):
    return ["predict", *model_arguments(method), "-f", str(pdb_path), "-threads", "1",
            "-visualizations", "0", "-o", str(folder)]


def _execute(tool, command, log, context, repeat):
    """每次启动独立存证，超时或进程失败不允许转为无口袋。"""
    entry = dict(context, command=command, returncode=None)
    try:
        done = subprocess.run(command, cwd=tool, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900)
    except (subprocess.TimeoutExpired, OSError) as error:
        kind = "timeout" if isinstance(error, subprocess.TimeoutExpired) else "launch"
        write_json(log, dict(entry, failure_kind=kind, reason_zh=str(error), finished_at=now()))
        raise ValueError(f"P2Rank第{repeat}次运行失败") from error
    write_json(log, dict(entry, returncode=done.returncode, stdout=done.stdout,
                         stderr=done.stderr, finished_at=now()))
    require(done.returncode == 0, f"P2Rank第{repeat}次运行失败")


def _layout(repeat, regions):
    if regions:
        return f"p2rank_{repeat}", f"prediction_execution_{repeat}.json"
    return f"repeat_{repeat}", f"repeat_{repeat}_execution.json"


def predict_files(tool_dir, pdb_path, output_dir, root, structure_method, *, regions=False, native=None):
    """三个执行入口共用模型检查，保留原平台启动方式、输出布局及全表试算逻辑。"""
    tool, pdb, output = (Path(path).resolve() for path in (tool_dir, pdb_path, output_dir))
    context = _model_evidence(tool, structure_method)
    require(pdb.is_file(), "P2Rank输入PDB不存在")
    context["input_pdb"] = file_record(root, pdb, "p2rank_input_pdb")
    if native:
        context["tools_sha256"] = native.signature_sha256
        schema = "A06.platform_p2rank.2"
    else:
        require((tool / "prank.bat").is_file(), "未找到固定P2Rank prank.bat")
        context["tool_sha256"] = _sha256(tool / "prank.bat")
        schema = "A06.p2rank.regions.1" if regions else SCHEMA_VERSION
    output.mkdir(parents=True, exist_ok=regions)
    predictions, logs = [], []
    for repeat in (1, 2):
        name, execution = _layout(repeat, regions)
        folder = output / name
        require(not folder.exists() and not (output / execution).exists(), "禁止覆盖历史 P2Rank 输出")
        args = _arguments(structure_method, pdb, folder)
        if native:
            native.run_prediction(args, output, execution, context)
        else:
            _execute(tool, [str(tool / "prank.bat"), *args], output / execution, context, repeat)
        paths = list(folder.rglob("*_predictions.csv"))
        require(paths == [folder / (pdb.name + "_predictions.csv")], f"P2Rank第{repeat}次预测表缺失或不唯一")
        with paths[0].open(encoding="utf-8-sig", newline="") as stream:
            header = [key.strip() for key in next(csv.reader(stream), [])]
        require(all(header.count(key) == 1 for key in PREDICTION_FIELDS),
                "P2Rank 预测表缺失字段或列名重复，不能按无口袋处理")
        _verify_output(folder, context["model"], pdb)
        verified_file(root, context["input_pdb"])
        require(_model_evidence(tool, structure_method)["model_evidence"] == context["model_evidence"]
                and (native or _sha256(tool / "prank.bat") == context["tool_sha256"]),
                "P2Rank 运行期间配置或模型发生变化")
        predictions.append(file_record(root, paths[0], "p2rank_prediction"))
        logs.extend([file_record(root, output / execution, "p2rank_execution"),
                     file_record(root, folder / "params.txt", "p2rank_parameters"),
                     file_record(root, folder / "run.log", "p2rank_log")])
    result = dict(context, schema_version=schema, files=predictions + logs)
    verify_model_evidence(root, result, structure_method)
    return result


def verify_model_evidence(root, predicted, structure_method):
    """从同批归档重核来源与两次执行，允许归档迁移，禁止继承另一轮的预测或命令。"""
    model = model_for_method(structure_method)
    proof = predicted.get("model_evidence")
    require(predicted.get("structure_method") == structure_method and predicted.get("model") == model
            and predicted.get("p2rank_version") == P2RANK_VERSION and isinstance(proof, dict),
            "P2Rank 结构来源、版本或模型证据不符")
    hashes = proof.get("files_sha256")
    require(isinstance(hashes, dict) and set(hashes) == set(_model_files(model))
            and all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in hashes.values())
            and fingerprint(hashes) == proof.get("config_sha256")
            and proof.get("arguments") == model_arguments(structure_method), "P2Rank 配置指纹或参数不符")
    pdb = verified_file(root, predicted["input_pdb"])
    files = predicted["files"]
    schema = predicted.get("schema_version")
    require(schema in (SCHEMA_VERSION, "A06.platform_p2rank.2", "A06.p2rank.regions.1"),
            "P2Rank 模型验证需要新版本证据")
    native = schema == "A06.platform_p2rank.2"
    paths = {}
    for role in ("p2rank_prediction", "p2rank_execution", "p2rank_parameters", "p2rank_log"):
        paths[role] = [verified_file(root, ref) for ref in files if ref["role"] == role]
        require(len(set(paths[role])) == len(paths[role]) == 2, "P2Rank 缺少两份独立证据：" + role)
    parent = paths["p2rank_execution"][0].parent
    roots = set()
    for i in (0, 1):
        name, filename = _layout(i + 1, schema == "A06.p2rank.regions.1")
        folder = parent / name
        require(paths["p2rank_prediction"][i] == folder / (pdb.name + "_predictions.csv")
                and paths["p2rank_execution"][i] == parent / filename
                and paths["p2rank_parameters"][i] == folder / "params.txt"
                and paths["p2rank_log"][i] == folder / "run.log", "P2Rank 证据不属于对应重复")
        entry = read_json(parent / filename)
        key = "tools_sha256" if native else "tool_sha256"
        require(entry.get("returncode") == 0 and predicted.get(key) and
                all(entry.get(k) == predicted[k] for k in
                    ("structure_method", "model", "p2rank_version", "model_evidence", "input_pdb", key)),
                "P2Rank 运行记录与模型证据不符")
        command = entry.get("arguments" if native else "command", [])
        prefix = 5 if native else 1
        args = command[prefix:]
        expected = _arguments(structure_method, pdb, folder)
        require(len(args) == len(expected) and
                (command[4] == "cz.siret.prank.program.Main" if native
                 else command[0].replace("\\", "/").endswith("/prank.bat")),
                "P2Rank 启动命令不符")
        for index, path in ((expected.index("-f") + 1, pdb), (-1, folder)):
            relative = "/" + path.relative_to(Path(root).resolve()).as_posix()
            absolute = args[index].replace("\\", "/")
            require(absolute.endswith(relative), "P2Rank 命令与归档路径不符")
            roots.add(absolute[:-len(relative)])
            expected[index] = args[index]
        require(len(roots) == 1 and args == expected, "P2Rank 执行参数与来源不符")
        _verify_output(folder, model, args[args.index("-f") + 1])


def _pocket(root, output_dir, target, result, selector):
    """仅将双次 CSV 交给选择器，未提供选择器时沿用首位一致规则。"""
    refs = [r for r in result["files"] if r["role"] == "p2rank_prediction"]
    if selector is not None:
        selected, audit = selector(refs)
        result.update(selection=audit, selected_pocket_rank=audit["selected_rank"])
    else:
        selected, other = [_prediction_rows(verified_file(root, ref))[0] for ref in refs]
        require(int(selected["rank"]) == 1 and all(selected[k] == other[k] for k in PREDICTION_FIELDS),
                "P2Rank两次运行首位口袋不一致")
        result["selected_pocket_rank"] = 1
    result.update(target=target, repeat_consistent=bool(selected),
                  redocking_status="not_applicable_no_reference_ligand", created_at=now())
    if selected:
        pdb = verified_file(root, result["input_pdb"])
        result.update(score=float(selected["score"]), probability=float(selected["probability"]),
                      box=box_from_prediction(pdb.read_text("ascii"), selected, 5.0))
    write_json(Path(output_dir) / "pocket.json", result)
    return result


def run_twice(tool_dir, pdb_path, output_dir, target, root, *, selector=None, structure_method=None):
    """Windows 双次预测。结构方法由原件明确提供，不能从受体名或坐标猜测。"""
    result = predict_files(tool_dir, pdb_path, output_dir, root, structure_method)
    return _pocket(root, output_dir, target, result, selector)
