"""Regresiones locales: sin red, con contratos Tableau/Oracle simulados."""
import json
import os
import tempfile
import threading
import unittest
import zipfile
from types import SimpleNamespace as NS
from unittest.mock import Mock, MagicMock, patch

from app_fixture import app
from migrador import auth, core, safety
from migrador.permission_metadata import _snapshot_prod_content
from migrador.tableau import _boost_session_pool, _download_content, tb_connect
from migrador.flow_connections import patch_sqlproxy_rebind
from migrador.flows import patch_tflx
from migrador.workbooks import _migrate_content
from migrador.routes import datasources as ds_routes
from migrador import flow_migration
from migrador.routes import scheduler as scheduler_routes
from migrador.config import read_env, write_env
from pathlib import Path
from migrador.backups import backup_content
from test_robustness import _Server, _Response, _Endpoint

USER = {'id': 1, 'username': 'testing', 'email': 'test@example.invalid', 'is_admin': True,
        'active': True, 'perms': ['migracion', 'fuentes', 'libros'], 'roles': ['224']}

class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch_user = patch.object(auth, '_load_user_from_oracle', return_value=USER.copy())
        self.patch_user.start(); self.addCleanup(self.patch_user.stop)
        auth.invalidate_user_cache()
        self.package = os.path.join(self.tmp.name, 'example.tds')
        with open(self.package, 'w') as handle: handle.write('<datasource/>')
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session['uid'] = 1
        self.db = patch.object(safety, 'data_path', side_effect=lambda name: os.path.join(self.tmp.name, name))
        self.db.start(); self.addCleanup(self.db.stop)

    def test_all_api_routes_reject_anonymous(self):
        client = app.test_client()
        # api_setup_status solo dice si falta configurar Oracle (sin datos ni secretos).
        public = {'api_login', 'api_logout', 'api_me', 'api_setup_status'}
        for rule in app.url_map.iter_rules():
            if not rule.rule.startswith('/api/') or rule.endpoint.rsplit('.', 1)[-1] in public:
                continue
            path = rule.rule.replace('<schedule_id>', 'demo')
            method = 'POST' if 'POST' in rule.methods else 'GET'
            with self.subTest(path=path):
                response = client.open(path, method=method, json={} if method == 'POST' else None)
                self.assertEqual(response.status_code, 401)

    def test_no_modules_cannot_migrate_or_admin(self):
        with patch.object(auth, '_load_user_from_oracle', return_value={**USER, 'is_admin': False, 'perms': []}):
            auth.invalidate_user_cache()
            for path in ('/api/connect', '/api/admin/users', '/api/ds/list', '/api/wb/list', '/api/perm/apply'):
                self.assertEqual(self.client.post(path, json={}).status_code, 403)

    def test_api_rejects_nonobject_json(self):
        for value in ([], ['x'], 'x', 1, None):
            with self.subTest(value=value):
                response = self.client.post('/api/login', data=json.dumps(value), content_type='application/json')
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json['ok'])

    def test_api_rejects_malformed_json(self):
        r = self.client.post('/api/login', data='{', content_type='application/json')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.is_json)

    def test_rejects_cross_origin_login(self):
        r = self.client.post('/api/login', json={}, headers={'Origin': 'https://untrusted.invalid'})
        self.assertEqual(r.status_code, 403)

    def test_rejects_form_posts(self):
        self.assertEqual(self.client.post('/api/login', data={'username': 'x'}).status_code, 400)

    def test_rejects_wrong_parameter_types(self):
        for data in ({'username': []}, {'force': 'false'}, {'viewers': {}}, {'ds_rebind': [1]}, {'viewers': [4]}):
            self.assertEqual(self.client.post('/api/login', json=data).status_code, 400)

    def test_session_expiration_header(self):
        r = app.test_client().get('/api/me')
        self.assertEqual(r.headers['X-App-Session-Expired'], '1')

    def test_api_responses_not_cached(self):
        self.assertEqual(self.client.get('/api/me').headers['Cache-Control'], 'no-store')

    def test_extra_admin_roles_recognized(self):
        with patch.dict(auth.ORA, admin_role_ids={'999'}):
            perms, admin = auth.perms_for_roles(['999'])
            self.assertTrue(admin)
            self.assertEqual(set(perms), set(core.MODULE_KEYS))

    def test_oracle_transaction_rolls_back_and_releases(self):
        pool = MagicMock(); connection = pool.acquire.return_value
        connection.cursor.return_value.__enter__.return_value.execute.side_effect = RuntimeError('failure')
        with patch.object(auth, '_ora_pool_get', return_value=pool):
            with self.assertRaises(RuntimeError):
                auth.ora_transaction([('UPDATE test', {})])
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        pool.release.assert_called_once_with(connection)

    def test_env_roundtrip_quotes_backslashes_hash(self):
        path = os.path.join(self.tmp.name, '.env')
        value = "a # b ' c \\ d ${UNCHANGED}"
        write_env(Path(path), {'TEST': value})
        self.assertEqual(read_env(Path(path))['TEST'], value)
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_snapshot_never_selects_different_project(self):
        ep = Mock()
        other = NS(name='demo', project_id='elsewhere', id='other')
        with patch('migrador.permission_metadata.TSC.Pager', return_value=[other]):
            self.assertIsNone(_snapshot_prod_content(ep, 'demo', 'target')['item_id'])
        ep.populate_permissions.assert_not_called()

    def test_snapshot_permission_failure_stops_overwrite(self):
        ep = Mock(); item = NS(name='demo', project_id='target', id='old')
        ep.populate_permissions.side_effect = RuntimeError('no permissions')
        with patch('migrador.permission_metadata.TSC.Pager', return_value=[item]):
            with self.assertRaises(RuntimeError):
                _snapshot_prod_content(ep, 'demo', 'target')

    def test_snapshot_ambiguity_rejected(self):
        ep = Mock(); item = NS(name='demo', project_id='target', id='old')
        with patch('migrador.permission_metadata.TSC.Pager', return_value=[item, item]):
            with self.assertRaises(ValueError):
                _snapshot_prod_content(ep, 'demo', 'target')

    def test_retry_only_read_methods(self):
        import requests
        server = NS(session=requests.Session())
        _boost_session_pool(server)
        retry = server.session.get_adapter('https://').max_retries
        for method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            self.assertFalse(retry.is_retry(method, 503))
        self.assertTrue(retry.is_retry('GET', 503))

    def test_tls_verified_default_and_custom_ca(self):
        for ca in ('', '/corporate.pem'):
            with patch('migrador.tableau.TSC.Server') as make, patch.dict(core.CONFIG, TABLEAU_CA_BUNDLE=ca), patch('migrador.tableau.tableau_tls_verify', return_value=ca or True):
                server = make.return_value; server.version = '3.25'
                tb_connect('https://example.invalid', '', 'name', 'value')
                self.assertEqual(server.add_http_options.call_args.args[0]['verify'], ca or True)

    def test_truncated_content_length_removed(self):
        server = _Server(_Response(headers={'Content-Length': '1000'}))
        with self.assertRaises(ValueError):
            _download_content(server, _Endpoint(), 'demo', self.tmp.name, '.tflx')
        self.assertEqual(os.listdir(self.tmp.name), ['example.tds'])

    def test_windows_filename_cannot_escape_download_directory(self):
        server = _Server(_Response(headers={'Content-Disposition': 'attachment; filename="..\\..\\evil.tflx"'}))
        path = _download_content(server, _Endpoint(), 'demo', self.tmp.name, '.tflx')
        self.assertEqual(os.path.basename(path), 'evil.tflx')
        self.assertEqual(os.path.dirname(path), self.tmp.name)

    def test_operation_guard_blocks_configuration_and_releases_after_error(self):
        with core.operation_guard('flow:example'):
            with self.assertRaises(core.OperationConflict):
                with core.operation_guard('__configuration__'): pass
        with core.operation_guard('__configuration__'):
            with self.assertRaises(core.OperationConflict):
                with core.operation_guard('flow:example'): pass
        try:
            with core.operation_guard('flow:example'): raise RuntimeError()
        except RuntimeError: pass
        with core.operation_guard('flow:example'): pass

    def test_duplicate_operations_block_across_threads(self):
        failures = []
        def attempt():
            try:
                with core.operation_guard('flow:thread'): pass
            except core.OperationConflict: failures.append(True)
        with core.operation_guard('flow:thread'):
            thread = threading.Thread(target=attempt); thread.start(); thread.join()
        self.assertEqual(failures, [True])

    def test_sqlproxy_missing_or_ambiguous_rejected(self):
        for catalog in ([], [{'name': 'Data', 'project': 'A', 'content_url': 'a'}, {'name': 'Data', 'project': 'B', 'content_url': 'b'}]):
            flow = {'nodes': {'x': {'nodeType': 'LoadSqlProxy', 'connectionAttributes': {'datasourceName': 'Data', 'projectName': 'Other'}}}}
            with self.assertRaises(ValueError): patch_sqlproxy_rebind(flow, [], catalog)

    def test_sqlproxy_exact_match(self):
        flow = {'nodes': {'x': {'nodeType': 'LoadSqlProxy', 'connectionAttributes': {'datasourceName': 'Data', 'projectName': 'A'}}}}
        self.assertEqual(patch_sqlproxy_rebind(flow, [], [{'name': 'Data', 'project': 'A', 'content_url': 'prod-id'}]), 1)
        self.assertEqual(flow['nodes']['x']['connectionAttributes']['dbname'], 'prod-id')

    def test_graph_rejects_token_exfiltration(self):
        from migrador.graph import _graph_get
        with patch('migrador.graph.http_requests.get') as get:
            with self.assertRaises(ValueError): _graph_get('https://evil.invalid/steal', 'token')
            get.assert_not_called()

    def test_login_has_no_external_assets_or_missing_password_route(self):
        html = app.test_client().get('/login').get_data(as_text=True)
        self.assertNotIn('https://', html)
        self.assertNotIn('/api/change_password', html)

    def _migration(self, dry=True):
        return {'id': 'source-id', 'dest_project': 'Production', 'dry_run': dry, 'note': 'test', 'viewers': []}

    def test_publication_requires_simulation(self):
        with patch.object(ds_routes, '_migrate_content') as migrate:
            r = self.client.post('/api/ds/migrate', json=self._migration(False))
            self.assertEqual(r.status_code, 409); migrate.assert_not_called()

    def test_simulation_token_bound_to_parameters_and_single_use(self):
        with patch.object(ds_routes, '_migrate_content', return_value={'ok': True, 'dry_run': True}):
            token = self.client.post('/api/ds/migrate', json=self._migration()).json['simulation_token']
        data = {**self._migration(False), 'simulation_token': token}
        with patch.object(ds_routes, '_migrate_content', return_value={'ok': True}) as migrate:
            self.assertEqual(self.client.post('/api/ds/migrate', json={**data, 'note': 'changed'}).status_code, 409)
            self.assertEqual(self.client.post('/api/ds/migrate', json=data).status_code, 200)
            self.assertEqual(self.client.post('/api/ds/migrate', json=data).status_code, 409)
            migrate.assert_called_once()

    def test_simulation_token_bound_to_user_and_endpoint(self):
        with patch.object(ds_routes, '_migrate_content', return_value={'ok': True, 'dry_run': True}):
            token = self.client.post('/api/ds/migrate', json=self._migration()).json['simulation_token']
        data = {**self._migration(False), 'simulation_token': token}
        self.assertEqual(self.client.post('/api/wb/migrate', json=data).status_code, 409)
        with self.client.session_transaction() as session: session['uid'] = 2
        self.assertEqual(self.client.post('/api/ds/migrate', json=data).status_code, 409)

    def test_expired_simulation_rejected(self):
        data = self._migration(False)
        binding = {'uid': 1, 'path': '/api/ds/migrate', 'payload': safety._fingerprint(data),
                   'config': safety._fingerprint(core.CONFIG), 'nonce': 'old'}
        with app.app_context(), patch('itsdangerous.timed.TimestampSigner.get_timestamp', return_value=100):
            token = safety._serializer().dumps(binding)
        self.assertEqual(self.client.post('/api/ds/migrate', json={**data, 'simulation_token': token}).status_code, 409)

    def test_config_change_invalidates_simulation(self):
        with patch.object(ds_routes, '_migrate_content', return_value={'ok': True, 'dry_run': True}):
            token = self.client.post('/api/ds/migrate', json=self._migration()).json['simulation_token']
        with patch.dict(core.CONFIG, DEST_SERVER='https://changed.invalid'):
            r = self.client.post('/api/ds/migrate', json={**self._migration(False), 'simulation_token': token})
            self.assertEqual(r.status_code, 409)

    def test_backup_contains_content_and_permission_metadata(self):
        snap = {'item_id': 'old', 'description': 'before', 'rules': []}
        def download(server, endpoint, item, folder, ext):
            path = os.path.join(folder, 'content' + ext)
            with open(path, 'wb') as handle: handle.write(b'backup')
            return path
        with patch('migrador.backups.data_dir', return_value=self.tmp.name), patch('migrador.backups._download_content', side_effect=download):
            folder = backup_content(Mock(), Mock(), snap, 'flow')
            with open(os.path.join(folder, 'metadata.json')) as handle: metadata = json.load(handle)
            self.assertEqual(metadata['description'], 'before')
            self.assertTrue(os.path.isfile(os.path.join(folder, metadata['content_file'])))

    def test_datasource_dry_run_reads_and_validates_without_publication(self):
        source = Mock(); source.datasources.get_by_id.return_value = NS(name='Example')
        dest = Mock()
        with patch('migrador.workbooks.ensure_source_connected', return_value=source), patch('migrador.workbooks.tableau_client', return_value=dest), patch('migrador.workbooks._download_content', return_value=self.package) as download, patch('migrador.workbooks.patch_package_hosts', return_value=('patched.tdsx', 2)), patch('migrador.workbooks.find_project', return_value=NS(id='p', name='P')), patch('migrador.workbooks._snapshot_prod_content', return_value={'item_id': None}):
            result = _migrate_content('ds', 'source', 'P', True)
            self.assertTrue(result['dry_run']); download.assert_called_once(); dest.datasources.publish.assert_not_called()

    def test_backup_failure_prevents_datasource_publish(self):
        source = Mock(); source.datasources.get_by_id.return_value = NS(name='Example')
        dest = Mock()
        with patch('migrador.workbooks.ensure_source_connected', return_value=source), patch('migrador.workbooks.tableau_client', return_value=dest), patch('migrador.workbooks._download_content', return_value=self.package), patch('migrador.workbooks.patch_package_hosts', return_value=('patched.tdsx', 2)), patch('migrador.workbooks.find_project', return_value=NS(id='p', name='P')), patch('migrador.workbooks._snapshot_prod_content', return_value={'item_id': 'old'}), patch('migrador.backups.backup_content', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): _migrate_content('ds', 'source', 'P', False)
            dest.datasources.publish.assert_not_called()

    def test_flow_patch_preserves_embedded_data_and_maps_outputs(self):
        path = os.path.join(self.tmp.name, 'sample.tflx')
        original = {'nodes': {'output': {'baseType': 'output', 'projectName': 'Test', 'projectLuid': 'old', 'host': 'test-host'}}}
        with zipfile.ZipFile(path, 'w') as package:
            package.writestr('flow', json.dumps(original))
            package.writestr('Data/rows.csv', 'test-host,data\n')
        result, count, outputs, _, _ = patch_tflx(path, [('test-host', 'prod-host')], 'Production', 'new')
        with zipfile.ZipFile(result) as package:
            flow = json.loads(package.read('flow'))
            self.assertEqual(flow['nodes']['output']['projectLuid'], 'new')
            self.assertEqual(flow['nodes']['output']['host'], 'prod-host')
            self.assertEqual(package.read('Data/rows.csv'), b'test-host,data\n')
        self.assertEqual(count, 1); self.assertEqual(outputs, 1)

    def test_flow_package_without_flow_rejected(self):
        path = os.path.join(self.tmp.name, 'bad.tflx')
        with zipfile.ZipFile(path, 'w') as package: package.writestr('data.csv', 'x')
        with self.assertRaises(ValueError): patch_tflx(path, [], 'P', 'id')

    def test_workbook_missing_dependencies_prevents_publish(self):
        path = os.path.join(self.tmp.name, 'book.twb')
        with open(path, 'w') as handle: handle.write('<workbook><datasource caption="Missing"><repository-location id="old"/></datasource></workbook>')
        source = Mock(); source.workbooks.get_by_id.return_value = NS(name='Book')
        dest = Mock()
        with patch('migrador.workbooks.ensure_source_connected', return_value=source), patch('migrador.workbooks.tableau_client', return_value=dest), patch('migrador.workbooks._download_content', return_value=path), patch('migrador.workbooks.find_project', return_value=NS(id='p', name='P')), patch('migrador.workbooks._snapshot_prod_content', return_value={'item_id': None}), patch('migrador.workbooks._dest_ds_full', return_value=[]), patch('migrador.workbooks.TSC.Pager', return_value=[]):
            with self.assertRaises(ValueError): _migrate_content('wb', 'source', 'P', False)
            dest.workbooks.publish.assert_not_called(); dest.datasources.publish.assert_not_called()

    def test_flow_simulation_processes_real_package_without_writes(self):
        path = os.path.join(self.tmp.name, 'flow.tflx')
        with zipfile.ZipFile(path, 'w') as package:
            package.writestr('flow', json.dumps({'nodes': {'x': {'baseType': 'output', 'projectName': 'A', 'projectLuid': 'old'}}}))
        server = Mock(); server.version = '3.25'
        flow = NS(id='flow-id', name='Sample')
        with patch.dict(core.state, flows=[flow]), patch.object(flow_migration, 'ensure_source_connected', return_value=server), patch.object(flow_migration, 'tableau_client', return_value=server), patch.object(flow_migration, 'find_project', return_value=NS(id='new', name='P')), patch.object(flow_migration, '_download_flow', return_value=path), patch.object(flow_migration, '_dest_ds_full', return_value=[]), patch.object(flow_migration, '_snapshot_prod_content', return_value={'item_id': None}):
            response = self.client.post('/api/migrate', json={'flow': 'Sample', 'dest_project': 'P', 'output_project': 'P', 'dry_run': True})
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json['output_count'], 1)
            self.assertIn('simulation_token', response.json)
            server.flows.publish.assert_not_called()

    def test_description_serializes_as_valid_xml(self):
        from migrador.permission_metadata import _set_description_rest
        endpoint = Mock(); endpoint.baseurl = 'https://example.invalid/workbooks'
        _set_description_rest(endpoint, 'id', 'A & B < C')
        import xml.etree.ElementTree as ET
        self.assertEqual(ET.fromstring(endpoint.put_request.call_args.args[1])[0].get('description'), 'A & B < C')

    def test_scheduler_weekly_creates_valid_interval(self):
        server = Mock(); server.schedules.create.return_value = NS(id='id', name='Weekly', state='Active', schedule_type='Flow')
        with patch.object(scheduler_routes, 'sched_ensure', return_value=server):
            r = self.client.post('/api/sched/create', json={'name': 'Weekly', 'frequency': 'Weekly', 'days': ['Monday', 'Friday']})
            self.assertEqual(r.status_code, 200, r.json)
            server.schedules.create.assert_called_once()

    def test_rejected_xml_entities_prevent_publication(self):
        with open(self.package, 'w') as handle:
            handle.write('<!DOCTYPE x [<!ENTITY x "expanded">]><datasource>&x;</datasource>')
        source = Mock(); source.datasources.get_by_id.return_value = NS(name='Data')
        with patch('migrador.workbooks.ensure_source_connected', return_value=source), patch('migrador.workbooks._download_content', return_value=self.package):
            with self.assertRaises(Exception): _migrate_content('ds', 'source', 'P', True)

if __name__ == '__main__': unittest.main()
