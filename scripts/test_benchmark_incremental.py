#!/usr/bin/env python3
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from io import StringIO
from pathlib import Path
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from benchmark_incremental import (collection, rows, self_test_source_crud, check_results, historical_fixture,
    compact, fixture_crs, postgis_srid, postgis_seed_sql, shift_geometry, sqlite_seed,
    check_storage_format, STORAGE_FORMAT, INTERNAL_SRID)


class NightlyIsolationTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/nightly.yml").read_text()
        self.cleanup = self.workflow.split("      - name: Stop completed capacity and HTTP database\n", 1)[1].split("      - name: Incremental CRUD soak", 1)[0]
        self.script = textwrap.dedent(self.cleanup.split("        run: |\n", 1)[1])
        self.image = re.search(r"        image: (\S+)", self.workflow)[1]
        self.container = "a" * 64

    def run_cleanup(self, **overrides):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            docker = root / "docker"
            docker.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> "$DOCKER_CALLS"
case "$1" in
  inspect)
    [[ ${FAIL_INSPECT:-0} == 0 ]] || exit 9
    printf '%s %s\\n' "$INSPECT_ID" "$INSPECT_IMAGE";;
  stop) exit "${FAIL_STOP:-0}";;
  *) exit 99;;
esac
''')
            docker.chmod(0o700)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.defpath,
                       POSTGIS_SERVICE_ID=self.container, POSTGIS_SERVICE_IMAGE=self.image,
                       INSPECT_ID=self.container, INSPECT_IMAGE=self.image,
                       DOCKER_CALLS=str(root / "calls"), RUNNER_TEMP=str(root), FAIL_INSPECT="0", FAIL_STOP="0")
            env.update(overrides)
            result = subprocess.run(["/bin/bash", "-c", self.script], env=env,
                                    capture_output=True, text=True, timeout=5)
            calls = (root / "calls").read_text().splitlines() if (root / "calls").exists() else []
            receipt = json.loads((root / "nightly-postgis-cleanup.json").read_text()) if (root / "nightly-postgis-cleanup.json").exists() else None
        return result, calls, receipt

    def test_only_the_owned_database_is_stopped_and_receipted(self):
        result, calls, receipt = self.run_cleanup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [f"inspect --format {{{{.Id}}}} {{{{.Config.Image}}}} {self.container}",
                                 f"stop --timeout 30 {self.container}"])
        self.assertEqual(receipt, {"stopped": True, "container_id": self.container})

    def test_missing_or_unscoped_id_never_calls_docker(self):
        for value in ("", "--all", "short-id", self.container + " " + "b" * 64):
            with self.subTest(value=value):
                result, calls, receipt = self.run_cleanup(POSTGIS_SERVICE_ID=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])
                self.assertIsNone(receipt)

    def test_identity_inspect_and_stop_failures_block_the_next_phase(self):
        for overrides in ({"INSPECT_ID": "b" * 64}, {"INSPECT_IMAGE": "other-image"},
                          {"FAIL_INSPECT": "1"}, {"FAIL_STOP": "7"}):
            with self.subTest(overrides=overrides):
                result, calls, receipt = self.run_cleanup(**overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(receipt)
                self.assertEqual(len(calls), 2 if "FAIL_STOP" in overrides else 1)

    def test_workflow_preserves_load_gates_and_scopes_cleanup_to_the_job_service(self):
        self.assertIn("POSTGIS_SERVICE_ID: ${{ job.services.postgis.id }}", self.cleanup)
        self.assertIn("POSTGIS_SERVICE_IMAGE: " + self.image, self.cleanup)
        self.assertNotIn("continue-on-error", self.cleanup)
        self.assertLess(self.workflow.index("      - name: Load (PostGIS)"), self.workflow.index("      - name: Stop completed"))
        self.assertLess(self.workflow.index("      - name: Stop completed"), self.workflow.index("      - name: Incremental CRUD"))
        self.assertIn("--rounds 10 --load-seconds 300 --load-workers 20", self.workflow)
        self.assertIn("for backend in sqlite postgis", self.workflow)
        for artifact in ("environment.json", "postgres-resources.jsonl", "nightly-postgis-cleanup.json", "*memory.jsonl"):
            self.assertIn(artifact, self.workflow)
        load = Path(__file__).with_name("load-incremental.py").read_text()
        self.assertIn("--p95-ms',type=float,default=5000", load)


class FixtureTests(unittest.TestCase):
    def test_history_uses_the_original_revision(self):
        self.assertEqual(historical_fixture("p", "d", 42, 2, 9)["revision"], 2)
        for revision in (0, 9, 10):
            with self.assertRaisesRegex(ValueError, "older than HEAD"):
                historical_fixture("p", "d", 42, revision, 9)

    def test_source_batches_detect_partial_writes_and_corruption(self):
        self_test_source_crud()

    def test_multipart_xyz_conversion_preserves_rings_and_z(self):
        ring = [[1.0, 2.0, 3.0], [2.0, 3.0, 4.0], [3.0, 2.0, 5.0], [1.0, 2.0, 3.0]]
        geometry = {"type": "MultiPolygon", "coordinates": [[ring]]}
        converted = json.loads(collection(geometry))
        self.assertEqual(converted["geometries"], [{"type": "Polygon", "coordinates": [ring]}])
        self.assertTrue(collection(geometry).startswith('{"type":"GeometryCollection"'))

    def test_fixture_ids_and_attributes_are_checked_incrementally(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.jsonl"
            feature = {"type": "Feature", "id": "000000000001", "properties": {"attributes": {"n": 18446744073709551615}}, "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}}
            path.write_text(json.dumps(feature) + "\n")
            self.assertEqual(list(rows(path)), [feature])
            path.write_text(json.dumps(feature) + "\n" + json.dumps(feature) + "\n")
            iterator = rows(path)
            self.assertEqual(next(iterator), feature)
            with self.assertRaisesRegex(ValueError, "row 2"):
                next(iterator)


class CoordinateContractTests(unittest.TestCase):
    def test_crs_is_explicit_and_conflicting_metadata_is_rejected(self):
        self.assertEqual(fixture_crs({"crs": " EPSG:3857 "}), "EPSG:3857")
        self.assertEqual(fixture_crs({}, "EPSG:4326"), "EPSG:4326")
        self.assertEqual(fixture_crs({"crs": "EPSG:4490"}, "EPSG:4490"), "EPSG:4490")
        for metadata, requested in [({}, None), ({"crs": "EPSG:3857"}, "EPSG:4326"),
                                     ({"crs": ""}, None), ({"crs": 4326}, None),
                                     ({"crs": "x\0y"}, None)]:
            with self.subTest(metadata=metadata, requested=requested), self.assertRaises(ValueError):
                fixture_crs(metadata, requested)
        self.assertEqual(fixture_crs({"crs": "+proj=tmerc +units=m"}), "+proj=tmerc +units=m")

    def test_business_srid_is_preserved_without_a_second_current_copy(self):
        for crs, expected in [("EPSG:4326", 4326), ("EPSG:3857", 3857), ("POSTGIS:0", 0)]:
            self.assertEqual(postgis_srid(crs), expected)
            sql = postgis_seed_sql("00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002", 1, expected)
            source = next(line for line in sql.splitlines() if line.startswith("INSERT INTO business.source"))
            self.assertIn(f"->'geometry'),{expected})", source)
            self.assertNotIn("INSERT INTO gl_history", sql)
            self.assertNotIn("ST_Transform", sql)
            self.assertIn(r"DELIMITER E'\x01'", sql)
            self.assertIn("PERFORM project,dataset,revision,definition FROM gl_schema_history LIMIT 0", sql)
            self.assertIn("PERFORM project,workspace,dataset,definition FROM gl_workspace_schemas LIMIT 0", sql)
            self.assertIn("fixture seeding rejects existing schema state", sql)
            self.assertIn("DELETE FROM gl_source_changes WHERE schema_name='business' AND table_name='source';", sql)
            self.assertNotIn("DELETE FROM gl_source_changes;", sql)
            self.assertNotIn("DELETE FROM gl_schema_history", sql)
            self.assertNotIn("DELETE FROM gl_workspace_schemas", sql)
        for crs in ["EPSG:-1", "EPSG:3857);DROP TABLE x", "+proj=tmerc", "EPSG:9999999999"]:
            with self.subTest(crs=crs), self.assertRaises(ValueError):
                postgis_srid(crs)

    def test_seed_contract_tracks_current_engine_format(self):
        engine = (Path(__file__).resolve().parents[1] / "crates/engine/src/lib.rs").read_text()
        self.assertIn(f"pub const FORMAT_VERSION: i32 = {STORAGE_FORMAT};", engine)
        check_storage_format(STORAGE_FORMAT)
        for version in [STORAGE_FORMAT - 1, STORAGE_FORMAT + 1]:
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "rebuild the current server"):
                check_storage_format(version)

    def test_native_translation_preserves_type_z_and_ring_closure(self):
        ring = [[500000.0, 3500000.0, 3], [500001.0, 3500001.0, 4],
                [500002.0, 3500000.0, 5], [500000.0, 3500000.0, 3]]
        geometry = {"type": "MultiPolygon", "coordinates": [[ring]]}
        original = json.loads(compact(geometry))
        shift_geometry(geometry)
        self.assertEqual(geometry["type"], "MultiPolygon")
        self.assertEqual(ring[0], ring[-1])
        self.assertEqual([v[2] for v in ring], [3, 4, 5, 3])
        self.assertNotEqual(geometry["coordinates"], original["coordinates"])
        for xy in [[181.0, -91.0], [1e15, -1e15]]:
            geometry = {"type": "Point", "coordinates": xy + [9]}
            shift_geometry(geometry)
            self.assertTrue(all(math.isfinite(n) for n in geometry["coordinates"]))
            self.assertNotEqual(geometry["coordinates"][0], xy[0])
            self.assertNotEqual(geometry["coordinates"][1], xy[1])
            self.assertEqual(geometry["coordinates"][2], 9)
        for coordinates in [[], [True, 1], [float("inf"), 1], [[1, 2], [3]]]:
            with self.subTest(coordinates=coordinates), self.assertRaises(ValueError):
                shift_geometry({"type": "LineString", "coordinates": coordinates})


@unittest.skipUnless(os.environ.get("GL_SPATIALITE_EXTENSION"), "requires trusted SpatiaLite extension")
class SpatialiteSeedTests(unittest.TestCase):
    def connect(self, path):
        db = sqlite3.connect(path)
        db.enable_load_extension(True)
        db.load_extension(os.environ["GL_SPATIALITE_EXTENSION"])
        db.enable_load_extension(False)
        return db

    def initialize(self, path, srid=0, version=STORAGE_FORMAT):
        db = self.connect(path)
        db.execute("SELECT InitSpatialMetaData(1, 'WGS84')")
        db.execute("CREATE TABLE gl_format(version INTEGER)")
        db.execute("INSERT INTO gl_format VALUES(?)", (version,))
        table = "gl_data_" + "0" * 32
        db.execute("CREATE TABLE gl_datasets(project TEXT,id TEXT,storage_table TEXT,PRIMARY KEY(project,id))")
        db.execute("INSERT INTO gl_datasets VALUES('p','d',?)", (table,))
        db.execute("CREATE TABLE gl_workspaces(project TEXT,id TEXT,PRIMARY KEY(project,id))")
        db.execute("INSERT INTO gl_workspaces VALUES('p','w')")
        db.execute("CREATE TABLE gl_purge(project TEXT PRIMARY KEY)")
        engine_sql = (Path(__file__).resolve().parents[1] / "crates/engine/src/sqlite.sql").read_text()
        for name in ["gl_schema_history", "gl_workspace_schemas"]:
            ddl = re.search(rf"CREATE TABLE {name} \([\s\S]*?\);", engine_sql)
            self.assertIsNotNone(ddl, name)
            db.executescript(ddl.group(0))
        for ddl in engine_sql.splitlines():
            if ddl.startswith("CREATE TRIGGER gl_schema_history_"):
                db.executescript(ddl)
        db.execute(f"CREATE TABLE {table}(feature_id TEXT PRIMARY KEY,valid_from INTEGER NOT NULL,properties TEXT,geometry_json TEXT,geom BLOB,geom_z BLOB)")
        for column, dimension in [("geom", "XY"), ("geom_z", "XYZ")]:
            self.assertEqual(db.execute("SELECT RecoverGeometryColumn(?,?,?,'GEOMETRY',?)", (table, column, srid, dimension)).fetchone()[0], 1)
        db.commit()
        return db

    @staticmethod
    def feature(index, geometry):
        return {"type": "Feature", "id": f"{index:012}", "properties": {"attributes": {"n": 18446744073709551615}}, "geometry": geometry}

    def test_xy_and_xyz_point_line_polygon_seed_matches_service_contract(self):
        for dimension in (2, 3):
            def point(x, y):
                return [x, y] + ([7.0] if dimension == 3 else [])
            ring = [point(500000, 3500000), point(500010, 3500010), point(500020, 3500000), point(500000, 3500000)]
            geometries = [
                {"type": "Point", "coordinates": point(500000, 3500000)},
                {"type": "MultiLineString", "coordinates": [[point(500000, 3500000), point(500001, 3500001)]]},
                {"type": "MultiPolygon", "coordinates": [[ring]]},
            ]
            for geometry in geometries:
                with self.subTest(dimension=dimension, kind=geometry["type"]), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "data.sqlite3"
                    fixture = Path(directory) / "fixture.jsonl"
                    column = "geom_z" if dimension == 3 else "geom"
                    values = [self.feature(index, geometry) for index in (1, 2)]
                    fixture.write_text("".join(compact(f) + "\n" for f in values))
                    db = self.initialize(path)
                    db.execute("INSERT INTO gl_datasets VALUES('p','other',NULL)")
                    definition = compact({"supported": True, "fields": [], "reserved": [], "defaults": [], "dropped": [], "dynamic": True})
                    db.execute("INSERT INTO gl_schema_history VALUES('p','other',0,?)", (definition,))
                    db.execute("INSERT INTO gl_workspace_schemas VALUES('p','w','other',?)", (definition,))
                    db.commit()
                    sql = f"INSERT INTO gl_data_{'0' * 32}(feature_id,valid_from,properties,geometry_json,{column}) VALUES(?,1,?,?,coalesce(SetSRID(GeomFromGeoJSON(?),?),SetSRID(GeomFromGeoJSON(?),?)))"
                    g = compact(geometry)
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "Geometry constraint"):
                        db.execute(sql, (values[0]["id"], compact(values[0]["properties"]), g, g, 4326, collection(geometry), 4326))
                    db.rollback()
                    db.execute(sql, (values[0]["id"], compact(values[0]["properties"]), g, g, 0, collection(geometry), 0))
                    db.commit(); db.close()
                    count = sqlite_seed(path, fixture, "p", "d", 1, dimension, os.environ["GL_SPATIALITE_EXTENSION"])
                    self.assertEqual(count, 2)
                    db = self.connect(path)
                    current = db.execute(f"SELECT feature_id,geometry_json,ST_SRID({column}) FROM gl_data_{'0' * 32} ORDER BY feature_id").fetchall()
                    self.assertEqual(current, [(f["id"], g, 0) for f in values])
                    self.assertEqual(db.execute("SELECT project,dataset,revision,definition FROM gl_schema_history").fetchall(), [("p", "other", 0, definition)])
                    self.assertEqual(db.execute("SELECT project,workspace,dataset,definition FROM gl_workspace_schemas").fetchall(), [("p", "w", "other", definition)])
                    db.close()

    def test_preflight_rejects_stale_format_and_geometry_contract(self):
        cases = [(STORAGE_FORMAT - 1, 0, None, "storage format"),
                 (STORAGE_FORMAT, 4326, None, "geometry contract")]
        for table in ["gl_schema_history", "gl_workspace_schemas"]:
            cases.extend([(STORAGE_FORMAT, 0, (table, "missing"), "schema contract"),
                          (STORAGE_FORMAT, 0, (table, "existing"), "existing schema state")])
        for version, srid, state, error in cases:
            with self.subTest(version=version, srid=srid, state=state), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "data.sqlite3"
                fixture = Path(directory) / "fixture.jsonl"
                fixture.write_text("")
                db = self.initialize(path, srid=srid, version=version)
                if state:
                    table, condition = state
                    if condition == "missing":
                        db.execute(f"DROP TABLE {table}")
                    elif table == "gl_schema_history":
                        db.execute("INSERT INTO gl_schema_history VALUES('p','d',0,'{}')")
                    else:
                        db.execute("INSERT INTO gl_workspace_schemas VALUES('p','w','d','{}')")
                    db.commit()
                db.close()
                with self.assertRaisesRegex(ValueError, error):
                    sqlite_seed(path, fixture, "p", "d", 1, 3, os.environ["GL_SPATIALITE_EXTENSION"])
                db = self.connect(path)
                self.assertEqual(db.execute("SELECT version FROM gl_format").fetchone()[0], version)
                self.assertEqual(db.execute(f"SELECT count(*) FROM gl_data_{'0' * 32}").fetchone()[0], 0)
                if state and state[1] == "existing":
                    self.assertEqual(db.execute(f"SELECT definition FROM {state[0]}").fetchall(), [("{}",)])
                db.close()

    def test_dimension_error_rolls_back_all_seed_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.sqlite3"
            fixture = Path(directory) / "fixture.jsonl"
            self.initialize(path).close()
            values = [self.feature(index, {"type": "Point", "coordinates": [1, 2, 3] if index < 3 else [1, 2]}) for index in (1, 2, 3)]
            fixture.write_text("".join(compact(f) + "\n" for f in values))
            with self.assertRaisesRegex(ValueError, "row 3 coordinate dimension"):
                sqlite_seed(path, fixture, "p", "d", 1, 3, os.environ["GL_SPATIALITE_EXTENSION"])
            db = self.connect(path)
            self.assertEqual(db.execute(f"SELECT count(*) FROM gl_data_{'0' * 32}").fetchone()[0], 0)
            db.close()


class SoakSummaryTests(unittest.TestCase):
    def test_every_row_and_receipt_are_checked_at_the_published_revision(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        features = [{'id': f'batch-{n}', 'properties': {'n': n}, 'geometry': None} for n in range(2)]
        receipt = {'revision': 5, 'changes': 2, 'status': 'published'}

        def verify(action, rows, acknowledged=receipt, revision=5):
            def read(op, body):
                self.assertEqual((op, body['revision'], body['dataset']), ('features', 5, 'd'))
                page = [row for row in rows if row['id'] > body['after']]
                return {'revision': revision, 'features': page[:1],
                        'next_after': page[0]['id'] if len(page) > 1 else None}
            module.verify_stage(read, 'd', features, action, acknowledged)

        verify('add', features)
        verify('delete', [])
        with self.assertRaisesRegex(RuntimeError, 'missing'):
            verify('add', features[:1])
        with self.assertRaisesRegex(RuntimeError, 'mismatch'):
            verify('modify', [features[0], dict(features[1], properties={'n': 0})])
        with self.assertRaisesRegex(RuntimeError, 'mismatch'):
            verify('delete', features[1:])
        with self.assertRaisesRegex(RuntimeError, 'receipt'):
            verify('modify', features, dict(receipt, changes=1))
        with self.assertRaisesRegex(RuntimeError, 'revision'):
            verify('modify', features, revision=6)

    def test_nonfinite_latency_still_fails_the_gate(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        summary, passed = module.statistics({'publish': [float('nan')]}, 5000)
        self.assertFalse(passed)
        self.assertIn('publish', module.failed_latency_gates(summary, 5000))

    def test_failed_gates_exclude_slow_totals_and_keep_batch_publications(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        summary, passed = module.statistics({'publish': [4520], 'add/500/publish': [6240],
            'modify/500/publish': [6239], 'delete/500/publish': [4520],
            'delete/500/total': [8466], 'save': [5000]}, 5000)
        self.assertFalse(passed)
        self.assertEqual(set(module.failed_latency_gates(summary, 5000)),
                         {'add/500/publish', 'modify/500/publish'})

    def test_tail_percentiles(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        self.assertEqual(module.percentile(list(range(1,101)), .95), 95)
        self.assertEqual(module.percentile([9], .99), 9)
        self.assertIsNone(module.percentile([], .95))

    def test_fast_replays_cannot_mask_slow_publications(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        summary, passed = module.statistics({'publish': [6000] * 10, 'replay': [1] * 1000}, 5000)
        self.assertFalse(passed)
        self.assertEqual(summary['publish']['count'], 10)
        self.assertEqual(summary['publish']['p95_ms'], 6000)
        self.assertEqual(summary['replay']['p95_ms'], 1)
        self.assertFalse(module.statistics({'publish': [1], 'replay': [6000]}, 5000)[1])

    def test_soak_replays_publication_and_reports_a_mismatched_receipt(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('soak', Path(__file__).with_name('load-incremental.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'manifest.json').write_text('{"project":"p","dataset":"d"}')
            (root / 'feature.jsonl').write_text('{"properties":{},"geometry":null}\n')
            (root / 'api-key').write_text('test-only')
            output = root / 'report.json'
            argv = ['load-incremental.py', '--manifest', str(root / 'manifest.json'),
                    '--feature', str(root / 'feature.jsonl'), '--output', str(output),
                    '--workers', '1', '--seconds', '5']
            env = {'GL_BENCH_DISPOSABLE': '1', 'GL_API_KEY_FILE': str(root / 'api-key'),
                   'GL_BASE_URL': 'http://127.0.0.1:1'}
            responses = [StringIO(body) for body in [
                '{"workspace":"w"}', '{"version":1}', '{"revision":1}', '{"revision":2}',
            ]]
            with patch.object(sys, 'argv', argv), patch.dict(os.environ, env), \
                 patch.object(module.urllib.request, 'urlopen', side_effect=responses) as request, \
                 self.assertRaisesRegex(SystemExit, 'incremental soak failed'):
                module.main()
            self.assertEqual([entry.args[0].full_url.rsplit('/', 1)[-1] for entry in request.call_args_list],
                             ['create_workspace', 'save', 'publish', 'publish'])
            report = json.loads(output.read_text())
            self.assertFalse(report['passed'])
            self.assertEqual(report['operations']['replay']['count'], 1)
            self.assertTrue(any('publication replay mismatch' in error for error in report['errors']))


class CompletionTests(unittest.TestCase):
    def test_failed_load_keeps_integrity_evidence_without_passing(self):
        for failure in ({"soak": {"exit_code": 1}}, {"read_load_exit_code": 1}):
            result = {"success": False, "client": {"exit_code": 0},
                      "current_live": 10, "source_live": 10, **failure}
            with self.assertRaisesRegex(AssertionError, "integrity checked"):
                check_results(result, 10)
            self.assertTrue(result["integrity_verified"])
            self.assertFalse(result["success"])

    def test_corruption_and_client_failure_never_pass(self):
        result = {"success": False, "client": {"exit_code": 0},
                  "current_live": 10, "source_live": 9}
        with self.assertRaisesRegex(AssertionError, "background feature count"):
            check_results(result, 10)
        self.assertNotIn("integrity_verified", result)
        result["client"]["exit_code"] = 1
        check_results(result, 10)
        self.assertFalse(result["success"])
        result.update(client={"exit_code": 0}, source_live=10)
        check_results(result, 10)
        self.assertTrue(result["success"])


if __name__ == "__main__":
    unittest.main()
