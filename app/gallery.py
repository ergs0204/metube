"""Native gallery-dl-rs adapter. No shell, arbitrary config, or postprocessors."""

import hashlib
import http.cookiejar
import os
import re
import subprocess
import tempfile
import threading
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
GALLERY_FILENAME = "{username|author|uploader|'media'}_{title[:80]|description[:80]|caption[:80]|'untitled'}_{num|index|'01':>02}.{extension}"


def readable_gallery_filename(name):
    from ytdl import _sanitize_path_component

    name = re.sub(r'[\s-]+', '_', name)
    return _sanitize_path_component(name) or 'media'


def safe_extractor_reason(stderr):
    """Return only known diagnostic labels, never arbitrary extractor text.

    Substring matches select a constant; URLs, cookies and unexpected output
    cannot become part of a client-facing error.
    """
    text = stderr.lower()
    for fragment, label in (
        ('invalid netscape cookie', 'Cookie file rejected by extractor; check Netscape format'),
        ('threads authentication required', 'Threads authentication required; refresh platform cookies'),
        ('threads returned a web page', 'Threads returned a web page instead of post data'),
        ('threads rejected its post query', 'Threads rejected the post query'),
        ('threads post not found or not public', 'Threads post not found or not public'),
        ('unsupported url', 'Unsupported URL'),
        ('http 429', 'Rate limited (HTTP 429)'),
        ('http 403', 'Access denied (HTTP 403)'),
        ('http 401', 'Authentication required (HTTP 401)'),
    ):
        if fragment in text:
            return label
    return 'Extraction or download failed; check URL, cookies and site support'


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
            '--filename', GALLERY_FILENAME,
        ]
        cookiefile = download.ytdl_opts.get('cookiefile')
        if cookiefile:
            # A Threads post may explicitly embed Instagram media. Preserve
            # domain scoping and platform overrides in a private per-task jar.
            if platform_for_url(download.info.url) == 'threads':
                jar = http.cookiejar.MozillaCookieJar()
                for source in (os.path.join(download.state_dir, 'cookies.txt'),
                               os.path.join(download.state_dir, 'cookies-instagram.txt'), cookiefile):
                    if not os.path.isfile(source):
                        continue
                    loaded = http.cookiejar.MozillaCookieJar(source)
                    loaded.load(ignore_discard=True, ignore_expires=True)
                    for cookie in loaded:
                        if any(cookie.domain.lstrip('.') == domain or cookie.domain.lstrip('.').endswith('.' + domain)
                               for domain in ('threads.com', 'threads.net', 'instagram.com')):
                            jar.set_cookie(cookie)
                for cookie in jar:
                    if cookie.expires is None:
                        cookie.expires = 0
                cookiefile = os.path.join(staging, '.session-cookies.txt')
                jar.save(cookiefile, ignore_discard=True, ignore_expires=True)
                os.chmod(cookiefile, 0o600)
            command += ['--cookies', cookiefile]
        media_type = download.info.media_type
        extensions = IMAGE_EXTENSIONS if media_type == 'images' else VIDEO_EXTENSIONS
        if media_type != 'all':
            command += ['--filter', f'extension in {list(extensions)!r}']
        if download.info.playlist_item_limit:
            command += ['--range', f'1-{download.info.playlist_item_limit}']
        command += ['--', download.info.url]
        published = set()
        published_names = set()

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
                name = readable_gallery_filename(path.name)
                # Some extractors restart numbering in nested galleries. Keep
                # names readable without overwriting a sibling with the same name.
                stem, extension = os.path.splitext(name)
                suffix = 2
                while name in published_names:
                    name = f'{stem}_{suffix:02}{extension}'
                    suffix += 1
                destination = os.path.realpath(os.path.join(target, name))
                if not _is_within_directory(target, destination):
                    raise ValueError('Gallery filename escapes task directory')
                os.replace(path, destination)
                published.add(key)
                published_names.add(name)
                put_status({'status': 'downloading', 'gallery_file': destination,
                            'msg': f'{len(published)} files downloaded'})

        # Drain stderr continuously to avoid pipe deadlocks and unbounded logs.
        # Keep only a short tail in memory; publish allowlisted labels only.
        diagnostics = bytearray()
        def capture_errors(pipe):
            with pipe:
                while chunk := pipe.read(4096):
                    diagnostics.extend(chunk)
                    del diagnostics[:-16384]

        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, env={**os.environ, 'NO_PROXY': '', 'no_proxy': ''})
        reader = threading.Thread(target=capture_errors, args=(process.stderr,), daemon=True)
        reader.start()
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
            reader.join(timeout=3)
        if code:
            reason = safe_extractor_reason(diagnostics.decode('utf-8', errors='replace'))
            raise RuntimeError(f'gallery-dl-rs: {reason} (exit {code}). '
                               f'{len(published)} completed files retained.')
        if not published:
            raise RuntimeError('gallery-dl-rs returned no matching media')
        return len(published)
