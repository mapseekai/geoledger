"""Offline failure injection for release gates. No registry writes or scanners are executed."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import tempfile
import textwrap
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load('gate', 'image-gate.py')
merger = load('merger', 'merge-oci.py')
policy = load('policy', 'check-release-policy.py')
installer = load('installer', 'install-spatialite.py')
SHA = 'a' * 40


def fixture(directory, platforms=('amd64', 'arm64'), attestation=None):
    directory.mkdir()
    blobs = directory / 'blobs/sha256'
    blobs.mkdir(parents=True)
    def blob(value, media):
        data = json.dumps(value).encode()
        digest = hashlib.sha256(data).hexdigest()
        (blobs / digest).write_bytes(data)
        return {'digest': 'sha256:' + digest, 'size': len(data), 'mediaType': media}
    manifests = []
    for arch in platforms:
        config = blob({'os': 'linux', 'architecture': arch, 'config': {'Labels': {'org.opencontainers.image.revision': SHA}}}, 'application/vnd.oci.image.config.v1+json')
        manifests.append(blob({'schemaVersion': 2, 'config': config, 'layers': []}, 'application/vnd.oci.image.manifest.v1+json'))
    if attestation is not None:
        value = copy.deepcopy(attestation)
        value['config'] = blob(value['config'], value.pop('config_media'))
        value['layers'] = [blob({}, media) for media in value['layers']]
        platform = value.pop('platform')
        descriptor = blob(value, 'application/vnd.oci.image.manifest.v1+json')
        descriptor.update(platform=platform, annotations={'vnd.docker.reference.type': 'attestation-manifest'})
        manifests.append(descriptor)
    index = blob({'schemaVersion': 2, 'manifests': manifests}, 'application/vnd.oci.image.index.v1+json')
    (directory / 'index.json').write_text(json.dumps({'schemaVersion': 2, 'manifests': [index]}))
    (directory / 'oci-layout').write_text('{"imageLayoutVersion":"1.0.0"}')


def report():
    return {'SchemaVersion': 2, 'Metadata': {'OS': {'Family': 'debian'}},
            'Results': [{'Class': 'os-pkgs', 'Packages': [{'Name': 'libssl3'}, {'Name': 'libsqlite3-mod-spatialite'}], 'Vulnerabilities': []},
                        {'Class': 'lang-pkgs', 'Type': 'cargo', 'Packages': [{'Name': p['name'], 'Version': p['version']} for p in tomllib.loads((ROOT / 'Cargo.lock').read_text())['package']]}]}


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.inputs = [self.root / arch for arch in ('amd64', 'arm64')]
        for layout in self.inputs:
            fixture(layout, (layout.name,), attestation={
                'schemaVersion': 2, 'config': {'os': 'unknown', 'architecture': 'unknown'},
                'config_media': 'application/vnd.oci.image.config.v1+json',
                'platform': {'os': 'unknown', 'architecture': 'unknown'},
                'layers': ['application/vnd.in-toto+json']})
        self.output = self.root / 'merged'

    def test_preserves_manifests_attestations_and_every_blob(self):
        expected = {}
        for layout in self.inputs:
            expected.update(gate.inventory(layout)[1])
        merger.merge(self.inputs, self.output, SHA)
        root, actual = gate.inventory(self.output)
        self.assertEqual(actual, expected)
        document = json.loads((self.output / 'blobs/sha256' / root[7:]).read_text())
        self.assertEqual(len(document['manifests']), 4)
        for layout in self.inputs:
            for blob in (layout / 'blobs/sha256').iterdir():
                self.assertEqual(blob.read_bytes(), (self.output / 'blobs/sha256' / blob.name).read_bytes())
        self.assertFalse((self.output / 'gate.json').exists())

    def test_missing_or_duplicate_architecture_rejected(self):
        for inputs in (self.inputs[:1], [self.inputs[0], self.inputs[0]]):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                merger.merge(inputs, self.output, SHA)

    def test_wrong_source_rejected(self):
        with self.assertRaises(ValueError):
            merger.merge(self.inputs, self.output, 'b' * 40)

    def test_corrupt_blob_rejected(self):
        root, _ = gate.inventory(self.inputs[0])
        (self.inputs[0] / 'blobs/sha256' / root[7:]).write_text('{}')
        with self.assertRaises(ValueError):
            merger.merge(self.inputs, self.output, SHA)

    def test_existing_output_rejected(self):
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            merger.merge(self.inputs, self.output, SHA)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.layout = self.root / 'layout'
        self.output = self.root / 'reports'
        fixture(self.layout)
    def scan(self, response=None, cargo_lock=None):
        def scanner(command, **kwargs):
            self.assertIn('--ignorefile', command)
            self.assertIn('--list-all-pkgs', command)
            value = copy.deepcopy(response or report())
            os_name, arch = command[command.index('--platform') + 1].split('/')
            value.setdefault('Metadata', {})['ImageConfig'] = {'os': os_name, 'architecture': arch}
            layout = Path(command[command.index('--input') + 1])
            descriptor = json.loads((layout / 'index.json').read_text())['manifests'][0]
            manifest = json.loads((layout / 'blobs/sha256' / descriptor['digest'][7:]).read_text())
            value['Metadata']['ImageID'] = manifest['config']['digest']
            Path(command[command.index('--output') + 1]).write_text(json.dumps(value))
            return subprocess.CompletedProcess(command, 0)
        version = json.loads((ROOT / '.security/trivy.lock.json').read_text())['version']
        with patch.object(gate.subprocess, 'check_output', return_value=f'Version: {version}'), patch.object(gate.subprocess, 'run', side_effect=scanner), patch('builtins.print'):
            return gate.scan(self.layout, self.output, 'server', gate.DEFAULT_PLATFORMS, SHA, cargo_lock=cargo_lock)

    def test_release_baseline_is_used_for_both_scans_and_receipt_verification(self):
        baseline = self.root / 'release-Cargo.lock'
        baseline.write_text('[[package]]\nname = "historical-dependency"\nversion = "1.0.0"\n')
        value = report()
        value['Results'][1]['Packages'] = [{'Name': 'historical-dependency', 'Version': '1.0.0'}]
        receipt = self.scan(value, baseline)
        self.assertEqual(receipt['cargo_lock_sha256'], gate.digest_file(baseline))
        self.assertEqual(set(receipt['platforms']), gate.DEFAULT_PLATFORMS)
        gate.verify(self.layout, self.output, SHA, cargo_lock=baseline)
        with self.assertRaisesRegex(ValueError, 'baseline'):
            gate.verify(self.layout, self.output, SHA)
        baseline.write_text(baseline.read_text().replace('1.0.0', '1.0.1'))
        with self.assertRaisesRegex(ValueError, 'baseline'):
            gate.verify(self.layout, self.output, SHA, cargo_lock=baseline)

    def test_release_baseline_does_not_relax_missing_dependencies_or_vulnerabilities(self):
        baseline = self.root / 'release-Cargo.lock'
        baseline.write_text('[[package]]\nname = "historical-dependency"\nversion = "1.0.0"\n')
        with self.assertRaisesRegex(ValueError, 'historical-dependency@1.0.0'):
            self.scan(cargo_lock=baseline)
        self.assertFalse((self.output / 'gate.json').exists())
        value = report()
        value['Results'][1]['Packages'] = [{'Name': 'historical-dependency', 'Version': '1.0.0'}]
        value['Results'][1]['Vulnerabilities'] = [{'VulnerabilityID': 'TEST-RELEASE', 'PkgName': 'historical-dependency', 'Severity': 'CRITICAL'}]
        with self.assertRaisesRegex(ValueError, 'blocking HIGH/CRITICAL'):
            self.scan(value, baseline)
        self.assertFalse((self.output / 'gate.json').exists())
    def test_two_architectures_and_same_digest_can_pass(self):
        self.scan()
        result = gate.verify(self.layout, self.output, SHA)
        self.assertEqual(set(result['platforms']), gate.DEFAULT_PLATFORMS)

    @unittest.skipUnless(all(shutil.which(cmd) for cmd in ('bash', 'jq', 'sha256sum')), 'requires runner shell tools')
    def test_read_only_and_prepublish_checks_bind_the_same_receipt(self):
        value = report()
        value['Results'].append({'Class': 'lang-pkgs', 'Type': 'node-pkg', 'Packages': [{'Name': 'next'}]})
        receipt = self.scan(value)
        receipt['kind'] = 'combined'
        path = self.output / 'gate.json'
        path.write_text(json.dumps(receipt))
        checked = self.root / 'checked'
        checked.mkdir()
        self.layout.rename(checked / 'layout')
        self.output.rename(checked / 'reports')
        path = checked / 'reports/gate.json'
        env = dict(os.environ, RUNNER_TEMP=str(self.root), SOURCE_SHA=SHA,
                   EXPECTED_ROOT=receipt['root'], EXPECTED_RECEIPT=gate.digest_file(path))
        for workflow, job in [('verify-image-receipt', 'verify'), ('secure-images', 'publish')]:
            text = (ROOT / '.github/workflows' / (workflow + '.yml')).read_text()
            steps = re.split(r'^      - ', policy.jobs(text)[job], flags=re.M)
            step, = [s for s in steps if 'scripts/image-gate.py verify' in s]
            script = textwrap.dedent(step.split('run: |\n')[1])

            def check(**overrides):
                return subprocess.run(['bash', '-eo', 'pipefail', '-c', script], cwd=ROOT,
                                      env={**env, **overrides}, capture_output=True, text=True)

            with self.subTest(workflow=workflow):
                result = check()
                self.assertEqual(result.returncode, 0, result.stderr)
                wrong = 'sha256:' + '0' * 64
                for key in ('EXPECTED_ROOT', 'EXPECTED_RECEIPT'):
                    self.assertNotEqual(check(**{key: wrong}).returncode, 0)
                    self.assertNotEqual(check(**{key: ''}).returncode, 0)
                self.assertNotEqual(check(SOURCE_SHA='b' * 40).returncode, 0)
                original = path.read_bytes()
                path.write_bytes(original + b'\n')
                self.assertNotEqual(check().returncode, 0)
                path.unlink()
                self.assertNotEqual(check().returncode, 0)
                path.write_bytes(original)

    def test_attestation_formats_and_masquerading_images(self):
        artifact = {'config': {}, 'config_media': 'application/vnd.oci.empty.v1+json',
                    'artifactType': 'application/vnd.docker.attestation.manifest.v1+json',
                    'platform': {'os': 'unknown', 'architecture': 'unknown'},
                    'layers': ['application/vnd.in-toto+json']}
        compatible = dict(artifact, config={'os': 'unknown', 'architecture': 'unknown'},
                          config_media='application/vnd.oci.image.config.v1+json')
        cases = [(artifact, True), (compatible, True),
                 (dict(artifact, config={'os': 'linux', 'architecture': 'amd64'}), False),
                 (dict(artifact, config_media='application/vnd.oci.image.config.v1+json'), False),
                 (dict(artifact, artifactType='unrelated'), False),
                 (dict(artifact, platform={'os': 'linux', 'architecture': 'amd64'}), False),
                 (dict(artifact, layers=['application/vnd.oci.image.layer.v1.tar+gzip']), False),
                 (dict(artifact, layers=[]), False)]
        for number, (value, valid) in enumerate(cases):
            with self.subTest(case=number):
                self.layout = self.root / f'attestation-{number}'
                fixture(self.layout, attestation=value)
                if valid:
                    self.scan()
                    self.assertEqual(set(gate.verify(self.layout, self.output, SHA)['platforms']), gate.DEFAULT_PLATFORMS)
                else:
                    with self.assertRaises(ValueError):
                        gate.inventory(self.layout)

    def test_high_unfixed_vulnerability_blocks_gate_and_publish(self):
        r = report()
        r['Results'][0]['Vulnerabilities'] = [{'VulnerabilityID': 'TEST-HIGH', 'PkgName': 'native', 'Severity': 'HIGH'}]
        with self.assertRaises(ValueError):
            self.scan(r)
        self.assertFalse((self.output / 'gate.json').exists())
        with patch.object(gate.subprocess, 'run') as registry:
            with self.assertRaises(FileNotFoundError):
                gate.publish(self.layout, self.output, SHA, ['ghcr.io/test/image:test'], self.root / 'out.json')
            registry.assert_not_called()
    def test_missing_scanner_never_leaves_a_pass_receipt(self):
        self.scan()
        with patch.object(gate.subprocess, 'check_output', side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):
                gate.scan(self.layout, self.output, 'server', gate.DEFAULT_PLATFORMS, SHA)
        self.assertFalse((self.output / 'gate.json').exists())
    def test_missing_native_inventory_blocks(self):
        r = report(); r['Results'][0]['Packages'] = [{'Name': 'unrelated'}]
        with self.assertRaises(ValueError): self.scan(r)
    def test_missing_architecture_blocks_before_scanner(self):
        single = self.root / 'single'; fixture(single, ('arm64',))
        with patch.object(gate.subprocess, 'run') as scanner:
            with self.assertRaises(ValueError):
                gate.scan(single, self.output, 'server', gate.DEFAULT_PLATFORMS, SHA)
            scanner.assert_not_called()
    def test_blob_mutation_blocks_before_registry(self):
        self.scan()
        blob = next((self.layout / 'blobs/sha256').iterdir()); blob.write_bytes(b'changed')
        with patch.object(gate.subprocess, 'run') as registry:
            with self.assertRaises(ValueError):
                gate.publish(self.layout, self.output, SHA, ['ghcr.io/test/image:test'], self.root / 'out.json')
            registry.assert_not_called()
    def test_report_mutation_blocks(self):
        self.scan(); (self.output / 'linux-amd64.json').write_text('{}')
        with self.assertRaises(ValueError): gate.verify(self.layout, self.output, SHA)
    def test_wrong_commit_blocks(self):
        self.scan()
        with self.assertRaises(ValueError): gate.verify(self.layout, self.output, 'b' * 40)
    def test_stale_receipt_blocks(self):
        self.scan(); path = self.output / 'gate.json'; value = json.loads(path.read_text())
        value['created_at'] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(); path.write_text(json.dumps(value))
        with self.assertRaises(ValueError): gate.verify(self.layout, self.output, SHA)
    def test_scanner_error_blocks(self):
        with patch.object(gate.subprocess, 'check_output', return_value='Version: 0.75.0'), patch.object(gate.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['trivy'])):
            with self.assertRaises(subprocess.CalledProcessError):
                gate.scan(self.layout, self.output, 'server', gate.DEFAULT_PLATFORMS, SHA)
        self.assertFalse((self.output / 'gate.json').exists())

    def test_publish_copies_only_scanned_blobs_with_preserved_digests(self):
        result = self.scan()
        commands = []
        def copy_image(command, **kwargs):
            commands.append(command)
            self.assertEqual(command[:4], ['skopeo', 'copy', '--all', '--preserve-digests'])
            Path(command[command.index('--digestfile') + 1]).write_text(result['root'])
            return subprocess.CompletedProcess(command, 0)
        with patch.object(gate.subprocess, 'run', side_effect=copy_image):
            gate.publish(self.layout, self.output, SHA, ['ghcr.io/test/image:1.0.0', 'ghcr.io/test/image:1.0'], self.root / 'inventory.json')
        self.assertEqual(len(commands), 2)
        self.assertEqual(json.loads((self.root / 'inventory.json').read_text())['image'], 'ghcr.io/test/image@' + result['root'])
    def test_changed_scanner_policy_blocks_receipt(self):
        self.scan(); path = self.output / 'gate.json'; value = json.loads(path.read_text()); value['scanner'] = '0.0.0'; path.write_text(json.dumps(value))
        with self.assertRaises(ValueError): gate.verify(self.layout, self.output, SHA)
    def test_no_os_detection_cannot_be_reported_as_clean(self):
        value = report(); value['Metadata'] = {}
        with self.assertRaises(ValueError): self.scan(value)

    def test_missing_rust_inventory_blocks(self):
        value = report(); value['Results'] = value['Results'][:1]
        with self.assertRaises(ValueError): self.scan(value)

    def test_same_architecture_wrong_image_report_blocks(self):
        self.scan()
        receipt = self.output / 'gate.json'; gate_record = json.loads(receipt.read_text())
        record = gate_record['platforms']['linux/amd64']
        path = self.output / record['report']; value = json.loads(path.read_text())
        value['Metadata']['ImageID'] = 'sha256:' + 'f' * 64
        path.write_text(json.dumps(value)); record['sha256'] = gate.digest_file(path)
        receipt.write_text(json.dumps(gate_record))
        with self.assertRaisesRegex(ValueError, 'different image configuration'):
            gate.verify(self.layout, self.output, SHA)

    def test_mismatched_image_kind_blocks(self):
        self.scan()
        with self.assertRaises(ValueError): gate.verify(self.layout, self.output, SHA, 'console')

    def test_wrong_source_image_blocks_even_with_requested_receipt_sha(self):
        self.scan()
        with patch.object(gate.subprocess, 'check_output') as scanner:
            with self.assertRaisesRegex(ValueError, 'revision label'):
                gate.scan(self.layout, self.output, 'server', gate.DEFAULT_PLATFORMS, 'b' * 40)
            scanner.assert_not_called()

    def test_end_of_life_image_blocks(self):
        value = report(); value['Metadata']['OS']['EOSL'] = True
        with self.assertRaises(ValueError): self.scan(value)

    def test_scanner_version_prefix_does_not_satisfy_pin(self):
        version = json.loads((ROOT / '.security/trivy.lock.json').read_text())['version']
        with patch.object(gate.subprocess, 'check_output', return_value=f'Version: {version}1'):
            with self.assertRaises(ValueError):
                gate.scan(self.layout, self.output, 'server', gate.DEFAULT_PLATFORMS, SHA)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').iterdir()
                      if p.suffix in {'.yml', '.yaml'}}
    def test_current_graph(self): policy.check(self.files)

    def test_only_release_callers_can_request_publication(self):
        template = self.files['dockerhub.yml']
        for name in ('candidate-image.yml', 'other.yaml'):
            for value in ('true', '${{ inputs.publish }}', '${{ always() }}'):
                caller = template.replace('publish_images: true', f'publish_images: {value}')
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, 'publication'):
                    policy.check({**self.files, name: caller})
            policy.check({**self.files, name: template.replace('publish_images: true', 'publish_images: false # off')})
        release = self.files['release.yml'] + '  another-job:\n' + policy.jobs(template)['images']
        with self.assertRaises(ValueError):
            policy.check({**self.files, 'release.yml': release})

    def test_quoted_publication_keys_preserve_boolean_policy(self):
        for key in ('"publish_images"', "'publish_images'"):
            for value in ('false', 'true', '"false"', '${{ inputs.publish }}'):
                caller = self.files['dockerhub.yml'].replace('publish_images: true', f'{key}: {value} # flag')
                files = {**self.files, 'extra.yaml': caller}
                with self.subTest(key=key, value=value):
                    if value == 'false':
                        policy.check(files)
                    else:
                        with self.assertRaisesRegex(ValueError, 'publication'):
                            policy.check(files)

    def test_publication_requires_explicit_release_opt_in(self):
        guard = '    if: success() && inputs.publish_images'
        for before, after in [
            ('default: false', 'default: true'),
            ('contents: read', 'contents: write'),
            (guard, ''),
            (guard, '    if: always() && inputs.publish_images'),
            (guard, '    if: success()'),
            ('  merge-scan:', '  merge-scan:\n    permissions:\n      packages: write'),
            ('  publish:', '  extra:\n    runs-on: ubuntu-latest\n  publish:'),
        ]:
            with self.subTest(after=after), self.assertRaises(ValueError):
                policy.check({**self.files, 'secure-images.yml': self.files['secure-images.yml'].replace(before, after, 1)})
        for name in ('release.yml', 'dockerhub.yml', 'source-docker-release.yml'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                policy.check({**self.files, name: self.files[name].replace('publish_images: true', 'publish_images: false')})

    def test_receipt_verification_cannot_be_bypassed_or_publish(self):
        for name, before, after in [
            ('secure-images.yml', 'needs: [merge-scan, verify-receipt]', 'needs: merge-scan'),
            ('secure-images.yml', 'EXPECTED_ROOT:', 'UNUSED:'),
            ('secure-images.yml', 'receipt: ${{ needs.merge-scan.outputs.receipt }}', 'receipt: other'),
            ('verify-image-receipt.yml', 'contents: read', 'contents: write'),
            ('verify-image-receipt.yml', 'image-gate.py verify', 'image-gate.py publish'),
            ('verify-image-receipt.yml', 'test "sha256:', 'echo "sha256:'),
            ('verify-image-receipt.yml', '    steps:', '    if: false\n    steps:'),
        ]:
            with self.subTest(name=name, before=before):
                files = self.files.copy()
                files[name] = files[name].replace(before, after)
                with self.assertRaises(ValueError):
                    policy.check(files)
    def test_native_and_merge_gates_cannot_be_removed(self):
        changes = [('runner: ubuntu-24.04-arm', 'runner: ubuntu-24.04'),
                   ('needs: merge-scan', 'needs: build-scan'),
                   ('scripts/merge-oci.py', 'scripts/unrelated.py'),
                   ('      - name: Merge immutable manifests and scan both architectures',
                    '      - if: false\n        name: Merge immutable manifests and scan both architectures')]
        for before, after in changes:
            files = copy.deepcopy(self.files)
            files['secure-images.yml'] = files['secure-images.yml'].replace(before, after)
            with self.subTest(before=before), self.assertRaises(ValueError):
                policy.check(files)
    def test_removing_quality_blocks(self):
        for name in ('release.yml', 'dockerhub.yml'):
            files = copy.deepcopy(self.files)
            files[name] = files[name].replace('needs: [verify, quality, credentials]', 'needs: verify').replace('needs: [validate, quality]', 'needs: validate')
            with self.subTest(name=name), self.assertRaises(ValueError): policy.check(files)
    def test_removing_scan_barrier_blocks(self):
        self.files['secure-images.yml'] = self.files['secure-images.yml'].replace('needs: build-scan', 'needs: unrelated')
        with self.assertRaises(ValueError): policy.check(self.files)
    def test_early_push_blocks(self):
        self.files['secure-images.yml'] = self.files['secure-images.yml'].replace('push: false', 'push: true')
        with self.assertRaises(ValueError): policy.check(self.files)
    def test_mutable_checkout_blocks(self):
        self.files['ci.yml'] = self.files['ci.yml'].replace('ref: ${{ inputs.source_sha || github.sha }}', 'ref: main')
        with self.assertRaises(ValueError): policy.check(self.files)
    def test_native_install_missing_blocks(self):
        self.files['ci.yml'] = self.files['ci.yml'].replace('install-spatialite.py', 'unrelated.py')
        with self.assertRaises(ValueError): policy.check(self.files)

    def test_always_publication_cannot_bypass_failed_quality(self):
        self.files['release.yml'] = self.files['release.yml'].replace('  images:\n', '  images:\n    if: always()\n')
        with self.assertRaises(ValueError): policy.check(self.files)

    def test_ignored_scanner_failure_is_not_a_quality_gate(self):
        self.files['ci.yml'] = self.files['ci.yml'].replace('  supply-chain:\n', '  supply-chain:\n    continue-on-error: true\n')
        with self.assertRaises(ValueError): policy.check(self.files)

    def test_skipped_quality_job_is_not_a_gate(self):
        self.files['ci.yml'] = self.files['ci.yml'].replace('  windows:\n', '  windows:\n    if: false\n')
        with self.assertRaises(ValueError): policy.check(self.files)

    def test_different_quality_source_is_rejected(self):
        self.files['release.yml'] = self.files['release.yml'].replace('source_sha: ${{ github.sha }}', 'source_sha: ' + 'b' * 40)
        with self.assertRaises(ValueError): policy.check(self.files)

    def test_image_without_source_label_is_rejected(self):
        self.files['secure-images.yml'] = self.files['secure-images.yml'].replace('          labels: org.opencontainers.image.revision=${{ inputs.source_sha }}\n', '')
        with self.assertRaises(ValueError): policy.check(self.files)


class InstallerTests(unittest.TestCase):
    def test_osgeo_intermittent_forbidden(self):
        url = 'https://download.osgeo.org/osgeo4w/v2/test.tar.bz2'
        def failure(code):
            return installer.urllib.error.HTTPError(url, code, 'failed', {}, None)

        with patch.object(installer.time, 'sleep') as sleep, \
             patch.object(installer.urllib.request, 'urlopen') as request:
            request.side_effect = [failure(403), io.BytesIO(b'ok')]
            with installer.open_package(url) as response:
                self.assertEqual(response.read(), b'ok')
            sleep.assert_called_once_with(1)
            for code, attempts in ((403, 5), (404, 1)):
                request.reset_mock()
                request.side_effect = failure(code)
                with self.assertRaises(installer.urllib.error.HTTPError):
                    installer.open_package(url)
                self.assertEqual(request.call_count, attempts)

    def test_only_verified_downloads_enter_persistent_cache(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w:bz2') as output:
            dll = tarfile.TarInfo('bin/mod_spatialite.dll')
            dll.size = 1
            output.addfile(dll, io.BytesIO(b'x'))
        payload = data.getvalue()
        package = {
            'name': 'libspatialite', 'version': 'test', 'requires': [],
            'url': 'https://download.osgeo.org/osgeo4w/v2/test.tar.bz2',
            'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest(),
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, destination, manifest = root / 'cache', root / 'app', root / 'lock.json'
            archive = cache / 'test.tar.bz2'
            manifest.write_text(json.dumps({'schema': 1, 'platform': 'windows-x86_64',
                                            'packages': [package]}))
            def install(target):
                with patch.object(sys, 'argv', ['install', '--manifest', str(manifest),
                                               '--cache-dir', str(cache), '--destination', str(target)]):
                    installer.main()

            with patch.object(installer.urllib.request, 'urlopen', return_value=io.BytesIO(payload[:5])):
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    install(destination)
            self.assertFalse(destination.exists())
            self.assertEqual(list(cache.iterdir()), [])
            archive.write_bytes(b'x' * len(payload))
            with patch.object(installer.urllib.request, 'urlopen', return_value=io.BytesIO(payload)) as download:
                install(destination)
                install(root / 'second')
                download.assert_called_once()
            self.assertEqual(archive.read_bytes(), payload)
            self.assertEqual((destination / 'bin/mod_spatialite.dll').read_bytes(), b'x')

    def test_archive_traversal_and_links_rejected(self):
        for name, link in (('../escape', False), ('C:/escape', False), ('bin/link', True)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); archive = root / 'bad.tar.bz2'
                with tarfile.open(archive, 'w:bz2') as output:
                    member = tarfile.TarInfo(name)
                    if link: member.type = tarfile.SYMTYPE; member.linkname = '/outside'
                    else: member.size = 1
                    output.addfile(member, None if link else io.BytesIO(b'x'))
                with self.assertRaises(ValueError): installer.extract(archive, root / 'target')
    def test_runtime_lock_has_closed_dependencies_and_sha256(self):
        lock = json.loads((ROOT / '.security/windows-spatialite.lock.json').read_text())
        names = {p['name'] for p in lock['packages']}
        self.assertIn('libspatialite', names)
        for package in lock['packages']:
            self.assertLessEqual(set(package['requires']), names)
            self.assertRegex(package['sha256'], r'^[0-9a-f]{64}$')



class BuildEnvironmentTests(unittest.TestCase):
    def test_cargo_inventory_requires_every_locked_name_and_version(self):
        value = report()
        gate.validate_source_inventory(value, 'combined-build')
        value['Results'][1]['Packages'].pop()
        with self.assertRaisesRegex(ValueError, 'Cargo.lock'):
            gate.validate_source_inventory(value, 'combined-build')
        value = report()
        value['Results'][1]['Packages'][0]['Version'] = '0.0.0-mismatch'
        with self.assertRaisesRegex(ValueError, 'Cargo.lock'):
            gate.validate_source_inventory(value, 'combined')

    def report(self):
        value = report()
        lock = json.loads((ROOT / '.security/node-build.lock.json').read_text())
        value['Results'].append({'Class': 'lang-pkgs', 'Type': 'cargo', 'Target': 'opt/pnpm/Cargo.lock',
                                 'Packages': [{'Name': 'pnpm-cli', 'Version': lock['cargo']['cli_version']}]})
        value['Results'].append({'Class': 'lang-pkgs', 'Type': 'node-pkg', 'Packages': [
            {'Name': 'pnpm', 'Version': lock['pnpm']['version'], 'FilePath': 'opt/pnpm/package.json'},
            {'Name': 'tar', 'Version': lock['tar'], 'FilePath': 'opt/pnpm/dist/node_modules/tar/package.json'},
            {'Name': 'typescript'},
        ]})
        return value
    def test_unnamed_graph_root_is_not_a_dependency(self):
        value = self.report()
        value['Results'][1]['Packages'].append({'ID': 'root', 'Relationship': 'root'})
        value['Results'][-1]['Packages'].append({'Name': 'next'})
        gate.validate_report(value, 'combined-build')
        gate.validate_report(value, 'combined')
        for kind in ('server', 'server-build', 'combined', 'combined-build'):
            broken = copy.deepcopy(value)
            broken['Results'][1]['Packages'] = [{'ID': 'root', 'Relationship': 'root'}]
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'Rust dependency inventory'):
                gate.validate_report(broken, kind)
        value['Results'][1]['Vulnerabilities'] = [{'VulnerabilityID': 'TEST-ROOT', 'PkgName': 'native', 'Severity': 'HIGH'}]
        with self.assertRaisesRegex(ValueError, 'blocking HIGH/CRITICAL'):
            gate.validate_report(value, 'combined-build')
    def test_builder_requires_actual_pnpm_tar_and_compiler_inventory(self):
        value = self.report()
        gate.validate_report(value, 'console-build')
        for package in ('pnpm', 'tar', 'typescript'):
            damaged = copy.deepcopy(value)
            damaged['Results'][-1]['Packages'] = [p for p in damaged['Results'][-1]['Packages'] if p['Name'] != package]
            with self.subTest(package=package), self.assertRaises(ValueError):
                gate.validate_report(damaged, 'console-build')
    def test_pnpm_native_inventory_and_version_are_required(self):
        value = self.report()
        value['Results'][-2]['Target'] = 'other/Cargo.lock'
        with self.assertRaisesRegex(ValueError, 'native inventory'):
            gate.validate_report(value, 'console-build')
        value = self.report()
        value['Results'][-1]['Packages'][1]['Version'] = '7.5.22'
        with self.assertRaisesRegex(ValueError, 'pnpm/tar/compiler'):
            gate.validate_report(value, 'console-build')

    def test_high_vulnerability_in_builder_blocks_even_if_runtime_is_clean(self):
        value = self.report()
        value['Results'][-1]['Vulnerabilities'] = [{'VulnerabilityID': 'TEST-BUILDER', 'PkgName': 'tar', 'Severity': 'HIGH'}]
        with self.assertRaises(ValueError): gate.validate_report(value, 'console-build')
    def test_rust_builder_requires_rust_inventory(self):
        gate.validate_report(report(), 'server-build')
        value = report(); value['Results'] = value['Results'][:1]
        with self.assertRaises(ValueError): gate.validate_report(value, 'server-build')
    def test_builder_receipt_cannot_be_used_for_registry_publication(self):
        with patch.object(gate, 'verify', return_value={'kind': 'console-build'}), patch.object(gate.subprocess, 'run') as registry:
            with self.assertRaises(ValueError):
                gate.publish(Path('.'), Path('.'), SHA, ['ghcr.io/test/app:1.0.0'], Path('unused'))
            registry.assert_not_called()
    def test_internal_stage_does_not_need_external_digest(self):
        policy.check_bases('FROM example@sha256:' + 'a' * 64 + ' AS tools\nFROM tools AS build')
        with self.assertRaises(ValueError): policy.check_bases('FROM tools AS build')
    def test_mutable_external_base_is_rejected(self):
        with self.assertRaises(ValueError): policy.check_bases('FROM node:22 AS build')
    def test_removing_builder_scan_or_reuse_fails_policy(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        for marker in ('target: build', '--kind "$IMAGE_KIND-build"', 'build-contexts: ${{ steps.build-gate.outputs.context }}'):
            damaged = copy.deepcopy(files)
            damaged['secure-images.yml'] = damaged['secure-images.yml'].replace(marker, '')
            with self.subTest(marker=marker), self.assertRaises(ValueError): policy.check(damaged)
    def test_builder_gate_cannot_be_conditionally_skipped(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        files['secure-images.yml'] = files['secure-images.yml'].replace('        id: build-gate', '        if: false\n        id: build-gate')
        with self.assertRaises(ValueError): policy.check(files)


class NodeToolchainPolicyTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((ROOT / '.security/node-build.lock.json').read_text())
        self.recipe = (ROOT / 'Dockerfile').read_text()

    def test_both_executables_and_native_inventory_are_bound(self):
        policy.check_node_lock(self.lock, self.recipe)
        for key in ('amd64', 'arm64'):
            missing = copy.deepcopy(self.lock)
            del missing['executables'][key]
            with self.subTest(arch=key), self.assertRaises(ValueError):
                policy.check_node_lock(missing, self.recipe)
        drift = self.recipe.replace(self.lock['cargo']['sha256'], 'f' * 64)
        with self.assertRaisesRegex(ValueError, 'native inventory checksum'):
            policy.check_node_lock(self.lock, drift)

    def test_script_phase_cannot_trigger_reinstallation(self):
        recipe = self.recipe.replace('PNPM_CONFIG_VERIFY_DEPS_BEFORE_RUN=error', 'PNPM_CONFIG_VERIFY_DEPS_BEFORE_RUN=install')
        with self.assertRaisesRegex(ValueError, 'reinstall'):
            policy.check_node_lock(self.lock, recipe)

    def test_tool_must_be_checked_before_install(self):
        recipe = self.recipe.replace('node /opt/build-policy/verify-node-build.cjs', 'pnpm --version')
        with self.assertRaisesRegex(ValueError, 'before use'):
            policy.check_node_lock(self.lock, recipe)


class CompilerBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((ROOT / '.security/typescript-build.lock.json').read_text())
        self.modules = {name: (ROOT / '.security' / ('typescript-' + name)).read_bytes() for name in ('go.mod', 'go.sum')}
        self.recipe = (ROOT / 'Dockerfile').read_text()
    def check(self):
        policy.check_compiler_lock(self.lock, self.modules, [self.lock['version']] * 2, self.recipe)
    def test_pinned_bootstrap_contract(self): self.check()
    def test_modified_module_graph_blocks(self):
        self.modules['go.mod'] += b'\n'
        with self.assertRaises(ValueError): self.check()
    def test_floating_source_blocks(self):
        self.lock['source']['commit'] = 'main'
        with self.assertRaises(ValueError): self.check()
    def test_missing_architecture_blocks(self):
        del self.lock['go_archives']['amd64']
        with self.assertRaises(ValueError): self.check()
    def test_package_version_drift_blocks(self):
        with self.assertRaises(ValueError):
            policy.check_compiler_lock(self.lock, self.modules, ['99.0.0', self.lock['version']], self.recipe)
    def test_install_scripts_cannot_execute_unpatched_binary(self):
        self.recipe = self.recipe.replace('install --frozen-lockfile --ignore-scripts', 'install --frozen-lockfile')
        with self.assertRaises(ValueError): self.check()


class NativeImageInventoryTests(unittest.TestCase):
    def test_combined_image_requires_both_application_inventories(self):
        value = report()
        with self.assertRaisesRegex(ValueError, 'console dependency inventory'):
            gate.validate_report(value, 'combined')
        value['Results'].append({'Class': 'lang-pkgs', 'Type': 'node-pkg', 'Packages': [{'Name': 'next'}]})
        gate.validate_report(value, 'combined')
        broken = copy.deepcopy(value)
        broken['Results'] = [r for r in broken['Results'] if r.get('Type') != 'cargo']
        with self.assertRaisesRegex(ValueError, 'Rust dependency inventory'):
            gate.validate_report(broken, 'combined')
        with self.assertRaisesRegex(ValueError, 'pnpm/tar/compiler inventory'):
            gate.validate_report(value, 'combined-build')
        value = BuildEnvironmentTests().report()
        value['Results'][-1]['Packages'].append({'Name': 'next'})
        gate.validate_report(value, 'combined-build')

    def test_alpine_native_components_are_required_not_just_any_os_packages(self):
        value = report(); value['Metadata']['OS']['Family'] = 'alpine'
        value['Results'][0]['Packages'] = [{'Name': name} for name in ('libspatialite', 'libssl3', 'libcrypto3')]
        gate.validate_report(value, 'server')
        for name in ('libspatialite', 'libssl3', 'libcrypto3'):
            broken = copy.deepcopy(value)
            broken['Results'][0]['Packages'] = [package for package in broken['Results'][0]['Packages'] if package['Name'] != name]
            with self.subTest(name=name), self.assertRaises(ValueError): gate.validate_report(broken, 'server')
    def test_unrecognized_os_does_not_bypass_native_inventory(self):
        value = report(); value['Metadata']['OS']['Family'] = 'unknown'
        with self.assertRaises(ValueError): gate.validate_report(value, 'server')


class OciBuilderDriverTests(unittest.TestCase):
    def test_split_images_cannot_replace_unified_release(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        files['secure-images.yml'] = files['secure-images.yml'].replace('name: [geoledger]', 'name: [geoledger, geoledger-console]')
        with self.assertRaisesRegex(ValueError, 'unified geoledger image'):
            policy.check(files)

    def test_legacy_embedded_driver_cannot_replace_verified_oci_builder(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        files['secure-images.yml'] = files['secure-images.yml'].replace('driver: docker-container', 'driver: docker')
        with self.assertRaises(ValueError): policy.check(files)


class ReleaseInventoryTests(unittest.TestCase):
    def test_requires_complete_matching_immutable_images(self):
        audit = load('published_audit', 'audit-published-images.py')
        records = [{'kind': kind, 'source_sha': SHA, 'image': 'ghcr.io/test/' + kind + '@sha256:' + 'b' * 64} for kind in ('combined',)]
        audit.validate_inventories(records, SHA)
        for broken in ([], records * 2, [dict(records[0], source_sha='c'*40)], [dict(records[0], image='ghcr.io/test/combined:latest')]):
            with self.assertRaises(ValueError): audit.validate_inventories(broken, SHA)

    def test_auto_selection_skips_only_confirmed_source_release(self):
        audit = load('published_audit', 'audit-published-images.py')
        repo = 'mapseekai/geoledger'
        source = audit.SOURCE_ONLY_RELEASES[(repo, 'v0.4.1')]
        with patch.object(audit.subprocess, 'check_output', side_effect=[
            json.dumps([{'tagName': 'v0.4.1'}, {'tagName': 'v0.3.0-alpha.9'}]),
            source + '\n', json.dumps({'tagName': 'v0.4.1', 'isDraft': False, 'assets': []}), SHA + '\n',
        ]) as read:
            tag, resolved, skipped = audit.select_release(repo, '')
        self.assertEqual((tag, resolved), ('v0.3.0-alpha.9', SHA))
        self.assertEqual([(item['tag'], item['status']) for item in skipped], [('v0.4.1', 'not_applicable')])
        self.assertIn('--exclude-drafts', read.call_args_list[0].args[0])
        self.assertEqual(read.call_args_list[3].args[0][2], f'repos/{repo}/commits/v0.3.0-alpha.9')

    def test_explicit_source_only_is_not_a_scan_pass(self):
        audit = load('published_audit', 'audit-published-images.py')
        repo = 'mapseekai/geoledger'
        source = audit.SOURCE_ONLY_RELEASES[(repo, 'v0.4.1')]
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'argv', ['audit', '--repository', repo, '--tag', 'v0.4.1', '--output', tmp]), patch.object(audit.subprocess, 'check_output', side_effect=[
            source + '\n', json.dumps({'tagName': 'v0.4.1', 'isDraft': False, 'assets': []}),
        ]), patch.object(audit.subprocess, 'run') as run:
            audit.main()
            run.assert_not_called()
            status = json.loads((Path(tmp)/'audit-status.json').read_text())
            self.assertEqual(status['status'], 'not_applicable')
            self.assertEqual(status['source_sha'], source)
            self.assertNotIn('images', status)

    def test_source_only_exception_requires_exact_identity_and_valid_metadata(self):
        audit = load('published_audit', 'audit-published-images.py')
        repo, tag = 'mapseekai/geoledger', 'v0.4.1'
        source = audit.SOURCE_ONLY_RELEASES[(repo, tag)]
        with patch.object(audit.subprocess, 'check_output') as read:
            self.assertFalse(audit.is_source_only_release('another/repo', tag, source))
            with self.assertRaises(ValueError): audit.is_source_only_release(repo, tag, SHA)
            read.assert_not_called()
            for metadata in ({'tagName': tag, 'isDraft': True, 'assets': []}, {'tagName': tag, 'isDraft': False}, {'tagName': 'v9.0.0', 'isDraft': False, 'assets': []}):
                read.return_value = json.dumps(metadata)
                with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                    audit.is_source_only_release(repo, tag, source)
            read.return_value = json.dumps({'tagName': tag, 'isDraft': False, 'assets': [{'name': 'geoledger-images.json'}]})
            self.assertFalse(audit.is_source_only_release(repo, tag, source))
            read.side_effect = subprocess.CalledProcessError(1, ['gh'])
            with self.assertRaises(subprocess.CalledProcessError): audit.is_source_only_release(repo, tag, source)

    def test_unknown_release_missing_inventory_fails_without_falling_back(self):
        audit = load('published_audit', 'audit-published-images.py')
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'argv', ['audit', '--repository', 'mapseekai/geoledger', '--output', tmp]), patch.object(audit.subprocess, 'check_output', side_effect=[
            json.dumps([{'tagName': 'v0.4.3'}, {'tagName': 'v0.3.0-alpha.9'}]), SHA + '\n',
        ]) as read, patch.object(audit.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['gh'])) as run:
            with self.assertRaises(subprocess.CalledProcessError): audit.main()
            self.assertEqual(read.call_count, 2)
            self.assertEqual(run.call_args.args[0][:4], ['gh', 'release', 'download', 'v0.4.3'])
            status = json.loads((Path(tmp)/'audit-status.json').read_text())
            self.assertEqual(status['tag'], 'v0.4.3')
            self.assertEqual(status['status'], 'incomplete')
            self.assertEqual(status['skipped_releases'], [])

    def test_auto_selection_without_image_release_remains_incomplete(self):
        audit = load('published_audit', 'audit-published-images.py')
        repo = 'mapseekai/geoledger'
        source = audit.SOURCE_ONLY_RELEASES[(repo, 'v0.4.1')]
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'argv', ['audit', '--repository', repo, '--output', tmp]), patch.object(audit.subprocess, 'check_output', side_effect=[
            json.dumps([{'tagName': 'v0.4.1'}]), source + '\n', json.dumps({'tagName': 'v0.4.1', 'isDraft': False, 'assets': []}),
        ]), patch.object(audit.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'nothing was audited'): audit.main()
            run.assert_not_called()
            status = json.loads((Path(tmp)/'audit-status.json').read_text())
            self.assertEqual(status['status'], 'incomplete')
            self.assertEqual(status['skipped_releases'][0]['tag'], 'v0.4.1')

    def test_baseline_download_requires_sha_and_never_falls_back_to_checkout(self):
        audit = load('published_audit', 'audit-published-images.py')
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'Cargo.lock'
            with patch.object(audit.subprocess, 'check_output') as read:
                with self.assertRaises(ValueError):
                    audit.download_cargo_lock('test/repo', 'main', destination)
                read.assert_not_called()
            for response in (b'not a lockfile', b'version = 4\n'):
                with patch.object(audit.subprocess, 'check_output', return_value=response):
                    with self.assertRaises(ValueError):
                        audit.download_cargo_lock('test/repo', SHA, destination)
            with patch.object(audit.subprocess, 'check_output', side_effect=subprocess.CalledProcessError(1, ['gh'])):
                with self.assertRaises(subprocess.CalledProcessError):
                    audit.download_cargo_lock('test/repo', SHA, destination)
            self.assertFalse(destination.exists())

    def test_published_audit_uses_release_data_and_current_policy_end_to_end(self):
        self._check_published_audit_uses_release_data(False)
        self._check_published_audit_uses_release_data(True)

    def _check_published_audit_uses_release_data(self, automatic):
        audit = load('published_audit', 'audit-published-images.py')
        repo = 'mapseekai/geoledger' if automatic else 'test/repo'
        tag = 'v0.3.0-alpha.9' if automatic else 'v1.0.0'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = root / 'original'
            fixture(layout)
            digest, _ = gate.inventory(layout)
            records = [{'kind': 'combined', 'source_sha': SHA, 'image': 'docker.io/test/combined@' + digest}]
            output = root / 'reports'
            baseline = b'[[package]]\nname = "historical-dependency"\nversion = "1.0.0"\n'
            version = json.loads((ROOT / '.security/trivy.lock.json').read_text())['version']
            scanned = []
            def read(command, **kwargs):
                if automatic and command[:3] == ['gh', 'release', 'list']:
                    return json.dumps([{'tagName': 'v0.4.1'}, {'tagName': tag}])
                if automatic and command[:3] == ['gh', 'release', 'view']:
                    return json.dumps({'tagName': 'v0.4.1', 'isDraft': False, 'assets': []})
                if command[:2] == ['gh', 'api']:
                    if '/commits/' in command[2]:
                        if automatic and command[2].endswith('/v0.4.1'):
                            return audit.SOURCE_ONLY_RELEASES[(repo, 'v0.4.1')] + '\n'
                        self.assertEqual(command[2], f'repos/{repo}/commits/{tag}')
                        return SHA + '\n'
                    self.assertEqual(command[2], f'repos/{repo}/contents/Cargo.lock?ref={SHA}')
                    return baseline
                self.assertEqual(command, ['trivy', '--version'])
                return f'Version: {version}\n'
            def run(command, **kwargs):
                if command[:3] == ['gh', 'release', 'download']:
                    self.assertEqual(command[3], tag)
                    directory = Path(command[command.index('--dir') + 1])
                    (directory / 'geoledger-images.json').write_text(json.dumps(records[0]))
                elif command[:2] == ['skopeo', 'copy']:
                    self.assertIn('--all', command)
                    self.assertIn('--preserve-digests', command)
                    self.assertEqual(command[-2], 'docker://' + records[0]['image'])
                    shutil.copytree(layout, command[-1].removeprefix('oci:'))
                else:
                    self.assertEqual(command[:2], ['trivy', 'image'])
                    platform = command[command.index('--platform') + 1]
                    scanned.append(platform)
                    view = Path(command[command.index('--input') + 1])
                    descriptor = json.loads((view / 'index.json').read_text())['manifests'][0]
                    manifest = json.loads((view / 'blobs/sha256' / descriptor['digest'][7:]).read_text())
                    value = report()
                    value['Results'][1]['Packages'] = [{'Name': 'historical-dependency', 'Version': '1.0.0'}]
                    value['Results'].append({'Class': 'lang-pkgs', 'Type': 'node-pkg', 'Packages': [{'Name': 'next'}]})
                    os_name, arch = platform.split('/')
                    value['Metadata'].update(ImageID=manifest['config']['digest'], ImageConfig={'os': os_name, 'architecture': arch})
                    Path(command[command.index('--output') + 1]).write_text(json.dumps(value))
                return subprocess.CompletedProcess(command, 0)
            argv = ['audit', '--repository', repo, '--output', str(output)]
            if not automatic:
                argv += ['--tag', tag]
            with patch.object(sys, 'argv', argv), patch.object(audit.subprocess, 'check_output', side_effect=read), patch.object(audit.subprocess, 'run', side_effect=run), patch('builtins.print'):
                audit.main()
            self.assertEqual(set(scanned), gate.DEFAULT_PLATFORMS)
            self.assertEqual(len(scanned), 2)
            self.assertEqual((output / 'source/Cargo.lock').read_bytes(), baseline)
            status = json.loads((output / 'audit-status.json').read_text())
            self.assertEqual(status['status'], 'passed')
            self.assertEqual(status['tag'], tag)
            self.assertEqual([x['tag'] for x in status['skipped_releases']], ['v0.4.1'] if automatic else [])
            self.assertEqual(status['source_sha'], SHA)
            self.assertEqual(status['images'], records)
            self.assertEqual(json.loads((output / 'combined/gate.json').read_text())['scanner'], version)


class ReleaseCompletionTests(unittest.TestCase):
    def test_go_tag_preflight_must_block_the_first_publication(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        release = files['release.yml']
        check = '        run: python3 scripts/release-resume.py check-go'
        self.assertIn(check, policy.jobs(release)['verify'].splitlines())
        removed = release.replace(check, '        run: echo skipped')
        publish = '          python3 scripts/release-resume.py go'
        for case, broken in {
            'removed': removed,
            'late': removed.replace(publish, publish + '\n          python3 scripts/release-resume.py check-go'),
            'skipped': release.replace(check, '        if: false\n' + check),
            'ignored failure': release.replace(check, '        continue-on-error: true\n' + check),
            'missing final check': release.replace(publish, '          echo skipped'),
        }.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                policy.check({**files, 'release.yml': broken})

    def test_go_consumer_must_use_the_exact_published_module(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        for step in ('GOWORK=off', 'go get "$module@v$VERSION"', 'go build -mod=readonly -o go-smoke .'):
            broken = dict(files)
            broken['release.yml'] = files['release.yml'].replace(step, 'echo skipped')
            with self.subTest(step=step), self.assertRaises(ValueError):
                policy.check(broken)

    def test_incomplete_deliverables_block_public_release(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        for old,new in [('needs: [verify, github-release, sdks]', 'needs: [verify, github-release]'), ('release-resume.py release', 'echo release'), ('needs: [verify, quality, credentials]', 'needs: [verify, quality]')]:
            broken = dict(files); broken['release.yml'] = files['release.yml'].replace(old,new)
            with self.assertRaises(ValueError): policy.check(broken)


class ProductionRoleTests(unittest.TestCase):
    def test_restore_must_rebuild_data_even_when_pg_restore_exits_zero(self):
        drill = load("restore_drill", "test-postgis-release.py")
        with tempfile.TemporaryDirectory() as directory:
            dump = Path(directory) / "backup.dump"
            dump.write_bytes(b"fixture")
            sql = Mock(side_effect=["", "", "t", "f"])
            with patch.object(drill.subprocess, "run") as restore:
                with self.assertRaisesRegex(RuntimeError, "did not recover"):
                    drill.restore_database("test", dump, sql)
                self.assertEqual(sql.call_args_list[0].args, ("DROP DATABASE geoledger_test", "postgres"))
                self.assertEqual(sql.call_args_list[1].args, ("CREATE DATABASE geoledger_test TEMPLATE template0", "postgres"))
                self.assertEqual(restore.call_count, 1)

    def test_optimized_restore_cannot_write_a_success_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "drill"
            result = subprocess.run([sys.executable, "-O", str(ROOT / "scripts/test-postgis-release.py"),
                                     "--output", str(output)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("requires Python assertions", result.stderr)
            self.assertFalse(output.exists())

    def test_database_tls_and_restore_acceptance_cannot_be_skipped(self):
        files = {p.name: p.read_text() for p in (ROOT / '.github/workflows').glob('*.yml')}
        for before, after in [('python3 scripts/test-postgis-release.py', 'echo skipped'),
                              ('      - name: Database TLS, restricted role, native restore and browser binding',
                               '      - if: false\n        name: Database TLS, restricted role, native restore and browser binding')]:
            broken = dict(files)
            broken['ci.yml'] = files['ci.yml'].replace(before, after)
            with self.subTest(before=before), self.assertRaises(ValueError):
                policy.check(broken)

    def test_runtime_role_is_separate_and_unprivileged(self):
        compose=(ROOT/'deploy/compose.production.yaml').read_text()
        initialize=(ROOT/'deploy/postgis/initialize.sh').read_text()
        self.assertIn('POSTGRES_USER: geoledger_admin',compose)
        self.assertIn('postgresql://geoledger_app:${GL_DB_APP_PASSWORD:',compose)
        self.assertIn('LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',initialize)
        self.assertIn('REVOKE CREATE ON SCHEMA public FROM PUBLIC',initialize)


resume = load('resume', 'release-resume.py')

class ReleaseResumeTests(unittest.TestCase):
    def test_pypi_requires_valid_metadata_unless_version_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / 'dist'
            dist.mkdir()
            wheel = dist / 'client.whl'
            wheel.write_bytes(b'pending wheel')
            output = root / 'output'
            with patch.dict(os.environ, GITHUB_OUTPUT=str(output)):
                for body in (b'', b'{', b'null', b'{}', b'{"urls":{}}'):
                    with self.subTest(body=body), patch.object(resume, 'fetch', return_value=body):
                        with self.assertRaises(ValueError):
                            resume.pypi(dist, '0.3.0-alpha.2')
                        self.assertFalse(output.exists())
                        self.assertEqual(wheel.read_bytes(), b'pending wheel')
                not_found = resume.urllib.error.HTTPError('https://pypi.org', 404, 'Not found', None, None)
                with patch.object(resume.urllib.request, 'urlopen', side_effect=not_found):
                    resume.pypi(dist, '0.3.0-alpha.2')
                self.assertEqual(output.read_text(), 'pending=true\n')
                output.unlink()
                with patch.object(resume, 'fetch', return_value=b'{"urls":[]}'):
                    resume.pypi(dist, '0.3.0-alpha.2')
                self.assertEqual(output.read_text(), 'pending=true\n')
                self.assertEqual(wheel.read_bytes(), b'pending wheel')

    def test_pypi_rejects_malformed_file_entries_before_pruning(self):
        data = self.archive()
        existing = {
            'filename': 'client.tar.gz',
            'url': 'https://example.test/file',
            'digests': {'sha256': hashlib.sha256(data).hexdigest()},
        }
        other = {**existing, 'filename': 'other.whl'}
        invalid_entries = {
            'non-object': None,
            'null filename': {**other, 'filename': None},
            'empty filename': {**other, 'filename': ''},
            'blank filename': {**other, 'filename': ' '},
            'POSIX path': {**other, 'filename': '../other.whl'},
            'Windows path': {**other, 'filename': r'..\other.whl'},
            'Windows drive-relative path': {**other, 'filename': 'C:other.whl'},
            'trailing whitespace': {**other, 'filename': 'other.whl '},
            'internal whitespace': {**other, 'filename': 'other file.whl'},
            'NUL byte': {**other, 'filename': 'other\x00.whl'},
            'control character': {**other, 'filename': 'other\x7f.whl'},
            'dot filename': {**other, 'filename': '.'},
            'dot-dot filename': {**other, 'filename': '..'},
            'missing URL and digest': {'filename': 'other.whl'},
            'HTTP URL': {**other, 'url': 'http://example.test/file'},
            'missing hostname': {**other, 'url': 'https:///file'},
            'whitespace hostname': {**other, 'url': 'https:// /file'},
            'invalid port': {**other, 'url': 'https://example.test:invalid/file'},
            'missing digest': {**other, 'digests': {}},
            'short digest': {**other, 'digests': {'sha256': 'a' * 63}},
            'nonhex digest': {**other, 'digests': {'sha256': 'g' * 64}},
            'duplicate filename': existing,
        }
        for defect, entry in invalid_entries.items():
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                dist = root / 'dist'
                dist.mkdir()
                path = dist / existing['filename']
                path.write_bytes(data)
                output = root / 'output'
                body = json.dumps({'urls': [existing, entry]}).encode()
                with patch.dict(os.environ, GITHUB_OUTPUT=str(output)), patch.object(resume, 'fetch', side_effect=[body, data]) as fetch:
                    with self.assertRaises(ValueError):
                        resume.pypi(dist, '0.3.0-alpha.2')
                fetch.assert_called_once()
                self.assertFalse(output.exists())
                self.assertEqual(path.read_bytes(), data)

    def archive(self, value=b'client', mtime=1):
        import io, tarfile
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w:gz') as archive:
            entry = tarfile.TarInfo('package/index.js')
            entry.size = len(value); entry.mtime = mtime
            archive.addfile(entry, io.BytesIO(value))
        return output.getvalue()

    def test_rebuilt_archive_ignores_time_but_rejects_changed_code(self):
        self.assertEqual(resume.contents(self.archive()), resume.contents(self.archive(mtime=2)))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'client.tgz'; path.write_bytes(self.archive())
            with self.assertRaises(ValueError): resume.same_archive(path, self.archive(b'other'))

    def test_existing_npm_package_never_republished(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'client.tgz'; path.write_bytes(self.archive())
            with patch.object(resume, 'fetch', side_effect=[b'{"dist":{"tarball":"https://example.test/package"}}', self.archive(mtime=2)]), patch.object(resume.subprocess, 'run') as write:
                resume.npm(path, '0.3.0-alpha.2'); write.assert_not_called()

    def test_github_network_failure_is_not_absence(self):
        import subprocess
        with patch.object(resume.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'HTTP 503')):
            with self.assertRaises(RuntimeError): resume.gh('repos/test/ref')

    def test_go_tag_is_immutable(self):
        with patch.object(resume, 'tag_sha', return_value='a' * 40), patch.object(resume, 'run') as write:
            resume.go('test/repo', 'v1', 'a' * 40); write.assert_not_called()
            with self.assertRaises(ValueError): resume.go('test/repo', 'v1', 'b' * 40)

    def run_go_command(self, kind):
        with (
            patch.object(sys, 'argv', ['resume', kind]),
            patch.dict(os.environ, GITHUB_REPOSITORY='test/repo', GITHUB_REF_NAME='v1.0.0', GITHUB_SHA=SHA),
        ):
            resume.main()

    def test_go_preflight_only_reads_and_resolves_annotated_tags(self):
        tag = 'sdk/go/v1.0.0'
        ref = f'repos/test/repo/git/ref/tags/{tag}'
        commit = {'type': 'commit', 'sha': SHA}
        annotated = {'type': 'tag', 'sha': 'b' * 40}
        for replies, paths in (
            ([None], [ref]),
            ([{'ref': 'refs/tags/' + tag, 'object': commit}], [ref]),
            ([{'ref': 'refs/tags/' + tag, 'object': annotated}, {'object': commit}],
             [ref, 'repos/test/repo/git/tags/' + annotated['sha']]),
        ):
            with (
                self.subTest(replies=replies),
                patch.object(resume, 'gh', side_effect=replies) as read,
                patch.object(resume, 'run') as write,
            ):
                self.run_go_command('check-go')
                self.assertEqual([call.args[0] for call in read.call_args_list], paths)
                write.assert_not_called()

    def test_go_tag_lookup_failure_or_conflict_never_allows_publication(self):
        ref = 'refs/tags/sdk/go/v1.0.0'
        replies = [
            subprocess.CompletedProcess([], 1, '', 'HTTP 503'),
            subprocess.CompletedProcess([], 0, 'null', ''),
            subprocess.CompletedProcess([], 0, 'not json', ''),
        ]
        for name, sha in ((ref, None), (ref, 'b' * 40), (ref + '-other', SHA)):
            body = {'ref': name, 'object': {'type': 'commit', 'sha': sha}}
            replies.append(subprocess.CompletedProcess([], 0, json.dumps(body), ''))
        for reply in replies:
            for kind in ('check-go', 'go'):
                with (
                    self.subTest(reply=reply, kind=kind),
                    patch.object(resume.subprocess, 'run', return_value=reply),
                    patch.object(resume, 'run') as write,
                ):
                    with self.assertRaises((ValueError, RuntimeError)):
                        self.run_go_command(kind)
                    write.assert_not_called()

    def test_go_publication_checks_again_before_creating_a_missing_tag(self):
        missing = subprocess.CompletedProcess([], 1, '', 'gh: Not Found (HTTP 404)')
        with patch.object(resume.subprocess, 'run', return_value=missing), patch.object(resume, 'run') as write:
            resume.check_go_tag('test/repo', 'v1.0.0', SHA)
            write.assert_not_called()
            resume.go('test/repo', 'v1.0.0', SHA)
            write.assert_called_once_with('gh', 'api', 'repos/test/repo/git/refs', '-f',
                                          'ref=refs/tags/sdk/go/v1.0.0', '-f', 'sha=' + SHA)
        with patch.object(resume, 'tag_sha', side_effect=[None, 'b' * 40]), patch.object(resume, 'run') as write:
            resume.check_go_tag('test/repo', 'v1.0.0', SHA)
            with self.assertRaisesRegex(ValueError, 'different commit'):
                resume.go('test/repo', 'v1.0.0', SHA)
            write.assert_not_called()

    def test_pypi_partial_upload_only_keeps_missing_files(self):
        data = self.archive()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); dist = root / 'dist'; dist.mkdir()
            (dist / 'client.tar.gz').write_bytes(data)
            (dist / 'client.whl').write_bytes(b'pending wheel')
            entry = {
                'filename': 'client.tar.gz',
                'url': 'https://example.test/file',
                'digests': {'sha256': hashlib.sha256(data).hexdigest()},
            }
            metadata = json.dumps({'urls': [entry, {**entry, 'filename': 'other.whl'}]}).encode()
            with patch.object(resume, 'fetch', side_effect=[metadata, data]), patch.dict(os.environ, GITHUB_OUTPUT=str(root / 'output')):
                resume.pypi(dist, '0.3.0-alpha.2')
            self.assertEqual([p.name for p in dist.iterdir()], ['client.whl'])
            self.assertEqual((root / 'output').read_text(), 'pending=true\n')

    def test_partial_draft_upload_preserves_existing_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one'); (root / 'two').write_bytes(b'two')
            with patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', side_effect=[[{'id': 1, 'tag_name': 'v1', 'draft': True}], [{'name': 'one', 'id': 2}]]), patch.object(resume.subprocess, 'check_output', return_value=b'one'), patch.object(resume, 'run') as write:
                resume.release('test/repo', 'v1', 'sha', root)
                write.assert_called_once_with('gh', 'release', 'upload', 'v1', str(root / 'two'), '--repo', 'test/repo')

    def test_different_release_asset_blocks_upload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            with patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', side_effect=[[{'id': 1, 'tag_name': 'v1', 'draft': True}], [{'name': 'one', 'id': 2}]]), patch.object(resume.subprocess, 'check_output', return_value=b'wrong'), patch.object(resume, 'run') as write:
                with self.assertRaises(ValueError): resume.release('test/repo', 'v1', 'sha', root)
                write.assert_not_called()

    def test_existing_python_release_skips_only_after_verification(self):
        data = self.archive()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); dist = root / 'dist'; dist.mkdir()
            (dist / 'client.tar.gz').write_bytes(data)
            metadata = json.dumps({'urls': [{'filename': 'client.tar.gz', 'url': 'https://example.test/file', 'digests': {'sha256': hashlib.sha256(data).hexdigest()}}]}).encode()
            with patch.object(resume, 'fetch', side_effect=[metadata, data]), patch.dict(os.environ, GITHUB_OUTPUT=str(root / 'output')):
                resume.pypi(dist, '0.3.0-alpha.2')
            self.assertEqual(list(dist.iterdir()), [])
            self.assertEqual((root / 'output').read_text(), 'pending=false\n')

    def test_published_release_cannot_receive_missing_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            with patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', side_effect=[[{'id': 1, 'tag_name': 'v1', 'draft': False}], []]), patch.object(resume, 'run') as write:
                with self.assertRaises(ValueError): resume.release('test/repo', 'v1', 'sha', root)
                write.assert_not_called()

    def test_new_release_stays_draft_and_uploads_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            draft = {'id': 1, 'tag_name': 'v1-alpha.1', 'draft': True, 'prerelease': True}
            with patch.object(resume, 'tag_sha', return_value='sha') as tag, patch.object(resume, 'gh', side_effect=[[], []]), patch.object(resume, 'run', return_value=json.dumps(draft)) as write:
                resume.release('test/repo', 'v1-alpha.1', 'sha', root)
                tag.assert_called_once_with('test/repo', 'v1-alpha.1')
                self.assertEqual(write.call_args_list[0].args[:5], ('gh', 'api', 'repos/test/repo/releases', '--method', 'POST'))
                for field in ('draft=true', 'prerelease=true', 'body=@notes.md'):
                    self.assertIn(field, write.call_args_list[0].args)
                self.assertFalse(any(arg.startswith('target_commitish=') for arg in write.call_args_list[0].args))
                self.assertEqual(write.call_args_list[1].args[1:3], ('release', 'upload'))

    def test_created_release_identity_must_match_before_upload(self):
        draft = {'id': 1, 'tag_name': 'v1-alpha.1', 'draft': True, 'prerelease': True}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            for changed in ({'tag_name': 'v2'}, {'draft': False}, {'prerelease': False}):
                with self.subTest(changed=changed), patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', return_value=[]), patch.object(resume, 'run', return_value=json.dumps({**draft, **changed})) as write:
                    with self.assertRaisesRegex(ValueError, 'identity'):
                        resume.release('test/repo', 'v1-alpha.1', 'sha', root)
                    self.assertEqual(write.call_count, 1)

    def test_release_lookup_finds_drafts_on_later_pages(self):
        draft = {'id': 101, 'tag_name': 'v2', 'draft': True}
        with patch.object(resume, 'gh', side_effect=[[{'tag_name': 'v1'}] * 100, [draft]]) as api:
            self.assertEqual(resume.find_release('test/repo', 'v2'), draft)
            self.assertEqual(api.call_args_list[-1].args, ('repos/test/repo/releases?per_page=100&page=2',))

    def test_release_listing_errors_never_create_a_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            for error in (None, RuntimeError('HTTP 403')):
                with patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', side_effect=[error]), patch.object(resume, 'run') as write:
                    with self.assertRaises(RuntimeError):
                        resume.release('test/repo', 'v1', 'sha', root)
                    write.assert_not_called()

    def test_new_draft_uses_creation_response_when_listing_lags(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'one').write_bytes(b'one')
            draft = {'id': 42, 'tag_name': 'v1', 'draft': True, 'prerelease': False}
            def api(endpoint):
                if endpoint == 'repos/test/repo/releases?per_page=100&page=1': return []
                self.assertEqual(endpoint, 'repos/test/repo/releases/42/assets?per_page=100')
                return []
            with patch.object(resume, 'tag_sha', return_value='sha'), patch.object(resume, 'gh', side_effect=api) as reads, patch.object(resume, 'run', return_value=json.dumps(draft)) as write:
                resume.release('test/repo', 'v1', 'sha', root)
                self.assertEqual(reads.call_count, 2)
                self.assertEqual(write.call_count, 2)
                self.assertEqual(write.call_args_list[1].args[1:3], ('release', 'upload'))

    def test_unknown_npm_lookup_outcome_never_publishes(self):
        with patch.object(resume, 'fetch', side_effect=TimeoutError), patch.object(resume.subprocess, 'run') as write:
            with self.assertRaises(TimeoutError): resume.npm(Path('package.tgz'), '0.3.0-alpha.2')
            write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
