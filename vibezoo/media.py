"""Encode an existing experiment using its measured timestamps."""
import math
from pathlib import Path
import shutil
import subprocess

from .env import checksum


def video(root, rows, spec, output, *, fps=30):
    executable = shutil.which('ffmpeg')
    if not executable:
        try:
            from imageio_ffmpeg import get_ffmpeg_exe
        except ImportError as e:
            raise ImportError('Install ffmpeg or vibezoo[video]') from e
        executable = get_ffmpeg_exe()
    target = Path(output)
    if target.suffix.lower() != '.mp4':
        raise ValueError('Use an .mp4 video path')
    if target.exists():
        raise FileExistsError(target)
    clock = spec['clock']
    if clock == 'ticks':
        # No physical second can be inferred from an engine frame count.
        times = [i/5 for i in range(len(rows))]
    else:
        times = [r['t']-rows[0]['t'] for r in rows]
    if any(not math.isfinite(t) or t<0 or t>86400 for t in times):
        raise ValueError('Invalid episode duration')
    args = [executable, '-v','error','-nostdin','-n','-f','image2pipe','-framerate',str(fps),
            '-vcodec','png','-i','pipe:0','-an','-c:v','libx264','-crf','18',
            '-vf','pad=ceil(iw/2)*2:ceil(ih/2)*2','-pix_fmt','yuv420p',
            '-movflags','+faststart',str(target.resolve())]
    total = 0
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as proc:
        with proc.stdin as pipe:
            for i, row in enumerate(rows):
                hold = 1/fps if clock == 'playback' else .5
                end = times[i+1] if i+1<len(times) else times[-1]+hold
                data = (Path(root)/row['frame']).read_bytes()
                for _ in range(max(1, round(end*fps)-total)):
                    pipe.write(data)
                    total += 1
        if proc.wait():
            raise RuntimeError('FFmpeg failed')
    return dict(sha256=checksum(target), path=str(target), fps=fps, frames=total, seconds=total/fps,
                timing='5 recorded steps per second' if clock=='ticks' else 'sample timestamps, final hold 0.5s')
