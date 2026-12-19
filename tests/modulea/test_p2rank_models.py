"""合成结构与日志验证模型分流，不依赖 Java、网络或研究目录。"""
from copy import deepcopy
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import docking_p2rank as p2
from storage import read_json, verified_file


class P2RankModelTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tool = self.root / "environments/p2rank_2.5"
        self.out = self.root / "p2rank"
        self.pdb = self.root / "input.pdb"
        self.pdb.write_text(
            "ATOM      1  CA  GLY A   1       1.000   2.000   3.000  1.00  5.00           C\n",
            encoding="ascii")
        names = ["prank.bat", "bin/p2rank.jar"]
        for model in ("default", "alphafold"):
            names += [f"config/{model}.groovy", f"models/{model}/model.zst", f"models/{model}/features.txt"]
            names += [f"models/_score_transform/{folder}{model}_{suffix}.json"
                      for folder in ("", "residue/")
                      for suffix in ("ZscoreTpTransformer", "ProbabilityScoreTransformer")]
        for name in names:
            path = self.tool / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="ascii")
        self.commands = []
        self.effective_model = None

    def run_tool(self, command, **kwargs):
        self.commands.append(command)
        model = self.effective_model or ("alphafold" if "-c" in command else "default")
        folder = Path(command[command.index("-o") + 1])
        folder.mkdir()
        features = "chem, volsite, protrusion" + (", bfactor" if model == "default" else "")
        (folder / "params.txt").write_text(
            f"version: 2.5\n  model = {model}\n  features = [{features}]\n"
            "  threads = 1\n  visualizations = false\n"
            f"  probatp_transformer = {{models_dir}}/_score_transform/{model}_ProbabilityScoreTransformer.json\n"
            f"  zscoretp_transformer = {{models_dir}}/_score_transform/{model}_ZscoreTpTransformer.json\n"
            f"  probatp_res_transformer = {{models_dir}}/_score_transform/residue/{model}_ProbabilityScoreTransformer.json\n"
            f"  zscoretp_res_transformer = {{models_dir}}/_score_transform/residue/{model}_ZscoreTpTransformer.json\n",
            encoding="utf-8")
        (folder / "run.log").write_text(
            f"[INFO] Model - Loading model from directory (v3 format): {self.tool}/models/{model}\n"
            f"[INFO] Protein - loading protein [{self.pdb}]\n"
            "[INFO] Console - Finished successfully in 0 hours 0 minutes 4 seconds.\n", encoding="utf-8")
        (folder / "input.pdb_predictions.csv").write_text(
            "rank,score,probability,center_x,center_y,center_z,residue_ids\n"
            "1,3,0.5,1,2,3,A_1\n", encoding="ascii")
        return CompletedProcess(command, 0, "P2Rank 2.5", "")

    def predict(self, method, **options):
        with patch.object(p2.subprocess, "run", side_effect=self.run_tool):
            return p2.run_twice(self.tool, self.pdb, self.out, "SYNTH", self.root,
                                structure_method=method, **options)

    def test_method_is_required_before_execution(self):
        for method in (None, "", "?", ".", "unknown", "NEUTRON DIFFRACTION",
                       "X-RAY DIFFRACTION; SOLUTION NMR", "NOT NMR"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                self.predict(method)
        self.assertFalse(self.commands)
        self.assertFalse(self.out.exists())

    def test_cif_has_to_identify_one_experiment(self):
        class Block:
            def get_mmcif_category(self, key):
                self.key = key
                return {"method": methods}
        block = Block()
        for methods in ([], [None], ["?"], ["AlphaFold"], ["X-RAY DIFFRACTION", "SOLUTION NMR"]):
            with self.subTest(methods=methods), self.assertRaises(ValueError):
                p2.structure_method_from_cif(block)
        methods = ["ELECTRON MICROSCOPY"]
        self.assertEqual(p2.structure_method_from_cif(block), methods[0])
        self.assertEqual(block.key, "_exptl.")

    def test_xray_default_and_archive_verification(self):
        method = "X-RAY DIFFRACTION"
        record = self.predict(method)
        self.assertEqual(record["model"], "default")
        self.assertEqual(len(self.commands), 2)
        self.assertTrue(all("-c" not in cmd for cmd in self.commands))
        self.assertEqual(record, read_json(self.out / "pocket.json"))
        with self.assertRaises(FileExistsError):
            self.predict(method)
        (self.tool / "config/default.groovy").write_bytes(b"changed after archiving")
        p2.verify_model_evidence(self.root, record, method)
        for key in ("model", "structure_method", "p2rank_version", "model_evidence"):
            bad = deepcopy(record)
            bad[key] = "changed"
            with self.subTest(key=key), self.assertRaises(ValueError):
                p2.verify_model_evidence(self.root, bad, method)
        with self.assertRaises(ValueError):
            p2.verify_model_evidence(self.root, record, "SOLUTION NMR")
        (self.out / "repeat_2/params.txt").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            p2.verify_model_evidence(self.root, record, method)

    def test_non_xray_with_selector(self):
        def select(refs):
            self.assertEqual(len(refs), 2)
            self.assertEqual({r["role"] for r in refs}, {"p2rank_prediction"})
            return p2._prediction_rows(verified_file(self.root, refs[0]))[0], {"selected_rank": 1}

        for i, method in enumerate(("AlphaFold", "ELECTRON MICROSCOPY", "CRYO-EM",
                                    "SOLUTION NMR", "SOLID-STATE NMR", "NMR")):
            with self.subTest(method=method):
                self.out = self.root / f"p2rank_{i}"
                value = self.predict(method, selector=select)
                self.assertEqual(value["model"], "alphafold")
                self.assertEqual(value["selection"]["selected_rank"], 1)
                p2.verify_model_evidence(self.root, value, method)
                for cmd in self.commands[-2:]:
                    self.assertEqual(cmd.count("-c"), 1)
                    self.assertEqual(cmd[cmd.index("-c")+1], "alphafold")

    def test_mismatched_model_and_timeout_never_publish(self):
        self.effective_model = "default"
        with self.assertRaises(ValueError):
            self.predict("AlphaFold")
        self.assertFalse((self.out / "pocket.json").exists())
        self.out = self.root / "timeout"
        self.run_tool = TimeoutExpired("prank", 900)
        with self.assertRaises(ValueError):
            self.predict("SOLUTION NMR")
        self.assertEqual(read_json(self.out / "repeat_1_execution.json")["failure_kind"], "timeout")
        self.assertFalse((self.out / "pocket.json").exists())

    def test_native_and_trial_paths_preserve_their_own_layout(self):
        from science_modules.a06.native_tools import NativeTools, NativeIO
        from science_modules.a06.trial_prepare import predict

        tool = NativeTools.__new__(NativeTools)
        tool.p2rank = self.tool
        tool.java = self.root / "bin/java"
        tool.signature_sha256 = "a" * 64
        tool.signature_value = {"execution_environment": {}}
        with patch.object(p2.subprocess, "run", side_effect=self.run_tool):
            native = NativeIO(tool).value(p2.run_twice)
            result = native(None, self.pdb, self.out, "SYNTH", self.root,
                            structure_method="ELECTRON MICROSCOPY",
                            selector=lambda refs: (None, {"selected_rank": None}))
            self.assertIsNone(result["selected_pocket_rank"])
            p2.verify_model_evidence(self.root, result, "ELECTRON MICROSCOPY")
            rows, evidence = predict(self.root, self.pdb, self.root / "trial", self.root, "AlphaFold")
            self.assertEqual(rows[0]["rank"], "1")
            self.assertTrue((self.root / "trial/p2rank_1/input.pdb_predictions.csv").is_file())
            self.assertEqual(evidence["model"], "alphafold")
            with self.assertRaises(ValueError):
                predict(self.root, self.pdb, self.root / "trial", self.root, "AlphaFold")
        self.assertEqual(len(self.commands), 4)
        self.assertTrue(all("-c" in cmd for cmd in self.commands))

    def test_regenerated_log_hash_cannot_mask_a_wrong_command(self):
        from storage import file_record
        import json

        value = self.predict("AlphaFold")
        ref = next(r for r in value["files"] if r["role"] == "p2rank_execution")
        path = verified_file(self.root, ref)
        entry = read_json(path)
        entry["command"].remove("-c")
        path.write_text(json.dumps(entry), encoding="utf-8")
        ref.update(file_record(self.root, path, ref["role"]))
        with self.assertRaises(ValueError):
            p2.verify_model_evidence(self.root, value, "AlphaFold")

    def test_historical_reuse_reads_original_csv_without_assuming_current_model(self):
        from science_modules.a06.trial_prepare import reuse
        from storage import file_record

        refs = []
        for i in (1, 2):
            csv = self.root / f"old_{i}.csv"
            csv.write_text("rank,score,probability,center_x,center_y,center_z,residue_ids\n"
                           "1,3,0.5,1,2,3,A_1\n", encoding="ascii")
            refs.append(file_record(self.root, csv, "p2rank_prediction"))
        old = {"schema_version": "A06.p2rank.pocket.1", "files": refs}
        source = deepcopy(old)
        row = {"selected": {"receptor": file_record(self.root, self.pdb, "receptor"),
                            "box": {}, "spec": {"pocket": "p2rank"}, "predicted_pocket": old},
               "quality_zh": "探索"}
        with patch.object(p2.subprocess, "run") as run:
            result = reuse(self.root, row)
            run.assert_not_called()
        self.assertTrue(result["reused"])
        self.assertEqual(result["mode"], "predicted_sites")
        self.assertEqual(old, source)
        for ref in refs:
            verified_file(self.root, ref)

    def test_trial_distinguishes_no_hits_from_a_missing_header(self):
        from science_modules.a06.trial_prepare import predict

        def empty(command, **kwargs):
            result = self.run_tool(command, **kwargs)
            path = Path(command[-1]) / "input.pdb_predictions.csv"
            header = path.read_text("ascii").splitlines()[0] if keep_header else ""
            path.write_text(header, encoding="ascii")
            return result

        with patch.object(p2.subprocess, "run", side_effect=empty):
            keep_header = False
            with self.assertRaises(ValueError):
                predict(self.root, self.pdb, self.root / "bad", self.root, "AlphaFold")
            keep_header = True
            rows, _ = predict(self.root, self.pdb, self.root / "empty", self.root, "AlphaFold")
            self.assertEqual(rows, [])
