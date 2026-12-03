"""Download and verify the pinned MET archive for temporary extraction."""
from contextlib import contextmanager
import hashlib
import tempfile
import ssl
from pathlib import Path
import urllib.request


@contextmanager
def downloaded_archive(workspace: Path, manifest: dict, *, progress, cancelled):
    with tempfile.TemporaryDirectory(prefix='.starter-download-', dir=workspace) as directory:
        archive = Path(directory) / manifest['archive']
        download_archive(archive, manifest, progress=progress, cancelled=cancelled)
        yield archive


def download_archive(path: Path, manifest: dict, *, progress, cancelled) -> None:
    import certifi

    url = validated_archive_url(manifest)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.download')
    received = 0
    digest = hashlib.sha256()
    try:
        if cancelled():
            raise InterruptedError('MET example download cancelled.')
        request = urllib.request.Request(url, headers={'User-Agent': 'EIDORA-Desktop'})
        progress(0, 'Downloading MET Example…')
        with urllib.request.urlopen(request, timeout=15, context=ssl.create_default_context(cafile=certifi.where())) as response, temporary.open('wb') as stream:
            while True:
                if cancelled():
                    raise InterruptedError('MET example download cancelled.')
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > manifest['archive_bytes']:
                    raise ValueError('MET example download exceeds its expected size.')
                stream.write(chunk)
                digest.update(chunk)
                progress(int(45 * received / manifest['archive_bytes']),
                         'Downloading MET Example…')
        if cancelled():
            raise InterruptedError('MET example download cancelled.')
        if received != manifest['archive_bytes'] or digest.hexdigest() != manifest['sha256']:
            raise ValueError('The download is incomplete or damaged. Please try again.')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def validated_archive_url(manifest: dict) -> str:
    url = manifest.get('url', '')
    expected = (f"https://github.com/eidora-desktop/EIDORA/releases/download/"
                f"starter-met-v{manifest['version']}/{manifest['archive']}")
    stable = expected.replace('/starter-met-v', '/starter-met-stable-v')
    if url not in {expected, stable}:
        raise ValueError('Unexpected MET example download URL.')
    return url
