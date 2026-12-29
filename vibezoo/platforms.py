"""Validate Unreal delivery platform without assuming the SDK runs on the UE host."""
import sys

PLATFORMS = ('windows', 'linux')

def platform_of(value):
    if value is None:
        return 'windows'
    if value not in PLATFORMS:
        raise ValueError('Platform must be windows or linux')
    return value

def recommended_platform():
    """Suggest a native target only if the current host has one."""
    if sys.platform.startswith('linux'):
        return 'linux'
    if sys.platform == 'win32':
        return 'windows'
    return None

def delivery_platform(manifest, receipt=None):
    target = platform_of(manifest.get('platform'))
    base = manifest.get('base')
    if isinstance(base, dict) and 'platform' in base and platform_of(base['platform']) != target:
        raise ValueError('Core and world platforms differ')
    if target == 'linux' and isinstance(base, dict) and isinstance(base.get('files'), dict):
        required = {'UnrealZoo/Binaries/Linux/UnrealZoo', 'UnrealZoo/Content/Paks/pakchunk0-Linux.pak'}
        if not required.issubset(base['files']):
            raise ValueError('Linux Core inventory is incomplete')
    if receipt is not None and 'platform' in receipt and platform_of(receipt['platform']) != target:
        raise ValueError('Receipt and world platforms differ')
    # Validate platform-specific names when a full delivery declares them.
    chunk = manifest.get('chunk')
    if chunk is not None:
        if type(chunk) is not int or chunk < 1:
            raise ValueError('Invalid scene chunk')
        launch = manifest.get('launch')
        pak = manifest.get('pak')
        suffix = 'Windows' if target == 'windows' else 'Linux'
        extension = 'cmd' if target == 'windows' else 'sh'
        if launch is not None and not launch.endswith(f'/Launch-{chunk}.{extension}'):
            raise ValueError('Launcher does not match world platform')
        if pak is not None and not pak.endswith(f'/pakchunk{chunk}-{suffix}.pak'):
            raise ValueError('Scene Pak does not match world platform')
        mount = manifest.get('mount')
        if mount is not None and not mount.endswith(f'/UnrealZoo/Content/Paks/pakchunk{chunk}-{suffix}.pak'):
            raise ValueError('Mounted Pak does not match world platform')
        if target == 'linux' and isinstance(manifest.get('files'), dict):
            core = manifest.get('coreRoot')
            if not isinstance(core, str) or f'{core}/VibeZoo/{chunk}/Launch.py' not in manifest['files']:
                raise ValueError('Linux launcher script is missing from the world inventory')
    return target
