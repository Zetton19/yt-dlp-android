"""
yt-dlp runner for yt-dlp-android free (Chaquopy / Python 3.13).

Called from Java via Chaquopy's Java-Python bridge.
This is the free version — no curl_cffi, no browser impersonation.
For TLS fingerprint impersonation (bypassing bot detection), use yt-dlp-android Pro.
"""
import yt_dlp

# ---------------------------------------------------------------------------
# CLI flag → YoutubeDL option mapping
# ---------------------------------------------------------------------------
_FLAG_MAP = {
    '--retries':              ('retries', True),
    '--fragment-retries':     ('fragment_retries', True),
    '--extractor-retries':    ('extractor_retries', True),
    '--socket-timeout':       ('socket_timeout', True),
    '-f':                    ('format',              True),
    '--format':              ('format',              True),
    '-o':                    ('outtmpl',             True),
    '--output':              ('outtmpl',             True),
    '--cookies':             ('cookiefile',           True),
    '--proxy':               ('proxy',               True),
    '--js-runtimes':         ('_js_runtime',          True),
    '--remote-components':   ('_remote_components',    True),
    '--verbose':             ('verbose',              False),
    '--no-warnings':         ('no_warnings',          False),
    '--add-header':          ('_header',              True),
    '--user-agent':          ('_user_agent',          True),
    '--restrict-filenames':  ('restrictfilenames',    False),
    '--newline':             ('newline',              False),
    '--no-playlist':         ('noplaylist',           False),
    '-F':                    ('listformats',          False),
    '-x':                    ('_extract_audio',       False),
    '--extract-audio':       ('_extract_audio',       False),
    '--audio-format':        ('_audio_format',        True),
    '--audio-quality':       ('_audio_quality',       True),
    '--write-sub':           ('writesubtitles',       False),
    '--sub-lang':            ('subtitleslangs',       True),
    '--merge-output-format': ('merge_output_format',  True),
}


def _cli_to_opts(cli_flags):
    """Convert a list of CLI-style flag strings to a YoutubeDL opts dict."""
    opts = {}
    flags = list(cli_flags)
    i = 0
    while i < len(flags):
        flag = flags[i]
        mapping = _FLAG_MAP.get(flag)
        if mapping is None:
            i += 1
            continue
        key, needs_value = mapping
        if not needs_value:
            if key == '_extract_audio':
                opts.setdefault('postprocessors', []).append({
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                })
                opts['extractaudio'] = True
            else:
                opts[key] = True
            i += 1
        else:
            if i + 1 >= len(flags):
                i += 1
                continue
            val = flags[i + 1]
            if key == '_js_runtime':
                runtime, sep, path = val.partition(':')
                if runtime:
                    opts.setdefault('js_runtimes', {})[runtime] = (
                        {'path': path} if sep and path else {}
                    )
            elif key == '_remote_components':
                components = {
                    item.strip() for item in val.split(',') if item.strip()
                }
                opts.setdefault('remote_components', set()).update(components)
            elif key == '_header':
                name, _, value = val.partition(':')
                opts.setdefault('http_headers', {})[name.strip()] = value.strip()
            elif key == '_user_agent':
                opts.setdefault('http_headers', {})['User-Agent'] = val
            elif key == '_audio_format':
                for pp in opts.get('postprocessors', []):
                    if pp.get('key') == 'FFmpegExtractAudio':
                        pp['preferredcodec'] = val
            elif key == '_audio_quality':
                for pp in opts.get('postprocessors', []):
                    if pp.get('key') == 'FFmpegExtractAudio':
                        pp['preferredquality'] = val
            elif key in ('retries', 'fragment_retries', 'extractor_retries'):
                opts[key] = int(val)
            elif key == 'socket_timeout':
                opts[key] = float(val)
            else:
                opts[key] = val
            i += 2
    return opts


# ---------------------------------------------------------------------------
# Public API (called from Java via Chaquopy)
# ---------------------------------------------------------------------------

def execute(url, output_template, cli_flags, progress_callback=None):
    """
    Execute a yt-dlp download.

    Args:
        url: video URL string
        output_template: yt-dlp output path template or None
        cli_flags: Java String[] / list of CLI flag strings (without URL)
        progress_callback: Java DownloadProgressCallback or None

    Returns:
        int exit code (0 = success)
    """
    return _run(url, output_template, cli_flags, progress_callback=progress_callback)


def execute_debug(url, output_template, cli_flags,
                  log_callback=None,
                  progress_callback=None):
    """
    Like execute but forwards ALL yt-dlp log lines to log_callback.
    Use for debugging integration issues.
    """
    opts = _cli_to_opts(cli_flags or [])

    import os
    import subprocess
    import time
    import ssl
    import socket
    import urllib.error

    from yt_dlp.utils import DownloadError

    runtime = opts.get('js_runtimes', {}).get('quickjs', {})
    qjs_path = runtime.get('path') if isinstance(runtime, dict) else None

    original_ld_library_path = os.environ.get('LD_LIBRARY_PATH')

    if qjs_path:
        native_dir = os.path.dirname(qjs_path)
        existing_path = original_ld_library_path or ''

        os.environ['LD_LIBRARY_PATH'] = (
            native_dir
            + (os.pathsep + existing_path if existing_path else '')
        )

    if log_callback is not None:
        log_callback.onLog(
            'DEBUG',
            'ZAVE LD_PRELOAD: ' + repr(os.environ.get('LD_PRELOAD'))
        )
        log_callback.onLog(
            'DEBUG',
            'ZAVE LD_LIBRARY_PATH: '
            + repr(os.environ.get('LD_LIBRARY_PATH'))
        )

        if qjs_path:
            try:
                result = subprocess.run(
                    [qjs_path, '--help'],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=os.environ.copy(),
                    timeout=10,
                )
                log_callback.onLog(
                    'DEBUG',
                    'ZAVE QUICKJS WITH_LIBRARY_PATH exit='
                    + str(result.returncode)
                    + ' output=' + repr(result.stdout[:500])
                )
            except Exception as exc:
                log_callback.onLog(
                    'ERROR',
                    'ZAVE QUICKJS probe failed: ' + repr(exc)
                )

    if output_template:
        opts['outtmpl'] = output_template

    download_errors = []

    class _Logger:
        def debug(self, msg):
            if log_callback is not None:
                log_callback.onLog(
                    'DEBUG' if msg.startswith('[debug]') else 'INFO',
                    msg
                )

        def warning(self, msg):
            if log_callback is not None:
                log_callback.onLog('WARNING', msg)

        def error(self, msg):
            download_errors.append(str(msg))
            if log_callback is not None:
                log_callback.onLog('ERROR', msg)

    opts['logger'] = _Logger()

    if progress_callback is not None:
        def _hook(d):
            if d['status'] == 'downloading':
                try:
                    pct = float(
                        d.get('_percent_str', '0.0%').strip().replace('%', '')
                    )
                    eta = int(d.get('eta') or 0)
                    line = d.get('_default_template', '')
                    progress_callback.onProgressUpdate(pct, eta, line)
                except Exception:
                    pass
        opts['progress_hooks'] = [_hook]

    try:
        for attempt in range(3):
            download_errors.clear()

            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    result = ydl.download([url])

                error_text = '\\n'.join(download_errors).lower()

                tls_markers = (
                    "ssl:",
                    "sslerror",
                    "tls",
                    "unexpected eof",
                    "eof occurred in violation of protocol",
                )

                returned_tls_error = (
                    result != 0
                    and "unable to download webpage" in error_text
                    and any(marker in error_text for marker in tls_markers)
                )

                if not returned_tls_error:
                    return result

                if attempt == 2:
                    return result

            except Exception as exc:
                current = exc
                direct_network_error = False

                while current is not None:
                    if isinstance(current, urllib.error.HTTPError):
                        break

                    if isinstance(current, (
                        ssl.SSLError,
                        socket.timeout,
                        TimeoutError,
                        ConnectionError,
                        urllib.error.URLError,
                    )):
                        direct_network_error = True
                        break

                    current = current.__cause__ or current.__context__

                error_text = str(exc).lower()

                tls_markers = (
                    "ssl:",
                    "sslerror",
                    "tls",
                    "unexpected eof",
                    "eof occurred in violation of protocol",
                )

                has_http_error = False
                current = exc

                while current is not None:
                    if isinstance(current, urllib.error.HTTPError):
                        has_http_error = True
                        break
                    current = current.__cause__ or current.__context__

                wrapped_tls_webpage_error = (
                    isinstance(exc, DownloadError)
                    and not has_http_error
                    and "unable to download webpage" in error_text
                    and any(marker in error_text for marker in tls_markers)
                )

                temporary_network_error = (
                    direct_network_error or wrapped_tls_webpage_error
                )

                if not temporary_network_error or attempt == 2:
                    raise

            delay = 2 * (attempt + 1)

            if log_callback is not None:
                log_callback.onLog(
                    "WARNING",
                    "Gangguan koneksi SSL/TLS sementara. Mencoba ulang "
                    + str(attempt + 1)
                    + "/2 dalam "
                    + str(delay)
                    + " detik."
                )

            time.sleep(delay)
    finally:
        if qjs_path:
            if original_ld_library_path is None:
                os.environ.pop('LD_LIBRARY_PATH', None)
            else:
                os.environ['LD_LIBRARY_PATH'] = original_ld_library_path


# ---------------------------------------------------------------------------
# Internal implementation
# ---------------------------------------------------------------------------

def _run(url, output_template, cli_flags, progress_callback):
    opts = _cli_to_opts(cli_flags or [])

    if output_template:
        opts['outtmpl'] = output_template

    if progress_callback is not None:
        def _hook(d):
            if d['status'] == 'downloading':
                try:
                    pct = float(
                        d.get('_percent_str', '0.0%').strip().replace('%', '')
                    )
                    eta = int(d.get('eta') or 0)
                    line = d.get('_default_template', '')
                    progress_callback.onProgressUpdate(pct, eta, line)
                except Exception:
                    pass
        opts['progress_hooks'] = [_hook]

    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.download([url])


# ---------------------------------------------------------------------------
# ZAVE: Dynamic format inspection
# ---------------------------------------------------------------------------

def inspect_formats(url, cli_flags=None):
    """
    Inspect available formats without downloading.
    Returns JSON containing actual video/audio format information.
    """
    import json
    import os
    import time
    import ssl
    import socket
    import urllib.error

    from yt_dlp.utils import DownloadError

    opts = _cli_to_opts(cli_flags or [])
    opts['quiet'] = True
    opts['no_warnings'] = True
    opts['skip_download'] = True

    runtime = opts.get('js_runtimes', {}).get('quickjs', {})
    qjs_path = runtime.get('path') if isinstance(runtime, dict) else None
    original_ld_library_path = os.environ.get('LD_LIBRARY_PATH')

    if qjs_path:
        native_dir = os.path.dirname(qjs_path)
        existing_path = original_ld_library_path or ''
        os.environ['LD_LIBRARY_PATH'] = (
            native_dir
            + (os.pathsep + existing_path if existing_path else '')
        )

    try:
        info = None

        for attempt in range(3):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                break

            except Exception as exc:
                current = exc
                direct_network_error = False

                while current is not None:
                    if isinstance(current, urllib.error.HTTPError):
                        break

                    if isinstance(current, (
                        ssl.SSLError,
                        socket.timeout,
                        TimeoutError,
                        ConnectionError,
                        urllib.error.URLError,
                    )):
                        direct_network_error = True
                        break

                    current = current.__cause__ or current.__context__

                error_text = str(exc).lower()

                tls_markers = (
                    "ssl:",
                    "sslerror",
                    "tls",
                    "unexpected eof",
                    "eof occurred in violation of protocol",
                )

                has_http_error = False
                current = exc

                while current is not None:
                    if isinstance(current, urllib.error.HTTPError):
                        has_http_error = True
                        break
                    current = current.__cause__ or current.__context__

                wrapped_tls_webpage_error = (
                    isinstance(exc, DownloadError)
                    and not has_http_error
                    and "unable to download webpage" in error_text
                    and any(marker in error_text for marker in tls_markers)
                )

                temporary_network_error = (
                    direct_network_error or wrapped_tls_webpage_error
                )

                if not temporary_network_error or attempt == 2:
                    raise

                delay = 2 * (attempt + 1)
                time.sleep(delay)

        if not info:
            raise Exception('Informasi video tidak ditemukan.')

        formats = []

        for item in info.get('formats') or []:
            if not isinstance(item, dict):
                continue

            video_codec = item.get('vcodec') or 'none'
            audio_codec = item.get('acodec') or 'none'

            formats.append({
                'format_id': str(item.get('format_id') or ''),
                'height': item.get('height'),
                'width': item.get('width'),
                'ext': str(item.get('ext') or ''),
                'vcodec': str(video_codec),
                'acodec': str(audio_codec),
                'fps': item.get('fps'),
                'filesize': (
                    item.get('filesize')
                    or item.get('filesize_approx')
                ),
                'format_note': str(item.get('format_note') or ''),
                'has_video': video_codec != 'none',
                'has_audio': audio_codec != 'none',
            })

        formats.sort(
            key=lambda item: (
                item['height'] or 0,
                item['fps'] or 0,
                item['width'] or 0
            )
        )

        resolutions = sorted({
            item['height']
            for item in formats
            if item['has_video'] and item['height']
        })

        result = {
            'success': True,
            'title': str(info.get('title') or ''),
            'duration': info.get('duration'),
            'resolutions': resolutions,
            'formats': formats,
        }

        return json.dumps(result, ensure_ascii=False)

    finally:
        if qjs_path:
            if original_ld_library_path is None:
                os.environ.pop('LD_LIBRARY_PATH', None)
            else:
                os.environ['LD_LIBRARY_PATH'] = original_ld_library_path
