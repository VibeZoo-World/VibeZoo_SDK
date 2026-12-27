"""VibeZoo command line."""
import argparse
import json
from pathlib import Path
import sys

from .experiments import evaluate, replay


def parser():
    parser = argparse.ArgumentParser(prog='vibezoo')
    cmds = parser.add_subparsers(dest='cmd', required=True)
    run = cmds.add_parser('eval', help='Run a policy across scenes and seeds')
    run.add_argument('worlds', nargs='+')
    run.add_argument('--out', required=True)
    run.add_argument('--receipt')
    run.add_argument('--config')
    run.add_argument('--task', choices=['person_following', 'visual_navigation', 'push_object'], default='person_following')
    run.add_argument('--agent', choices=['wheeled_robot','pedestrian','drone'])
    run.add_argument('--target-actor', metavar='GALLERY_ID',
                     help='Unreal person_following target appearance, e.g. uz-animal-03')
    run.add_argument('--engine', choices=['unreal','web','mujoco'])
    run.add_argument('--policy', choices=['vision','oracle','stationary','wrong_person','autopilot'], default='vision')
    run.add_argument('--weights', help='A trained point-goal policy.json')
    run.add_argument('--clock', choices=['realtime', 'ticks', 'fixed'])
    run.add_argument('--dt', type=float, default=.14)
    run.add_argument('--ticks', type=int, default=5)
    run.add_argument('--horizon', type=int)
    run.add_argument('--seed', type=int, action='append')
    run.add_argument('--randomize', action='store_true')
    run.add_argument('--geometry-only', action='store_false', dest='require_identity',
                     help='Allow spatial tests without a mask when using the oracle')
    rep = cmds.add_parser('replay', help='Re-score an episode and optionally reapply actions')
    rep.add_argument('episode')
    rep.add_argument('--gif')
    rep.add_argument('--video')
    rep.add_argument('--rerun')
    rep.add_argument('--receipt')
    shot = cmds.add_parser('record', help='Film two animated characters in an already launched Tracking world')
    shot.add_argument('world')
    shot.add_argument('--video', dest='video_path', required=True)
    shot.add_argument('--target-actor', default='uz-dog-20')
    shot.add_argument('--side', choices=['left','right'], default='right')
    shot.add_argument('--frames', type=int, default=60)
    shot.add_argument('--ticks', type=int, default=3)
    shot.add_argument('--fps', type=int, default=15)
    shot.add_argument('--receipt')
    create = cmds.add_parser('init')
    create.add_argument('path')
    create.add_argument('--variant', choices=['campus','courtyard'], default='campus')
    cmds.add_parser('check').add_argument('path')
    package = cmds.add_parser('pack')
    package.add_argument('path')
    package.add_argument('output')
    publish = cmds.add_parser('publish')
    publish.add_argument('archive', help='Local ZIP up to 2 GB or a public ModelScope, Hugging Face or GitHub URL')
    publish.add_argument('--name', default='', help='Display name (required for a local ZIP)')
    publish.add_argument('--author', default='')
    publish.add_argument('--sharing', choices=['source','binary'], required=True)
    publish.add_argument('--source-url')
    publish.add_argument('--sim-ready', action=argparse.BooleanOptionalAction, required=True)
    publish.add_argument('--kind', choices=['model','ue','blend'], default='model')
    publish.add_argument('--task', choices=['Tracking','Navigation'], default='Tracking')
    from .platforms import PLATFORMS, recommended_platform
    publish.add_argument('--platform', choices=PLATFORMS, default='windows',
                         help=f'Target runtime (default windows for compatibility; this host suggests {recommended_platform()})')
    publish.add_argument('--request',default='')
    train = cmds.add_parser('train')
    train.add_argument('worlds', nargs='+')
    train.add_argument('--out',required=True)
    train.add_argument('--seed',type=int,action='append')
    train.add_argument('--epsilon',type=float,default=.1)
    train.add_argument('--horizon',type=int,default=120)
    train.add_argument('--engine',choices=['unreal','web','mujoco'])
    train.add_argument('--clock',choices=['ticks','fixed','realtime'])
    split = cmds.add_parser('split')
    split.add_argument('candidates')
    split.add_argument('--test-count',type=int,required=True)
    split.add_argument('--seed',type=int,default=42)
    split.add_argument('--out',required=True)
    study = cmds.add_parser('pilot').add_subparsers(dest='mode',required=True)
    freeze = study.add_parser('freeze')
    freeze.add_argument('plan')
    freeze.add_argument('--out',required=True)
    summary = study.add_parser('summary')
    summary.add_argument('plan')
    summary.add_argument('results')
    summary.add_argument('--out',required=True)
    return parser


def main():
    args = vars(parser().parse_args())
    cmd = args.pop('cmd')
    try:
        if cmd == 'eval':
            weights = args.pop('weights')
            if weights:
                from .training import Navigator
                if args['task'] != 'visual_navigation':
                    raise ValueError('Navigator weights require --task visual_navigation')
                args['policy'] = Navigator(weights)
            if len(args['worlds']) > 1 and (args['receipt'] or args['config']):
                raise ValueError('Multiple worlds require separate configs and receipts in each world')
            result = evaluate(**{k:v for k,v in args.items() if k!='seed'}, seeds=args['seed'] or [42])
            passed = result['passed'] == len(result['episodes'])
        elif cmd == 'record':
            from .record import record
            result = record(**args)
            passed = True
        elif cmd == 'replay':
            result = replay(args['episode'], args['gif'], args['rerun'], args['receipt'], video_path=args['video'])
            passed = result['status']=='passed' and result.get('rerun', result)['status']=='passed'
        elif cmd in ('init','check','pack'):
            from . import project
            result = getattr(project, cmd)(**args)
            passed = result.get('ok',True)
        elif cmd == 'publish':
            from .publish import publish
            result = publish(**args)
            passed = True
        elif cmd == 'train':
            from .training import train
            args['seeds'] = args.pop('seed') or [1,2,3]
            result = train(**args)
            passed = True
        elif cmd in ('split','pilot'):
            from . import pilot
            from .env import read
            if cmd == 'split':
                result = pilot.split(read(args['candidates']),args['test_count'],args['seed'])
            elif args['mode']=='freeze':
                result = pilot.freeze(read(args['plan']))
            else:
                result = pilot.summarize(read(args['plan']),read(args['results']))
            with Path(args['out']).open('x',encoding='utf-8') as out:
                json.dump(result,out,ensure_ascii=False,indent=2)
            passed = True
        else:
            raise ValueError(cmd)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if passed else 1
    except (OSError, RuntimeError, ValueError, ImportError, KeyError) as exc:
        print(f'{cmd}: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
