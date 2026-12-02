"""Native gallery-dl-rs adapter. No shell, arbitrary config, or postprocessors."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from gallery_proxy import guarded_proxy


PLATFORMS = {
    'x': ('x.com', 'twitter.com'),
    'threads': ('threads.com', 'threads.net'),
    'xiaohongshu': ('xiaohongshu.com', 'xhslink.com'),
    'instagram': ('instagram.com',),
    'facebook': ('facebook.com', 'fb.watch'),
    'bluesky': ('bsky.app',),
    'reddit': ('reddit.com', 'redd.it'),
    'pinterest': ('pinterest.com', 'pin.it'),
    'pixiv': ('pixiv.net',),
    'imgur': ('imgur.com',),
    'tumblr': ('tumblr.com',),
}
IMAGE_EXTENSIONS = ('jpg', 'jpeg', 'png', 'webp', 'gif', 'avif', 'heic', 'heif', 'bmp', 'tiff')
VIDEO_EXTENSIONS = ('mp4', 'webm', 'mov', 'mkv', 'm4v', 'avi', 'ts')


def platform_for_url(url):
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    return next((name for name, domains in PLATFORMS.items()
                 if any(host == domain or host.endswith('.' + domain) for domain in domains)), None)


def engine_for_url(url, options):
    if options.engine != 'auto':
        return options.engine
    if options.media_type == 'images':
        return 'gallery-dl-rs'
    if options.download_type != 'video':
        return 'yt-dlp'
    return 'gallery-dl-rs' if platform_for_url(url) else 'yt-dlp'


def cookie_options(url, options, state_dir, ytdl_options):
    result = dict(ytdl_options)
    if not options.use_cookies:
        result['cookiefile'] = None
        result['cookiesfrombrowser'] = None
        return result
    platform = platform_for_url(url)
    if platform:
        saved = os.path.join(state_dir, f'cookies-{platform}.txt')
        if os.path.isfile(saved):
            result['cookiefile'] = saved
            result.pop('cookiesfrombrowser', None)
    return result


def download_gallery(download, put_status):
    """Download into an isolated staging folder, then publish confined files.

    Per-task filenames isolate concurrent galleries and do not depend on remote
    titles. The adapter deliberately does not execute gallery-dl configuration.
    Output is observed on disk instead of parsing human-readable progress logs.
    """
    from ytdl import _is_within_directory, _sanitize_path_component

    root = os.path.realpath(download.download_dir)
    task = hashlib.sha256(download.info.url.encode()).hexdigest()[:16]
    prefix = _sanitize_path_component(download.info.custom_name_prefix) or ''
    target = os.path.realpath(os.path.join(root, f'{prefix}gallery-{task}'))
    if not _is_within_directory(root, target):
        raise ValueError('Gallery destination escapes download directory')
    os.makedirs(target, exist_ok=True)
    if download.state_dir and _is_within_directory(os.path.realpath(download.state_dir), target):
        raise ValueError('Gallery destination is inside state directory')
    with tempfile.TemporaryDirectory(prefix='.staging-', dir=target) as staging, guarded_proxy(download.allow_private) as proxy:
        command = [
            'gallery-dl-rs', '--native-config-ignore', '--proxy', proxy,
            '--directory', staging, '--jobs', '1', '--quiet',
        ]
        cookiefile = download.ytdl_opts.get('cookiefile')
        if cookiefile:
            command += ['--cookies', cookiefile]
        media_type = download.info.media_type
        extensions = IMAGE_EXTENSIONS if media_type == 'images' else VIDEO_EXTENSIONS
        if media_type != 'all':
            command += ['--filter', f'extension in {list(extensions)!r}']
        if download.info.playlist_item_limit:
            command += ['--range', f'1-{download.info.playlist_item_limit}']
        command += ['--', download.info.url]
        published = set()

        def publish():
            # Never follow symlinks or expose partial/checkpoint/config files.
            for path in Path(staging).rglob('*'):
                if path.is_symlink() or not path.is_file():
                    continue
                if path.suffix.lower().lstrip('.') not in IMAGE_EXTENSIONS + VIDEO_EXTENSIONS:
                    continue
                relative = path.relative_to(staging)
                key = str(relative)
                if key in published:
                    continue
                name = hashlib.sha256(key.encode()).hexdigest()[:10] + '-' + (_sanitize_path_component(path.name) or 'media')
                destination = os.path.realpath(os.path.join(target, name))
                if not _is_within_directory(target, destination):
                    raise ValueError('Gallery filename escapes task directory')
                os.replace(path, destination)
                published.add(key)
                put_status({'status': 'downloading', 'gallery_file': destination,
                            'msg': f'{len(published)} files downloaded'})

        # Discard stderr: extractor diagnostics can contain signed URLs or
        # authentication details. A bounded error is shown without raw output.
        with open(os.devnull, 'wb') as errors:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=errors, env={**os.environ, 'NO_PROXY': '', 'no_proxy': ''})
            try:
                while True:
                    try:
                        code = process.wait(timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    # Native CLI renames partial files only once complete.
                    publish()
                publish()
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        if code:
            raise RuntimeError(f'gallery-dl-rs failed (exit {code}); check URL, saved platform cookies and site support. '
                               f'{len(published)} completed files retained.')
        if not published:
            raise RuntimeError('gallery-dl-rs returned no matching media')
        return len(published)
