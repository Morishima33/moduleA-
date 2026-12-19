"""隔离科学进程执行本研究已登记的自动分析授权。"""
import argparse
import json
from pathlib import Path
import sys
import sysconfig

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE / 'src'))


def add_science_packages():
    """仅加入服务器科学解释器的安装目录，不执行第三方 .pth 文件。"""
    environment = Path(sys.executable).parent.parent
    if (environment / 'pyvenv.cfg').is_file():
        if sys.platform == 'win32':
            paths = [environment / 'Lib' / 'site-packages']
        else:
            version = f'python{sys.version_info.major}.{sys.version_info.minor}'
            paths = [environment / 'lib' / version / 'site-packages']
    else:
        paths = [Path(sysconfig.get_path(role)) for role in ('purelib', 'platlib')]
    for path in paths:
        if path.is_dir() and str(path) not in sys.path:
            sys.path.append(str(path))


def main():
    """按服务器解释器与受管工具运行，后台逐步输出进度。"""
    parser = argparse.ArgumentParser()
    for name in ('request-file', 'result-file', 'data-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--tools-root', type=Path)
    parser.add_argument('--study', required=True)
    parser.add_argument('--joint-runtime', type=Path)
    args = parser.parse_args()
    add_science_packages()
    tools = args.tools_root
    if tools is not None:
        from docking_runtime import activate
        try:
            activate(tools)
        except (ImportError, OSError, ValueError, RuntimeError, KeyError) as error:
            print('对接工具核验失败，其他分支仍可执行。' + str(error), flush=True)
            tools = None
    from contracts import require, safe_id
    from modulea.core.automatic_pipeline import execute
    from modulea.core.kernel import full_workflow
    request = json.loads(args.request_file.read_text('utf-8'))
    if args.joint_runtime:
        from modulea.config import load_settings
        if 'site_job' in request:
            from modulea.core.site_review import execute as run_review
            require(tools is not None,'对接环境未就绪')
            settings = load_settings(runtime_dir=args.joint_runtime, data_root=args.data_root, science_tools_root=tools)
            result=run_review(settings,args.study,request,lambda message: print('PROGRESS '+message,flush=True))
            args.result_file.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
            return
        from modulea.core.joint_trial import execute_trial
        require(tools is not None and set(request)=={'run_id','key'}, '联合试跑工具或输入不完整')
        settings = load_settings(runtime_dir=args.joint_runtime, data_root=args.data_root, science_tools_root=tools)
        result = execute_trial(settings, args.study, request['run_id'], request['key'],
                               lambda message: print('PROGRESS '+message, flush=True))
        args.result_file.write_text(json.dumps(result,ensure_ascii=False), encoding='utf-8')
        return
    require(isinstance(request, dict) and set(request) == {'run_id'}, '自动分析后台输入错误。')
    safe_id(request['run_id'], 'autorun')
    result = execute(full_workflow(args.data_root), args.study, request['run_id'], tools=tools,
                     progress=lambda message: print('PROGRESS ' + message, flush=True))
    args.result_file.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
