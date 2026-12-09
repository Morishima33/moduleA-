"""A06探索复核。原资格、实际工具命令和原运行继续使用原协议。"""
from math import dist, isfinite
from types import FunctionType

from contracts import require
from docking_redocking import _inside_box, _poses
from . import plan_score_pair
from .two_pass import assess_attempt

VERSION = 'A06.exploratory.1'
RMSD_LIMIT = 3.5
HYDROGEN_LIMIT = 0.15
BOX_FAILURE = 'Top-1姿势超出已复核搜索盒'


def relaxed_reference(spec, evidence, target, config):
    """首遍必须只因2 Å重对接阈值失败；更严用户方案仍有效。"""
    if spec.get('pocket') != 'reference' or spec.get('source_type') != 'experimental':
        return None
    if config['requested_rmsd_max_A'] < config['strict_rmsd_A']:
        return None
    result = assess_attempt(spec, evidence, target, 1)
    if result['reason_zh'] == 'Top-1重对接RMSD超过2Å' and result['rmsd'] <= RMSD_LIMIT:
        return dict(result, state='ready', quality='探索', rmsd_limit_A=RMSD_LIMIT,
                    reason_zh=f"共晶 Top-1 RMSD {result['rmsd']:.3f} Å，探索上限 {RMSD_LIMIT:.1f} Å")
    return None


def inspect_boundary(pose, box):
    base = _inside_box(pose, box)
    lower, upper = base['lower_angstrom'], base['upper_angstrom']
    require(all(isfinite(atom[axis]) for atom in pose['atoms'].values() for axis in 'xyz'), '构象原子坐标无效')
    exceptions = []
    for serial in base['outside_atom_serials']:
        atom = pose['atoms'][serial]
        xyz = [atom[axis] for axis in 'xyz']
        nearest = [min(max(value, lo), hi) for value, lo, hi in zip(xyz, lower, upper)]
        exceptions.append({'serial': serial, 'atom_type': atom['atom_type'], 'distance_A': dist(xyz, nearest)})
    accepted = not exceptions or (len(exceptions) == 1 and exceptions[0]['atom_type'] in ('H', 'HD')
                                   and exceptions[0]['distance_A'] <= HYDROGEN_LIMIT + 1e-9)
    return dict(base, passed=accepted, original_passed=base['passed'], exceptions=exceptions)


def assess_execution(ligand_text, pose_text, box, config, execution):
    """只重审经原验证的盒边界失败，仍核对全部模式的原子身份。"""
    if execution['failure_kind'] != 'invalid_output' or execution['reason_zh'] != BOX_FAILURE:
        return None
    original = _poses(pose_text)[0]
    geometry = inspect_boundary(original, {'center_angstrom': box['center'], 'size_angstrom': box['size']})
    if not geometry['passed'] or geometry['original_passed']:
        return None
    frozen = plan_score_pair.top_pose
    verify = FunctionType(frozen.__code__, dict(frozen.__globals__, _inside_box=inspect_boundary),
                          frozen.__name__, frozen.__defaults__, frozen.__closure__)
    result = verify(ligand_text, pose_text, box, config)
    return dict(result, hydrogen_limit_A=HYDROGEN_LIMIT, atom=geometry['exceptions'][0])
