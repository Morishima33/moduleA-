"""仅用虚构的二残基结构检验 A06 实验证据分级和反例。"""

from copy import deepcopy
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from science_modules.a06 import site_evidence as sites

CIF = """data_0TST
_entry.id 0TST
_exptl.method 'X-RAY DIFFRACTION'
_refine.ls_d_res_high 2.0
_citation.id primary
_citation.pdbx_database_id_PubMed 12345
_entity_src_gen.entity_id 1
_entity_src_gen.pdbx_gene_src_ncbi_taxonomy_id 9606
_struct_ref.id 1
_struct_ref.entity_id 1
_struct_ref.db_name UNP
_struct_ref.pdbx_db_accession TEST
_struct_ref.pdbx_db_isoform ?
_struct_ref.db_code TEST
_struct_ref_seq.align_id 1
_struct_ref_seq.pdbx_auth_seq_align_beg 99
_struct_ref_seq.pdbx_auth_seq_align_end 99
_struct_ref_seq.pdbx_PDB_id_code 0TST
_struct_ref_seq.ref_id 1
_struct_ref_seq.pdbx_strand_id A
_struct_ref_seq.pdbx_db_accession TEST
_struct_ref_seq.seq_align_beg 1
_struct_ref_seq.seq_align_end 2
_struct_ref_seq.db_align_beg 4
_struct_ref_seq.db_align_end 5
_pdbx_struct_assembly.id 1
_pdbx_struct_assembly.oligomeric_count 1
_pdbx_struct_assembly_gen.assembly_id 1
_pdbx_struct_assembly_gen.asym_id_list P,L
_pdbx_struct_assembly_gen.oper_expression 1
_pdbx_entity_instance_feature.comp_id LIG
_pdbx_entity_instance_feature.feature_type 'SUBJECT OF INVESTIGATION'
_pdbx_entity_nonpoly.entity_id 2
_pdbx_entity_nonpoly.comp_id LIG
_pdbx_entity_nonpoly.name 'Test ligand'
loop_
_entity.id
_entity.type
1 polymer
2 non-polymer
loop_
_struct_asym.id
_struct_asym.entity_id
P 1
L 2
loop_
_chem_comp_atom.comp_id
_chem_comp_atom.atom_id
_chem_comp_atom.type_symbol
GLY N N
GLY CA C
GLY C C
GLY O O
LIG C1 C
LIG O1 O
loop_
_atom_site.group_PDB
_atom_site.id
_atom_site.type_symbol
_atom_site.label_atom_id
_atom_site.label_alt_id
_atom_site.label_comp_id
_atom_site.label_asym_id
_atom_site.label_entity_id
_atom_site.label_seq_id
_atom_site.pdbx_PDB_ins_code
_atom_site.Cartn_x
_atom_site.Cartn_y
_atom_site.Cartn_z
_atom_site.occupancy
_atom_site.B_iso_or_equiv
_atom_site.auth_seq_id
_atom_site.auth_comp_id
_atom_site.auth_asym_id
_atom_site.auth_atom_id
_atom_site.pdbx_PDB_model_num
ATOM 1 N N . GLY P 1 1 ? 1 0 0 1 20 99 GLY A N 1
ATOM 2 C CA . GLY P 1 1 ? 2 0 0 1 20 99 GLY A CA 1
ATOM 3 C C . GLY P 1 1 ? 3 0 0 1 20 99 GLY A C 1
ATOM 4 O O . GLY P 1 1 ? 3 1 0 1 20 99 GLY A O 1
ATOM 5 N N . GLY P 1 2 B 4 0 0 1 20 99 GLY A N 1
ATOM 6 C CA . GLY P 1 2 B 5 0 0 1 20 99 GLY A CA 1
ATOM 7 C C . GLY P 1 2 B 6 0 0 1 20 99 GLY A C 1
ATOM 8 O O . GLY P 1 2 B 6 1 0 1 20 99 GLY A O 1
"""
LIGAND = """HETATM 9 C C1 . LIG L 2 . ? 3 4 0 1 20 501 LIG X C1 1
HETATM 10 O O1 . LIG L 2 . ? 4 5 0 1 20 501 LIG X O1 1
"""


def feature(pos, kind="Binding site", name="ATP"):
    """生成精确单点，注释和实验论文通过同一虚构编号绑定。"""
    point = {"value": pos, "modifier": "EXACT"}
    return dict(type=kind, location=dict(start=point, end=point),
                ligand=dict(name=name, id="ChEBI:TEST"), description="",
                evidences=[dict(source="PubMed", id="12345", evidenceCode="ECO:0000269")])


def record():
    """虚构引用仅供校验内部关联，不读写研究档案。"""
    ref = dict(citation=dict(id="12345", citationType="journal article", title="Synthetic",
                             citationCrossReferences=[dict(database="PubMed", id="12345")]))
    return dict(primaryAccession="TEST", organism=dict(taxonId=9606),
                entryType="UniProtKB reviewed (Swiss-Prot)", references=[ref],
                sequence={"value": "TTTGG"}, features=[feature(4), feature(5)])


class AnnotationTests(TestCase):
    def test_inference_and_unlinked_paper_excluded(self):
        for change in ("code", "pmid", "isoform", "range", "source", "reference"):
            data = record()
            for item in data["features"]:
                evidence = item["evidences"][0]
                if change == "code":
                    evidence["evidenceCode"] = "ECO:0000250"
                if change == "pmid":
                    evidence["id"] = "98765"
                if change == "isoform":
                    item["location"]["sequence"] = "TEST-2"
                if change == "range":
                    item["location"]["end"] = {"value": 9, "modifier": "EXACT"}
                if change == "source":
                    evidence["source"] = "PROSITE-ProRule"
                if change == "reference":
                    data["references"] = []
            self.assertFalse(any(r[1] for r in sites._annotations(data)), change)

    def test_only_matching_site_identity_can_group(self):
        data = record()
        data["features"].extend([feature(4, name="ATP", kind="Active site"),
                                 feature(4, name="NAD")])
        groups = list(sites._annotations(data))
        self.assertEqual(sorted(len(r[2]) for r in groups), [1, 1, 2])
        self.assertTrue(all(r[1] and list(r[3]) == ["12345"] for r in groups))


@skipUnless(find_spec("gemmi"), "需用 A06 隔离科学环境运行结构测试")
class StructureTests(TestCase):
    def setUp(self):
        self.spec = dict(pdb_id="0TST", chains=["A"], source_type="experimental", uniprot="TEST")
        self.data = record()
        self.data["features"] = []
        differences = {"rcsb_" + d + "_count": 0 for d in sites.DIFFERENCES}
        self.candidate = dict(spec=self.spec, identity=[dict(
            auth_chain="A", entity_id="1", label_chains=["P"], pdb_id="0TST", uniprot="TEST",
            identity_check="matched", sequence_differences=differences)])

    def rows(self, cif=CIF+LIGAND):
        return sites.extract(cif, self.spec, self.data, self.candidate)

    def test_direct_keeps_author_labels_and_canonical_positions(self):
        row, = self.rows()
        self.assertTrue(row["eligible"], row["reason_zh"])
        self.assertEqual(row["grade"], "A")
        self.assertEqual(row["ligand"]["chain"], "X")
        self.assertEqual(row["center"], [3.5, 4.5, 0.0])
        self.assertEqual([(r["sequence"], r["position"]) for r in row["residues"]],
                         [("99", 4), ("99B", 5)])
        self.assertEqual(row["pmids"], ["12345"])
        self.assertEqual(self.rows()[0], row)

    def test_rejects_role_identity_method_assembly_atom_and_citation_issues(self):
        for old, new in [
            ("9606", "10090"), ("X-RAY DIFFRACTION", "SOLUTION NMR"),
            ("SUBJECT OF INVESTIGATION", "NO FUNCTIONAL ROLE"),
            ("db_isoform ?", "db_isoform TEST-2"), ("db_align_end 5", "db_align_end 6"),
            ("oligomeric_count 1", "oligomeric_count 2"), ("_PubMed 12345", "_PubMed ?"),
            ("1 20 501", "0.5 20 501"), ("LIG", "EDO"), ("LIG O1 O", "LIG O1 O\nLIG O2 O"),
            ("1 20 501", "? 20 501"), ("C C1 . LIG", "C C1 B LIG"),
            ("GLY O O", "GLY O O\nGLY CB C"),
        ]:
            with self.subTest(old=old):
                rows = self.rows((CIF+LIGAND).replace(old, new))
                self.assertTrue(rows and all(r["reason_zh"] and not r["eligible"] for r in rows))
                self.assertFalse(any(r["grade"] == "B" for r in rows))

    def test_mutation_and_missing_sequence(self):
        self.data["sequence"]["value"] = "TTTGA"
        self.assertFalse(self.rows()[0]["eligible"])
        self.data = {}
        self.assertFalse(self.rows()[0]["eligible"])

    def test_covalent_or_adjacent_gap_rejected(self):
        for extra in [
            "_struct_conn.conn_type_id covale\n_struct_conn.ptnr1_label_asym_id L\n",
            "_pdbx_unobs_or_zero_occ_residues.auth_asym_id A\n"
            "_pdbx_unobs_or_zero_occ_residues.label_seq_id 3\n",
        ]:
            self.assertFalse(self.rows(CIF + LIGAND + extra)[0]["eligible"])

    def test_disconnected_experimental_points_stay_separate(self):
        self.data = record()
        rows = self.rows(CIF.replace("2 B ", "2 B 1"))
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual([r["critical_positions"] for r in rows], [[4], [5]])
        self.assertEqual(len({r["site_id"] for r in rows}), 2)
        self.assertTrue(all(r["grade"] == "B" and not r["eligible"] for r in rows))

    def test_experimental_single_record_needs_manual_review(self):
        self.data = record()
        self.data["features"].pop()
        row, = self.rows(CIF)
        self.assertEqual(row["grade"], "B", row["reason_zh"])
        self.assertTrue(row["review_required"])
        self.assertFalse(row["eligible"])

    def test_independent_binding_and_active_features(self):
        self.data = record()
        self.data["features"] += [feature(p, "Active site") for p in (4, 5)]
        rows = self.rows(CIF)
        self.assertEqual(len(rows), 2, rows)
        for row in rows:
            self.assertEqual(row["grade"], "B", row["reason_zh"])
            self.assertTrue(row["eligible"], row["reason_zh"])
            self.assertEqual(row["critical_positions"], [4, 5])
        self.assertNotEqual(rows[0]["site_id"], rows[1]["site_id"])

    def test_functional_site_replay_and_model_unavailable(self):
        from hashlib import sha256
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from science_modules.a06 import site_policy as policy, site_screen as screen
        from storage import file_record, write_json

        with TemporaryDirectory() as d:
            home = Path(d)

            def save(name, data):
                f = home / (name + '.json')
                write_json(f, data)
                return file_record(home, f, name)

            raw = save('annotation', record())
            req = save('automatic_source_request', dict(
                url='https://rest.uniprot.org/uniprotkb/TEST.json', state='success', file=raw))
            cif = home/'example.cif'
            cif.write_text(CIF, encoding='ascii')
            source = dict(self.candidate, cif=file_record(home, cif, 'cif'))
            item = dict(target_id='T', symbol='TEST', uniprot='TEST')
            conn = dict(files=[raw, req, source['cif']], receptors=[dict(item, candidates=[source])])
            cfg = dict(box_padding=5.)
            strategies = ['experimental']
            binary = home/'synthetic'
            binary.write_bytes(b'fixture')
            with patch('science_modules.a06.coverage_sources.alphafold', side_effect=OSError('offline')) as model:
                with patch.object(screen, 'prepare_site', side_effect=ValueError('受体失败')):
                    rows, proofs = screen.screen(home, home/'first', None, cfg, conn, strategies, lambda x: None)
                model.assert_called_once()
                self.assertEqual(proofs[0]['model_error'], 'offline')
                self.assertIn('offline', rows[-1]['issue'])
                self.assertFalse(policy.summarize(rows, strategies, 2)['can_freeze'])
                with patch('science_modules.a06.receptor_cli_paths.prepare', return_value=binary):
                    rows, proofs = screen.screen(home, home/'retry', None, cfg, conn, strategies, lambda x: None)
                model.assert_called_once()
            request = dict(version=policy.VERSION, strategies=strategies, context_hash='context')
            report = dict(request, request=save('request', request), input_key='test', config=cfg,
                          rows=rows, compound_count=2, objects=[dict(connection=conn, proofs=proofs)],
                          files=[], vina_sha256=sha256(binary.read_bytes()).hexdigest())
            lock = dict(policy.seal(report, {}), report=save('review', report), context_hash='context')
            ref = save('pocket_freeze', lock)
            _, checked = screen.verified(home, ref, 'test', cfg, [item], binary)
            self.assertEqual(checked[0]['state'], 'ready')
            self.assertEqual(checked[0]['accepted']['grade'], 'B')
            from science_modules.a06 import layered
            for mode in layered.MODES:
                with patch('science_modules.a06.receptor_cli_paths.prepare', return_value=binary):
                    rows,proofs=screen.screen(home,home/mode,None,cfg,conn,strategies,lambda x:None,mode)
                request=dict(version=layered.VERSION,mode=mode,strategies=strategies,context_hash='context')
                report=dict(request,rules=layered.rules(mode),request=save(mode+'req',request),
                            input_key='test',config=cfg,rows=rows,compound_count=2,files=[],
                            objects=[dict(connection=conn,proofs=proofs)],vina_sha256=sha256(binary.read_bytes()).hexdigest())
                lock=dict(policy.seal(report,{}),report=save(mode+'review',report),context_hash='context')
                _,checked=screen.verified(home,save(mode+'freeze',lock),'test',cfg,[item],binary)
                self.assertEqual(checked[0]['accepted']['layer'],'strict')
                self.assertTrue(checked[0]['accepted']['geometry']['residues'])

    def test_prediction_freeze_replay(self):
        from hashlib import sha256
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from science_modules.a06 import layered,site_policy as policy,site_screen as screen
        from storage import file_record,write_json

        with TemporaryDirectory() as d:
            home=Path(d)
            def save(name,data):
                f=home/(name+'.json')
                write_json(f,data)
                return file_record(home,f,name)
            raw=save('annotation',self.data)
            req=save('automatic_source_request',dict(
                url='https://rest.uniprot.org/uniprotkb/TEST.json',state='success',file=raw))
            cif=home/'example.cif'
            cif.write_text(CIF.replace('B 6 1 0 1 20','B 6 1 1 1 20'),encoding='ascii')
            source=dict(self.candidate,cif=file_record(home,cif,'cif'))
            item=dict(target_id='T',symbol='TEST',uniprot='TEST')
            conn=dict(files=[raw,req,source['cif']],receptors=[dict(item,candidates=[source])])
            binary=home/'synthetic'
            binary.write_bytes(b'fixture')
            cfg=dict(box_padding=5.)
            def predict(tools,pdb,folder,root,method):
                return dict(input_pdb=file_record(root,pdb,'source'))
            predicted=dict(residue_ids='A_99 A_99B',center_x='3.5',center_y='1',center_z='0',score='1',probability='0.5')
            with patch.object(screen,'predictions',return_value=[(2,predicted)]),patch(
                    'docking_p2rank.predict_files',side_effect=predict),patch(
                    'science_modules.a06.coverage_sources.alphafold',side_effect=OSError('offline')),patch(
                    'science_modules.a06.receptor_cli_paths.prepare',return_value=binary):
                rows,proofs=screen.screen(home,home/'work',home,cfg,conn,['experimental'],lambda x:None,'standard')
                request=dict(version=layered.VERSION,mode='standard',strategies=['experimental'],context_hash='context')
                report=dict(request,rules=layered.rules('standard'),request=save('req',request),
                            input_key='test',config=cfg,rows=rows,compound_count=2,files=[],
                            objects=[dict(connection=conn,proofs=proofs)],vina_sha256=sha256(binary.read_bytes()).hexdigest())
                self.assertTrue(any(r.get('pure') and r['quality_ok'] for r in rows),[r['issue'] for r in rows])
                lock=dict(policy.seal(report,{}),report=save('review',report),context_hash='context')
                _,checked=screen.verified(home,save('freeze',lock),'test',cfg,[item],binary)
                self.assertEqual(checked[0]['accepted']['grade'],'C')
                self.assertEqual(checked[0]['accepted']['rank'],2)

    def test_no_implicit_downgrade_or_merging_of_unrelated_papers(self):
        self.data = record()
        second = deepcopy(self.data["references"][0])
        second["citation"]["id"] = "98765"
        second["citation"]["citationCrossReferences"][0]["id"] = "98765"
        self.data["references"].append(second)
        self.data["features"][1]["evidences"][0]["id"] = "98765"
        self.assertFalse(any(row["eligible"] for row in self.rows(CIF)))
