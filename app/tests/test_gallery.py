"""Fork-specific engine routing and cookie policy regression coverage."""

from download_options import DownloadOptions
from gallery import cookie_options, engine_for_url, platform_for_url
import socket
import io
from unittest.mock import patch, MagicMock
import pytest
from gallery_proxy import _Handler
from gallery import download_gallery
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import ytdl  # Load dependencies before subprocess is mocked by adapter tests.


def test_readable_gallery_names_use_underscores():
    from gallery import readable_gallery_filename, GALLERY_FILENAME
    assert readable_gallery_filename('alice_My new-post_01.jpg') == 'alice_My_new_post_01.jpg'
    assert 'post_id' not in GALLERY_FILENAME
    assert 'shortcode' not in GALLERY_FILENAME


def test_threads_embed_cookie_jar_is_private_scoped_and_temporary(tmp_path):
    import http.cookiejar
    state = tmp_path / '.state'
    state.mkdir()
    shared = state / 'cookies.txt'
    shared.write_text('# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tfixture\n.unrelated.test\tTRUE\t/\tTRUE\t0\tsecret\tignored\n')
    threads = state / 'cookies-threads.txt'
    threads.write_text('# Netscape HTTP Cookie File\n.threads.com\tTRUE\t/\tTRUE\t0\tsessionid\tthreadsfixture\n')
    info = SimpleNamespace(url='https://www.threads.com/@user/post/BA', custom_name_prefix='',
                           media_type='all', playlist_item_limit=0)
    download = SimpleNamespace(download_dir=str(tmp_path), state_dir=str(state),
                               allow_private=False, info=info, ytdl_opts={'cookiefile': str(threads)})
    paths = []

    def launch(command, **kwargs):
        cookie = Path(command[command.index('--cookies') + 1])
        paths.append(cookie)
        assert cookie.stat().st_mode & 0o777 == 0o600
        jar = http.cookiejar.MozillaCookieJar(str(cookie))
        jar.load(ignore_discard=True, ignore_expires=True)
        assert {c.domain for c in jar} == {'.threads.com', '.instagram.com'}
        staging = Path(command[command.index('--directory') + 1])
        (staging / 'video.mp4').write_bytes(b'fixture')
        return MagicMock(wait=MagicMock(return_value=0), poll=MagicMock(return_value=0), stderr=io.BytesIO())

    with patch('gallery.guarded_proxy', return_value=nullcontext('http://127.0.0.1:1')), patch('gallery.subprocess.Popen', side_effect=launch):
        assert download_gallery(download, lambda event: None) == 1
    assert not paths[0].exists()
    assert 'threadsfixture' in threads.read_text()


def test_platform_matches_domain_boundary():
    assert platform_for_url('https://www.x.com/u/status/1') == 'x'
    assert platform_for_url('https://x.com.evil.example/1') is None
    assert platform_for_url('https://notx.com/1') is None


def test_auto_routes_galleries_but_keeps_audio_on_ytdlp():
    assert engine_for_url('https://threads.com/@u/post/1', DownloadOptions()) == 'gallery-dl-rs'
    assert engine_for_url('https://youtube.com/watch?v=1', DownloadOptions()) == 'yt-dlp'
    assert engine_for_url('https://x.com/u/status/1', DownloadOptions(download_type='audio')) == 'yt-dlp'
    assert engine_for_url('https://example.com/gallery', DownloadOptions(media_type='images')) == 'gallery-dl-rs'


def test_explicit_engine_is_not_overridden():
    assert engine_for_url('https://x.com/u/status/1', DownloadOptions(engine='yt-dlp')) == 'yt-dlp'


def test_platform_cookies_override_shared_without_changing_original(tmp_path):
    saved = tmp_path / 'cookies-x.txt'
    saved.write_text('# Netscape HTTP Cookie File\n')
    original = {'cookiefile': '/shared.txt'}
    result = cookie_options('https://x.com/u/status/1', DownloadOptions(), str(tmp_path), original)
    assert result['cookiefile'] == str(saved)
    assert original['cookiefile'] == '/shared.txt'


def test_disable_cookies_overrides_global_configuration(tmp_path):
    result = cookie_options('https://x.com/u/status/1', DownloadOptions(use_cookies=False),
                            str(tmp_path), {'cookiefile': '/shared', 'cookiesfrombrowser': ('firefox',)})
    assert result['cookiefile'] is None
    assert result['cookiesfrombrowser'] is None


@pytest.mark.parametrize('address', ['127.0.0.1', '10.0.0.1', '169.254.169.254', '100.64.0.1', '::1'])
def test_rust_proxy_blocks_internal_destinations(address):
    handler = _Handler.__new__(_Handler)
    handler.server = MagicMock(allow_private=False)
    response = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 443))]
    with patch('gallery_proxy._real_getaddrinfo', return_value=response), patch('gallery_proxy.socket.socket') as create:
        with pytest.raises(OSError):
            handler._connect('cdn.example', 443)
        create.assert_not_called()


def test_rust_proxy_connects_to_validated_address_without_second_resolution():
    handler = _Handler.__new__(_Handler)
    handler.server = MagicMock(allow_private=False)
    response = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))]
    with patch('gallery_proxy._real_getaddrinfo', return_value=response) as resolve, patch('gallery_proxy.socket.socket') as create:
        handler._connect('cdn.example', 443)
        resolve.assert_called_once()
        create.return_value.connect.assert_called_once_with(('8.8.8.8', 443))


def test_adapter_publishes_multiple_files_and_ignores_partials(tmp_path):
    info = SimpleNamespace(url='https://example.com/post/1', custom_name_prefix='',
                           media_type='images', playlist_item_limit=0)
    download = SimpleNamespace(download_dir=str(tmp_path), state_dir=str(tmp_path / '.state'),
                               allow_private=False, info=info, ytdl_opts={'cookiefile': '/saved.txt'})
    events = []

    def launch(command, **kwargs):
        staging = Path(command[command.index('--directory') + 1])
        (staging / 'one.jpg').write_bytes(b'first')
        (staging / 'two.png').write_bytes(b'second')
        (staging / '.tmp-unfinished').write_bytes(b'partial')
        assert command[command.index('--cookies') + 1] == '/saved.txt'
        assert command[-2:] == ['--', info.url]
        assert '--native-config-ignore' in command
        return MagicMock(wait=MagicMock(return_value=0), poll=MagicMock(return_value=0), stderr=io.BytesIO())

    with patch('gallery.guarded_proxy', return_value=nullcontext('http://127.0.0.1:1')), patch('gallery.subprocess.Popen', side_effect=launch):
        assert download_gallery(download, events.append) == 2
    assert len(events) == 2
    assert all(Path(event['gallery_file']).is_file() for event in events)
    assert not list(tmp_path.rglob('.tmp-unfinished'))


def test_adapter_rejects_empty_success(tmp_path):
    info = SimpleNamespace(url='https://example.com/empty', custom_name_prefix='',
                           media_type='all', playlist_item_limit=0)
    download = SimpleNamespace(download_dir=str(tmp_path), state_dir=str(tmp_path / '.state'),
                               allow_private=False, info=info, ytdl_opts={})
    process = MagicMock(wait=MagicMock(return_value=0), poll=MagicMock(return_value=0), stderr=io.BytesIO())
    with patch('gallery.guarded_proxy', return_value=nullcontext('http://127.0.0.1:1')), patch('gallery.subprocess.Popen', return_value=process):
        with pytest.raises(RuntimeError, match='no matching media'):
            download_gallery(download, lambda event: None)


def test_cookie_platform_rejects_path_traversal():
    import main
    from aiohttp import web
    with pytest.raises(web.HTTPBadRequest):
        main._cookie_request_path(SimpleNamespace(query={'platform': '../../credentials'}))


def test_extractor_reason_never_echoes_credentials_or_urls():
    from gallery import safe_extractor_reason
    text = 'Threads post not found or not public https://secret.example/?token=SECRET Cookie: SECRET'
    assert safe_extractor_reason(text) == 'Threads post not found or not public'
    assert 'SECRET' not in safe_extractor_reason('Unknown failure: token=SECRET')


def test_cookie_parser_failure_has_safe_diagnostic():
    from gallery import safe_extractor_reason
    assert safe_extractor_reason('invalid Netscape cookie on line 11 SECRET') == (
        'Cookie file rejected by extractor; check Netscape format')


def test_gallery_failure_preserves_safe_reason(tmp_path):
    info = SimpleNamespace(url='https://example.com/missing', custom_name_prefix='',
                           media_type='all', playlist_item_limit=0)
    download = SimpleNamespace(download_dir=str(tmp_path), state_dir=str(tmp_path / '.state'),
                               allow_private=False, info=info, ytdl_opts={})
    process = MagicMock(wait=MagicMock(return_value=4), poll=MagicMock(return_value=4),
                        stderr=io.BytesIO(b'Threads post not found or not public token=SECRET'))
    with patch('gallery.guarded_proxy', return_value=nullcontext('http://127.0.0.1:1')), patch('gallery.subprocess.Popen', return_value=process):
        with pytest.raises(RuntimeError, match='Threads post not found or not public') as error:
            download_gallery(download, lambda event: None)
    assert 'SECRET' not in str(error.value)


@pytest.mark.parametrize('fields', [
    {'engine': 'shell'}, {'media_type': 'documents'},
    {'engine': 'yt-dlp', 'media_type': 'images'},
    {'engine': 'gallery-dl-rs', 'download_type': 'audio'},
])
def test_invalid_engine_options_rejected(fields):
    import main
    from aiohttp import web
    with pytest.raises(web.HTTPBadRequest):
        main.parse_download_options({'url': 'https://example.com', 'download_type': 'video',
                                     'quality': 'best', 'format': 'any', **fields})
