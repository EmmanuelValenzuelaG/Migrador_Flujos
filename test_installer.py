import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import instalar_interfaz as updater

class InstallerTests(unittest.TestCase):
    def setUp(self):
        validator=patch.object(updater,'validate_installation',return_value={'ok':True,'preferences_registered':True});validator.start();self.addCleanup(validator.stop)
        stopped=patch.object(updater,'require_stopped');stopped.start();self.addCleanup(stopped.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.target=self.root/'app';self.target.mkdir()
        (self.target/'flow_app.py').write_text('BACKEND ORIGINAL')
        (self.target/'.env').write_text('PRIVATE CONFIG SENTINEL')
        (self.target/'migrador').mkdir();(self.target/'migrador/tls.py').write_text('TLS ORIGINAL')
        (self.target/'migrador/__init__.py').write_text('OLD INIT')
        (self.target/'templates').mkdir();(self.target/'templates/login.html').write_text('OLD LOGIN')
        self.package=self.root/'package';(self.package/'actualizacion/templates').mkdir(parents=True)
        (self.package/'actualizacion/static').mkdir()
        (self.package/'actualizacion/migrador').mkdir()
        files={'templates/login.html':b'NEW LOGIN','static/logo.png':b'NEW LOGO','migrador/__init__.py':b'NEW INIT','migrador/preferences.py':b'PREFERENCES'}
        for name,data in files.items():(self.package/'actualizacion'/name).write_bytes(data)
        (self.package/'archivos.json').write_text(json.dumps({name:hashlib.sha256(data).hexdigest() for name,data in files.items()}))

    def test_install_preserves_backend_config_and_creates_backup(self):
        backup,count=updater.install(self.target,self.package)
        self.assertEqual(count,4);self.assertEqual((self.target/'templates/login.html').read_text(),'NEW LOGIN')
        self.assertEqual((self.target/'.env').read_text(),'PRIVATE CONFIG SENTINEL')
        self.assertEqual((self.target/'migrador/tls.py').read_text(),'TLS ORIGINAL')
        self.assertEqual((backup/'archivos/templates/login.html').read_text(),'OLD LOGIN')
        self.assertEqual((self.target/'flow_app.py').read_text(),'BACKEND ORIGINAL')

    def test_restore_recovers_old_ui(self):
        backup,_=updater.install(self.target,self.package);updater.restore(self.target,backup)
        self.assertEqual((self.target/'templates/login.html').read_text(),'OLD LOGIN')
        self.assertEqual((self.target/'migrador/__init__.py').read_text(),'OLD INIT')

    def test_tampered_package_rejected_before_mutation(self):
        (self.package/'actualizacion/templates/login.html').write_text('BAD')
        with self.assertRaises(ValueError):updater.install(self.target,self.package)
        self.assertFalse((self.target/'respaldos_interfaz').exists())
        self.assertEqual((self.target/'templates/login.html').read_text(),'OLD LOGIN')

    def test_backend_and_path_traversal_rejected(self):
        for name in ['../.env','migrador/tls.py','migrador/auth.py','migrador/core.py','static/../../.env','/static/logo.png','static\\logo.png']:
            with self.subTest(path=name),self.assertRaises(ValueError):updater.safe_relative(name)

    def test_failure_rolls_back_existing_files(self):
        real=updater.atomic_copy;calls=0
        def copy(source,dest):
            nonlocal calls
            if 'actualizacion' in source.parts:
                calls+=1
                if calls==2:raise OSError('disk full')
            return real(source,dest)
        with patch.object(updater,'atomic_copy',side_effect=copy),self.assertRaises(OSError):
            updater.install(self.target,self.package)
        self.assertEqual((self.target/'templates/login.html').read_text(),'OLD LOGIN')

    def test_only_two_backend_registration_files_are_allowed(self):
        self.assertEqual(updater.safe_relative('migrador/preferences.py'),Path('migrador/preferences.py'))
        self.assertEqual(updater.safe_relative('migrador/__init__.py'),Path('migrador/__init__.py'))

    def test_route_validation_failure_restores_existing_files(self):
        with patch.object(updater,'validate_installation',side_effect=RuntimeError('missing route')):
            with self.assertRaises(RuntimeError):updater.install(self.target,self.package)
        self.assertEqual((self.target/'templates/login.html').read_text(),'OLD LOGIN')
        self.assertEqual((self.target/'migrador/__init__.py').read_text(),'OLD INIT')

if __name__=='__main__':unittest.main()
