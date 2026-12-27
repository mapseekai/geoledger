#!/usr/bin/env python3
"""Resume immutable SDK/Release publication; an existing mismatched artifact fails closed."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import urllib.error
from urllib.parse import urlsplit
import urllib.request
import zipfile


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def gh(path):
    result = subprocess.run(['gh', 'api', path], text=True, capture_output=True)
    if result.returncode:
        if '(HTTP 404)' in result.stderr:
            return None
        raise RuntimeError(f'GitHub request failed: {path}')
    data = json.loads(result.stdout)
    if data is None:
        raise ValueError(f'Unexpected null response from GitHub: {path}')
    return data


def fetch(url, optional=False):
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(100 * 1024 * 1024 + 1)
            if len(data) > 100 * 1024 * 1024:
                raise ValueError('SDK artifact exceeds 100 MiB')
            return data
    except urllib.error.HTTPError as error:
        if optional and error.code == 404:
            return None
        raise


def contents(data, wheel=False):
    # Compare payloads and permissions; rebuilt archives may differ only in timestamps/compression.
    result = {}
    if wheel:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [(entry.filename, archive.read(entry), entry.external_attr >> 16) for entry in archive.infolist() if not entry.is_dir()]
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            entries = []
            for entry in archive:
                if entry.isdir():
                    continue
                if not entry.isfile():
                    raise ValueError('SDK archive contains a non-file entry')
                entries.append((entry.name, archive.extractfile(entry).read(), entry.mode))
    for name, data, mode in entries:
        if name in result:
            raise ValueError('duplicate archive entry')
        result[name] = (hashlib.sha256(data).hexdigest(), mode)
    if not result:
        raise ValueError('empty SDK archive')
    return result


def same_archive(path, data):
    if contents(path.read_bytes(), path.suffix == '.whl') != contents(data, path.suffix == '.whl'):
        raise ValueError(f'published package differs: {path.name}')


def npm(path, version):
    body = fetch('https://registry.npmjs.org/@geoledger%2fclient/' + version, optional=True)
    if body is not None:
        metadata = json.loads(body)
        same_archive(path, fetch(metadata['dist']['tarball']))
        print('Verified existing npm package')
    else:
        subprocess.run(['npm', 'publish', str(path), '--provenance', '--access', 'public', '--tag', 'next' if '-' in version else 'latest'], check=True)


def pypi_files(body):
    metadata = json.loads(body)
    if not isinstance(metadata, dict) or not isinstance(metadata.get('urls'), list):
        raise ValueError('expected a list of PyPI files')
    published = {}
    for entry in metadata['urls']:
        if not isinstance(entry, dict):
            raise ValueError('expected a PyPI file entry')
        filename = entry.get('filename')
        if not isinstance(filename, str) or not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9_.+!-]*\.[A-Za-z0-9]+', filename
        ):
            raise ValueError('expected a PyPI filename')
        if filename in published:
            raise ValueError('duplicate PyPI filename')
        url = entry.get('url')
        if not isinstance(url, str) or re.search(r'[\s\x00-\x1f\x7f]', url):
            raise ValueError('expected an HTTPS PyPI artifact URL')
        target = urlsplit(url)
        if target.scheme != 'https' or not target.hostname or target.port == 0:
            raise ValueError('expected an HTTPS PyPI artifact URL')
        digests = entry.get('digests')
        sha256 = digests.get('sha256') if isinstance(digests, dict) else None
        if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', sha256):
            raise ValueError('expected a PyPI artifact SHA-256 digest')
        published[filename] = (url, sha256.lower())
    return published


def pypi(directory, version):
    files = sorted(directory.iterdir())
    if not files or any(p.suffix != '.whl' and not p.name.endswith('.tar.gz') for p in files):
        raise ValueError('expected Python wheel and source archive')
    body = fetch('https://pypi.org/pypi/geoledger-client/' + version + '/json', optional=True)
    published = pypi_files(body) if body is not None else {}
    for path in files:
        if entry := published.get(path.name):
            url, sha256 = entry
            data = fetch(url)
            if hashlib.sha256(data).hexdigest() != sha256:
                raise ValueError('PyPI artifact digest mismatch')
            same_archive(path, data)
            path.unlink()
    pending = any(directory.iterdir())
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write(f'pending={str(pending).lower()}\n')


def tag_sha(repo, tag):
    ref = gh(f'repos/{repo}/git/ref/tags/{tag}')
    if ref is None:
        return None
    if ref['ref'] != 'refs/tags/' + tag:
        raise ValueError('unexpected tag reference')
    obj = ref['object']
    for _ in range(8):
        sha = obj['sha']
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{40}', sha):
            raise ValueError('invalid tag object SHA')
        if obj['type'] == 'commit':
            return sha
        if obj['type'] != 'tag':
            break
        obj = gh(f'repos/{repo}/git/tags/{sha}')['object']
    raise ValueError('tag does not resolve to a commit')


def check_go_tag(repo, tag, sha):
    actual = tag_sha(repo, 'sdk/go/' + tag)
    if actual is not None and actual != sha:
        raise ValueError('existing Go tag points to a different commit')
    return actual


def go(repo, tag, sha):
    if check_go_tag(repo, tag, sha) is None:
        run('gh', 'api', f'repos/{repo}/git/refs', '-f', 'ref=refs/tags/sdk/go/' + tag, '-f', 'sha=' + sha)


def find_release(repo, tag):
    # The tag endpoint excludes drafts; list releases with the authenticated token.
    page = 1
    while True:
        records = gh(f'repos/{repo}/releases?per_page=100&page={page}')
        if records is None:
            raise RuntimeError('release listing is unavailable')
        for record in records:
            if record['tag_name'] == tag:
                return record
        if len(records) < 100:
            return None
        page += 1


def release(repo, tag, sha, directory):
    files = sorted(directory.iterdir())
    if not files or not all(path.is_file() for path in files):
        raise ValueError('release assets must be nonempty files')
    if tag_sha(repo, tag) != sha:
        raise ValueError('release tag differs from candidate commit')
    existing = find_release(repo, tag)
    if existing is None:
        # Use the returned ID: the release listing may still omit this new draft.
        existing = json.loads(run('gh', 'api', f'repos/{repo}/releases', '--method', 'POST',
                                  '-f', 'tag_name=' + tag, '-f', 'name=GeoLedger ' + tag[1:],
                                  '-F', 'draft=true', '-F', 'prerelease=' + str('-' in tag).lower(),
                                  '-F', 'body=@notes.md'))
        if existing['tag_name'] != tag or not existing['draft'] or existing['prerelease'] != ('-' in tag):
            raise ValueError('created release identity differs')
    assets = gh(f'repos/{repo}/releases/{existing["id"]}/assets?per_page=100')
    if len(assets) == 100:
        raise ValueError('unexpected release asset count')
    assets = {asset['name']: asset for asset in assets}
    for path in files:
        if asset := assets.get(path.name):
            data = subprocess.check_output(['gh', 'api', f'repos/{repo}/releases/assets/{asset["id"]}', '-H', 'Accept: application/octet-stream'])
            if hashlib.sha256(data).digest() != hashlib.sha256(path.read_bytes()).digest():
                raise ValueError(f'existing release asset differs: {path.name}')
        elif existing['draft']:
            run('gh', 'release', 'upload', tag, str(path), '--repo', repo)
        else:
            raise ValueError('published release is incomplete')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=['release', 'check-go', 'go', 'npm', 'pypi'])
    parser.add_argument('--path', type=Path)
    args = parser.parse_args()
    tag = os.environ['GITHUB_REF_NAME']
    if args.kind == 'npm':
        npm(args.path, tag[1:])
    elif args.kind == 'pypi':
        version = tag[1:].replace('-alpha.', 'a').replace('-beta.', 'b').replace('-rc.', 'rc')
        pypi(args.path, version)
    elif args.kind == 'check-go':
        check_go_tag(os.environ['GITHUB_REPOSITORY'], tag, os.environ['GITHUB_SHA'])
    elif args.kind == 'go':
        go(os.environ['GITHUB_REPOSITORY'], tag, os.environ['GITHUB_SHA'])
    else:
        release(os.environ['GITHUB_REPOSITORY'], tag, os.environ['GITHUB_SHA'], args.path)


if __name__ == '__main__':
    main()
