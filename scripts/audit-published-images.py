#!/usr/bin/env python3
"""Reaudit exact image digests from a published Release's machine-readable inventories."""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib


# Confirmed source/Go SDK-only release; do not infer this from a missing asset.
# https://github.com/mapseekai/geoledger/releases/tag/v0.4.1
SOURCE_ONLY_RELEASES = {
    ('mapseekai/geoledger', 'v0.4.1'): '265070f68d005a67047f5eb6bfcc9cdb83a66d8d',
}


def resolve_release_sha(repository: str, tag: str) -> str:
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?', tag):
        raise ValueError('invalid release tag')
    source_sha = subprocess.check_output(['gh', 'api', f'repos/{repository}/commits/{tag}', '--jq', '.sha'], text=True, timeout=60).strip()
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha):
        raise ValueError('release tag did not resolve to an immutable source SHA')
    return source_sha


def is_source_only_release(repository: str, tag: str, source_sha: str) -> bool:
    expected = SOURCE_ONLY_RELEASES.get((repository, tag))
    if expected is None:
        return False
    if source_sha != expected:
        raise ValueError('source-only release tag differs from recorded source SHA')
    release = json.loads(subprocess.check_output([
        'gh', 'release', 'view', tag, '--repo', repository, '--json', 'tagName,isDraft,assets',
    ], text=True, timeout=60))
    if release.get('tagName') != tag or release.get('isDraft') is not False or not isinstance(release.get('assets'), list):
        raise ValueError('could not verify published source-only release')
    # GitHub's generated source archives are not uploaded Release assets.
    # Any uploaded asset is unexpected; the normal inventory gate must run.
    return not release['assets']


def select_release(repository: str, requested_tag: str):
    if requested_tag:
        tags = [requested_tag]
    else:
        releases = json.loads(subprocess.check_output([
            'gh', 'release', 'list', '--repo', repository, '--exclude-drafts',
            '--limit', '100', '--json', 'tagName',
        ], text=True, timeout=60))
        tags = [release['tagName'] for release in releases]
    skipped = []
    for tag in tags:
        source_sha = resolve_release_sha(repository, tag)
        if not is_source_only_release(repository, tag, source_sha):
            return tag, source_sha, skipped
        skipped.append({'tag': tag, 'source_sha': source_sha, 'status': 'not_applicable',
                        'reason': 'confirmed source/Go SDK-only release; no image distributed'})
        print(f'NOT APPLICABLE {tag}: source/Go SDK-only release')
    return None, None, skipped


def download_cargo_lock(repository: str, source_sha: str, destination: Path) -> None:
    """Read data at the release commit; keep executing the current gate policy."""
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha):
        raise ValueError('Cargo.lock baseline requires an immutable source SHA')
    content = subprocess.check_output([
        'gh', 'api', f'repos/{repository}/contents/Cargo.lock?ref={source_sha}',
        '--header', 'Accept: application/vnd.github.raw+json',
    ], timeout=60)
    lock = tomllib.loads(content.decode('utf-8'))
    if not lock.get('package'):
        raise ValueError('release Cargo.lock package inventory is empty')
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)


def validate_inventories(records, source_sha=None):
    if len(records) != 1 or {r.get('kind') for r in records} != {'combined'}:
        raise ValueError('release requires the combined image inventory')
    shas = {r.get('source_sha') for r in records}
    if len(shas) != 1 or not all(re.fullmatch(r'[0-9a-f]{40}', value or '') for value in shas):
        raise ValueError('image inventories must share one immutable source SHA')
    if source_sha and shas != {source_sha}:
        raise ValueError('image source differs from release source')
    for record in records:
        if not re.fullmatch(r'(ghcr\.io|docker\.io)/[a-z0-9_.\-/]+@sha256:[0-9a-f]{64}', record.get('image', '')):
            raise ValueError('inventory must identify an immutable registry digest')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--tag', default='')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        raise ValueError('invalid repository')
    args.output.mkdir(parents=True, exist_ok=True)
    status_file = args.output / 'audit-status.json'
    status_file.write_text(json.dumps({'requested_tag': args.tag or None, 'status': 'incomplete',
                                      'reason': 'release selection has not completed'}, indent=2) + '\n')
    tag, source_sha, skipped = select_release(args.repository, args.tag)
    if tag is None:
        if args.tag and skipped:
            status_file.write_text(json.dumps(skipped[0], indent=2) + '\n')
            return
        status_file.write_text(json.dumps({'status': 'incomplete', 'skipped_releases': skipped,
                                          'reason': 'no image-bearing release selected; nothing was audited'}, indent=2) + '\n')
        raise ValueError('no image-bearing release selected; nothing was audited')
    status_file.write_text(json.dumps({'tag': tag, 'source_sha': source_sha, 'skipped_releases': skipped,
                                      'status': 'incomplete', 'reason': 'inventory download or scan has not completed'}, indent=2) + '\n')
    spec = importlib.util.spec_from_file_location('image_gate', Path(__file__).with_name('image-gate.py'))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    with tempfile.TemporaryDirectory(prefix='geoledger-published-audit-') as temporary:
        root = Path(temporary)
        manifests = root / 'inventories'; manifests.mkdir()
        subprocess.run(['gh', 'release', 'download', tag, '--repo', args.repository, '--pattern', '*-images.json', '--dir', str(manifests)], check=True, timeout=90)
        files = sorted(manifests.glob('*-images.json'))
        records = [json.loads(p.read_text()) for p in files]
        validate_inventories(records, source_sha)
        cargo_lock = args.output / 'source' / 'Cargo.lock'
        download_cargo_lock(args.repository, source_sha, cargo_lock)
        status = {'tag': tag, 'source_sha': source_sha, 'cargo_lock': 'source/Cargo.lock',
                  'cargo_lock_sha256': gate.digest_file(cargo_lock), 'images': records, 'skipped_releases': skipped,
                  'status': 'incomplete', 'reason': 'image scan has not completed'}
        status_file.write_text(json.dumps(status, indent=2) + '\n')
        failures = []
        for record in records:
            image = record['image']
            if not re.fullmatch(r'(ghcr\.io|docker\.io)/[a-z0-9_.\-/]+@sha256:[0-9a-f]{64}', image):
                raise ValueError('release inventory does not identify an immutable image')
            kind = record['kind']
            layout = root / kind
            try:
                subprocess.run(['skopeo', 'copy', '--all', '--preserve-digests', 'docker://' + image, 'oci:' + str(layout)], check=True, timeout=600)
                digest, _ = gate.inventory(layout)
                if digest != image.rsplit('@', 1)[1]:
                    raise ValueError('pulled image digest differs from release inventory')
                gate.scan(layout, args.output / kind, kind, gate.DEFAULT_PLATFORMS, record['source_sha'], cargo_lock=cargo_lock)
                gate.verify(layout, args.output / kind, record['source_sha'], kind, cargo_lock=cargo_lock)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                failures.append(f'{kind}: {error}')
        if failures:
            status.update(status='failed', reason='; '.join(failures))
            status_file.write_text(json.dumps(status, indent=2) + '\n')
            raise RuntimeError('; '.join(failures))
    status.update(status='passed')
    status.pop('reason')
    status_file.write_text(json.dumps(status, indent=2) + '\n')
    print(f'PASS published {tag}: combined image digest and both architectures audited')


if __name__ == '__main__':
    main()
