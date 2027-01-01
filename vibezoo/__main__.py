"""VibeZoo command line."""
import argparse
import json
from pathlib import Path
import sys

from .experiments import evaluate, replay


def _json_file(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _presentation(command):
    from .metadata import ROLES, SCOPES, LABELS
    data = command.add_mutually_exclusive_group()
    data.add_argument('--metadata-file', dest='metadata', type=_json_file, metavar='JSON',
                      help='Gallery metadata JSON file')
    data.add_argument('--metadata', type=json.loads, help='Inline Gallery metadata JSON object')
    command.add_argument('--cover', help='Local project photo to use as cover')
    command.add_argument('--photo', dest='photos', action='append', help='Local project photo (repeatable)')
    command.add_argument('--cover-index', type=int, help='Zero-based index in the photo list')
    command.add_argument('--role', '--category', choices=ROLES)
    command.add_argument('--scope', choices=SCOPES)
    command.add_argument('--label', dest='labels', action='append', choices=LABELS)
    command.add_argument('--location', type=json.loads, help='JSON object with name, region, lat and lon')
    command.add_argument('--license-note')
    command.add_argument('--title-en')
    command.add_argument('--description-en')


class _CLI(argparse.ArgumentParser):
    def parse_args(self, args=None, namespace=None):
        # Accept the former command in scripts without advertising it in help.
        args = sys.argv[1:] if args is None else list(args)
        if args and args[0] == 'publish':
            args = ['upload', *args[1:]]
        elif args and args[0] == 'export':
            args = ['package-ue5', *args[1:]]
        if args and args[0] == 'upload':
            if '--sim-ready' in args:
                from .publish import UPLOAD_MIGRATION
                self.error(UPLOAD_MIGRATION)
            if '--no-sim-ready' in args:
                # Discard inactive defaults sent by older listing-only scripts.
                legacy = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
                legacy.add_argument('--no-sim-ready', action='store_true')
                for key in ('--platform', '--task', '--request'):
                    legacy.add_argument(key)
                _, args = legacy.parse_known_args(args)
        return super().parse_args(args,namespace)


def parser():
    parser = _CLI(prog='vibezoo')
    cmds = parser.add_subparsers(dest='cmd', required=True)
    original = cmds.add_parser('source', help='Show the source page or download a public original')
    original.add_argument('asset_id', help='Gallery ID of a scene, actor or object')
    options = original.add_mutually_exclusive_group()
    options.add_argument('--with-dependencies', action='store_true', help='Save a verified GLB or glTF with its external buffers and textures in a new ZIP')
    options.add_argument('--source-archive', action='store_true', help='Explicitly save the separate source code ZIP, without a Blender model')
    original.add_argument('--output', help='Save the original to a new file. Omit to print links only.')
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
    run.add_argument('--policy', choices=['vision','appearance','pace','oracle','stationary','wrong_person','autopilot'], default='vision')
    run.add_argument('--weights', help='A trained point-goal policy.json')
    run.add_argument('--clock', choices=['realtime', 'ticks', 'fixed'])
    run.add_argument('--dt', type=float, default=.14)
    run.add_argument('--ticks', type=int, default=5)
    run.add_argument('--horizon', type=int)
    run.add_argument('--seed', type=int, action='append')
    run.add_argument('--randomize', action='store_true')
    run.add_argument('--scenario', help='Named reset options in the world, e.g. crossing or quiet in Tide Market')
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
    shot.add_argument('--target-actor', default='uz-animal-03')
    shot.add_argument('--side', choices=['left','right'], default='right')
    shot.add_argument('--frames', type=int, default=60)
    shot.add_argument('--ticks', type=int, default=3)
    shot.add_argument('--fps', type=int, default=15)
    shot.add_argument('--receipt')
    create = cmds.add_parser('init')
    create.add_argument('path')
    create.add_argument('--variant', choices=['campus','courtyard','academy','market'], default='campus')
    create.add_argument('--seed', type=int, help='Recreate a market or academy layout from a 32-bit seed')
    create.add_argument('--preview', metavar='FILE.html',
                        help='Also write a standalone offline tour for an academy or market')
    from .arena_runner import options as arena_options
    arena_options(cmds.add_parser('arena', help='Run local MuJoCo tasks or a shared Gallery replay'), gallery=True)
    lab = cmds.add_parser('navlab', help='Generate a local navigation experiment')
    lab.add_argument('path', help='New output directory')
    lab.add_argument('--variant', choices=['academy', 'market'], default='academy')
    lab.add_argument('--seed', type=int, action='append', help='Layout seed, repeat for more layouts')
    lab.add_argument('--zip', action='store_true', dest='archive', help='Also write a portable ZIP beside the directory')
    cmds.add_parser('check').add_argument('path')
    package = cmds.add_parser('pack')
    package.add_argument('path')
    package.add_argument('output')
    package.add_argument('--sharing',choices=['source','binary'],default='source')
    from .auth import SCOPES
    login = cmds.add_parser('login', help='Authorize this device once')
    login.add_argument('--name', default='VibeZoo SDK')
    login.add_argument('--scope', dest='scopes', action='append', choices=SCOPES,
                       help='Requested permission (repeatable, default submission)')
    cmds.add_parser('logout', help='Revoke the current agent token')
    cmds.add_parser('mcp', help='Connect an MCP host over stdio with your device login')
    upload = cmds.add_parser('upload',help='Add a project to the Gallery', allow_abbrev=False)
    upload.add_argument('archive', help='Local ZIP up to 2 GB or a public ModelScope, Hugging Face or GitHub URL')
    upload.add_argument('--name', default='', help='Display name (required for a local ZIP)')
    upload.add_argument('--author', default='')
    upload.add_argument('--parent-asset-id', help='Submit a complete improved version of this current Gallery ID')
    upload.add_argument('--description', default='', help='Describe the project and any improvements (up to 500 characters)')
    upload.add_argument('--sharing', choices=['source','binary'], required=True,
                         help='Use source to publish originals, binary to share only compiled output.')
    upload.add_argument('--source-url')
    upload.add_argument('--revision', default='', help='GitHub only. Pin a full 40- or 64-character commit hash.')
    upload.add_argument('--kind', choices=['model','ue','blend'], default='model')
    upload.add_argument('--entry', default='', help='Relative entry path for a public import')
    upload.add_argument('--license', default='', help='GitHub license information')
    upload.add_argument('--submission-id', dest='request_id', help='Explicit 32-character hex idempotency key')
    upload.add_argument('--request-id', help=argparse.SUPPRESS)
    _presentation(upload)
    batch = cmds.add_parser('upload-batch', help='Upload local ZIPs or public links from a JSON manifest')
    batch.add_argument('manifest')
    batch.add_argument('--workers', '--concurrency', type=int, default=2)
    batch.add_argument('--no-resume', dest='resume', action='store_false')
    batch.add_argument('--no-skip-submitted', dest='skip_submitted', action='store_false',
                       help='Create new submissions for items with no explicit request_id')
    cmds.add_parser('status', help='Show the receipt and current task state').add_argument('job_id', nargs='?')
    listing = cmds.add_parser('projects', help='List your projects')
    listing.add_argument('--page', type=int, default=0)
    listing.add_argument('--limit', type=int, default=20)
    listing.add_argument('--id')
    listing.add_argument('--state')
    cmds.add_parser('retry', help='Retry a retryable project').add_argument('job_id')
    edit = cmds.add_parser('edit', help='Update a listed asset')
    edit.add_argument('asset_id')
    edit.add_argument('--edit-version', help='Version returned by get_asset')
    _presentation(edit)
    from .platforms import PLATFORMS
    export = cmds.add_parser('package-ue5',help='Package a Gallery scene as a UE5 binary for your target platform')
    export.add_argument('asset_id', help='Scene ID from the Gallery')
    export.add_argument('--platform',choices=PLATFORMS,required=True)
    export.add_argument('--author',default='')
    export.add_argument('--task', choices=['Tracking','Navigation'], default='Tracking')
    export.add_argument('--request',default='')
    export.add_argument('--request-id')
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
    if cmd == 'mcp':
        from .mcp import serve
        return serve()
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
        elif cmd == 'source':
            from .original import source
            result = source(**args)
            passed = True
        elif cmd == 'record':
            from .record import record
            result = record(**args)
            passed = True
        elif cmd == 'replay':
            result = replay(args['episode'], args['gif'], args['rerun'], args['receipt'], video_path=args['video'])
            passed = result['status']=='passed' and result.get('rerun', result)['status']=='passed'
        elif cmd == 'arena':
            if args['path'].startswith(('https://', 'http://')):
                from .arena_gallery import run_link
                result = run_link(**args)
            else:
                if args.pop('verify', False):
                    raise ValueError('Use --verify with a shared task link or --replay TRACE with a local world')
                from .arena_runner import run
                result = run(**args)
            passed = True
        elif cmd == 'navlab':
            from .navlab import create
            result = create(**args)
            passed = True
        elif cmd in ('init','check','pack'):
            from . import project
            result = getattr(project, cmd)(**args)
            passed = result.get('ok',True)
        elif cmd in ('upload', 'package-ue5', 'login', 'logout', 'upload-batch'):
            from . import export, login, logout, upload, upload_batch
            result = {'upload': upload, 'package-ue5': export, 'login': login, 'logout': logout,
                      'upload-batch': upload_batch}[cmd](**args)
            passed = cmd != 'upload-batch' or all(row['ok'] for row in result)
        elif cmd in ('status', 'projects', 'edit', 'retry'):
            from . import Client
            client = Client()
            result = {'status': client.task_status, 'projects': client.list_projects,
                      'edit': client.edit_asset, 'retry': client.retry_task}[cmd](**args)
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
