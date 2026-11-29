"""Persistencia y aislamiento del tema por cuenta autenticada, sin Oracle real."""
from concurrent.futures import ThreadPoolExecutor
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from app_fixture import app
from migrador import auth, preferences


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'preferences.sqlite3')
        self.config = patch.dict(app.config, PREFERENCES_DB_PATH=self.path)
        self.config.start(); self.addCleanup(self.config.stop)
        self.users = patch.object(auth, '_load_user_from_oracle', side_effect=lambda uid: {
            'id': uid, 'username': f'user-{uid}', 'is_admin': False, 'perms': [], 'active': True})
        self.users.start(); self.addCleanup(self.users.stop)
        auth.invalidate_user_cache()
        self.client = self.client_for(1)

    def client_for(self, uid):
        client = app.test_client()
        with client.session_transaction() as session: session['uid'] = uid
        return client

    def test_anonymous_cannot_read_or_write(self):
        client = app.test_client()
        self.assertEqual(client.get('/api/preferences').status_code, 401)
        self.assertEqual(client.post('/api/preferences', json={'theme': 'dark'}).status_code, 401)

    def test_new_user_defaults_to_light(self):
        self.assertEqual(self.client.get('/api/preferences').json, {'ok': True, 'theme': 'light'})

    def test_authenticated_nonadmin_can_set_own_theme(self):
        response = self.client.post('/api/preferences', json={'theme': 'dark'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['theme'], 'dark')

    def test_same_user_theme_persists_for_new_browser_session(self):
        self.client.post('/api/preferences', json={'theme': 'dark'})
        self.assertEqual(self.client_for(1).get('/api/preferences').json['theme'], 'dark')

    def test_accounts_have_independent_themes(self):
        self.client.post('/api/preferences', json={'theme': 'dark'})
        second = self.client_for(2)
        self.assertEqual(second.get('/api/preferences').json['theme'], 'light')
        second.post('/api/preferences', json={'theme': 'light'})
        self.assertEqual(self.client.get('/api/preferences').json['theme'], 'dark')

    def test_cannot_override_other_user_in_payload(self):
        self.assertEqual(self.client.post('/api/preferences', json={'theme': 'dark', 'user_id': 2}).status_code, 400)
        with app.app_context():
            self.assertEqual(preferences.read_theme(2), 'light')

    def test_invalid_payload_rejected_without_overwriting_preference(self):
        with app.app_context():
            preferences.write_theme(1, 'dark')
        for body in ({}, {'theme': 'auto'}, {'theme': ''}, {'theme': None}, {'theme': []}, {'theme': True}, {'theme': 1}, {'theme': 'LIGHT'}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post('/api/preferences', json=body).status_code, 400)
                with app.app_context():
                    self.assertEqual(preferences.read_theme(1), 'dark')

    def test_cross_origin_write_rejected(self):
        response = self.client.post('/api/preferences', json={'theme': 'dark'}, headers={'Origin': 'https://untrusted.invalid'})
        self.assertEqual(response.status_code, 403)

    def test_failed_database_does_not_report_saved(self):
        with patch.object(preferences, '_database', side_effect=sqlite3.OperationalError('locked')):
            response = self.client.post('/api/preferences', json={'theme': 'dark'})
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json['ok'])

    def test_failed_read_has_clear_error(self):
        with patch.object(preferences, '_database', side_effect=OSError('no access')):
            self.assertEqual(self.client.get('/api/preferences').status_code, 503)

    def test_server_renders_saved_theme_before_javascript(self):
        with app.app_context():
            preferences.write_theme(1, 'dark')
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-theme="dark"', response.get_data(as_text=True))

    def test_initial_render_falls_back_without_breaking_app(self):
        with patch.object(preferences, 'read_theme', side_effect=sqlite3.OperationalError('failed')):
            response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-theme="light"', response.get_data(as_text=True))

    def test_logout_does_not_delete_personal_preference(self):
        self.client.post('/api/preferences', json={'theme': 'dark'})
        self.client.post('/api/logout', json={})
        self.assertEqual(self.client.get('/api/preferences').status_code, 401)
        self.assertEqual(self.client_for(1).get('/api/preferences').json['theme'], 'dark')

    def test_concurrent_users_do_not_lose_preferences(self):
        def write(uid):
            with app.app_context():
                preferences.write_theme(uid, 'dark' if uid % 2 else 'light')
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(write, range(1, 15)))
        with app.app_context():
            for uid in range(1, 15):
                self.assertEqual(preferences.read_theme(uid), 'dark' if uid % 2 else 'light')

    def test_preferences_responses_are_not_cached(self):
        self.assertEqual(self.client.get('/api/preferences').headers['Cache-Control'], 'no-store')

if __name__ == '__main__': unittest.main()
