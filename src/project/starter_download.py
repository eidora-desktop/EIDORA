"""Download and verify the pinned MET archive for temporary extraction."""
from contextlib import contextmanager
import hashlib
import json
import re
import tempfile
import ssl
from pathlib import Path
import urllib.request


RELEASES_URL = 'https://api.github.com/repos/eidora-desktop/EIDORA/releases'
ASSET_ROOT = 'https://github.com/eidora-desktop/EIDORA/releases/download'


def _release_json(url, cancelled):
    import certifi

    if cancelled():
        raise InterruptedError('MET example download cancelled.')
    request = urllib.request.Request(url, headers={
        'User-Agent': 'EIDORA-Desktop', 'Accept': 'application/json',
        'Cache-Control': 'no-cache',
    })
    with urllib.request.urlopen(request, timeout=15,
            context=ssl.create_default_context(cafile=certifi.where())) as response:
        payload = response.read(8 * 1024 * 1024 + 1)
    if cancelled():
        raise InterruptedError('MET example download cancelled.')
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError('MET example release information is too large.')
    return json.loads(payload)


def latest_starter_manifest(*, cancelled=lambda: False):
    """Resolve the newest published stable collection, independently of app releases."""
    from project.starter_collection import validate_manifest

    latest = None
    page = 1
    while True:
        releases = _release_json(f'{RELEASES_URL}?per_page=100&page={page}', cancelled)
        if not isinstance(releases, list):
            raise ValueError('Invalid MET example release list.')
        for release in releases:
            if not isinstance(release, dict):
                raise ValueError('Invalid MET example release entry.')
            match = re.fullmatch(r'starter-met-stable-v([1-9][0-9]*)', str(release.get('tag_name', '')))
            if match and not release.get('draft') and not release.get('prerelease'):
                version = int(match[1])
                if latest is None or version > latest[0]:
                    latest = (version, release)
        if len(releases) < 100:
            break
        page += 1
    if latest is None:
        raise ValueError('No published stable MET example is available on GitHub.')
    version, release = latest
    tag = release['tag_name']
    assets = release.get('assets', [])
    if not isinstance(assets, list) or not all(isinstance(asset, dict) for asset in assets):
        raise ValueError('Invalid MET example release assets.')
    manifest_assets = [asset for asset in assets if asset.get('name') == 'starter-collection.json']
    if len(manifest_assets) != 1:
        raise ValueError(f'The latest MET example ({tag}) has no unique release manifest.')
    manifest = validate_manifest(_release_json(f'{ASSET_ROOT}/{tag}/starter-collection.json', cancelled))
    archive = f'MET_Example-stable-v{version}.zip'
    if (manifest['version'] != version or manifest['archive'] != archive
            or manifest.get('url') != f'{ASSET_ROOT}/{tag}/{archive}'):
        raise ValueError('The latest MET example manifest does not match its release.')
    archive_assets = [asset for asset in assets if asset.get('name') == archive]
    if len(archive_assets) != 1 or archive_assets[0].get('size') != manifest['archive_bytes']:
        raise ValueError('The latest MET example archive is missing or has an unexpected size.')
    digest = archive_assets[0].get('digest')
    if digest and digest != 'sha256:' + manifest['sha256']:
        raise ValueError('The latest MET example manifest checksum does not match its release.')
    return manifest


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
