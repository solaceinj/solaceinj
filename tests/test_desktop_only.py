import ast
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import solace


class DesktopOnlyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='.test-solace-', dir=ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def app(self):
        app = solace.Api(self.root)
        self.addCleanup(app.shutdown)
        return app

    def test_fresh_profile_has_dark_appearance_and_no_unlock_or_menu(self):
        with patch.object(solace.threading, 'Thread') as thread:
            app = self.app()
        thread.assert_not_called()
        self.assertFalse(hasattr(app, 'in_game'))
        self.assertFalse(hasattr(solace, 'InGameUi'))
        self.assertFalse(hasattr(solace, 'ExternalUnlockInput'))
        self.assertFalse(hasattr(solace, 'ExternalInterface'))
        state = app.get_state()
        for key in ('synenter', 'in_game_ui'):
            self.assertNotIn(key, app.settings.data)
            self.assertNotIn(key, state['settings'])
        self.assertTrue(state['settings']['snow'])
        self.assertEqual(state['settings']['wallpaper'], 'builtin-grid')
        self.assertEqual(state['settings']['wallpaper_name'], 'Light Grid')
        self.assertEqual(state['settings']['theme'], 'dark')
        self.assertFalse(state['external']['enabled'])
        self.assertFalse(state['external']['acknowledged'])
        self.assertTrue(app.get_external_view()['ok'])
        self.assertTrue(app.save_preferences(False, False)['ok'])
        saved = json.loads(app.settings.path.read_text(encoding='utf-8'))
        self.assertNotIn('synenter', saved)
        self.assertNotIn('in_game_ui', saved)

    def test_desktop_bridge_keeps_features_without_unlock_api(self):
        app = self.app()
        bridge = solace.UiBridge(app)
        self.assertFalse(hasattr(bridge, 'unlock_external'))
        for name in ('get_lua_runtime', 'load_lua_script', 'save_lua_script',
            'lua_external_call', 'begin_external_ack', 'confirm_external_ack',
            'get_external_view', 'set_external_setting', 'apply_flags',
            'get_presets', 'get_global_settings', 'dump_offsets'):
            self.assertTrue(callable(getattr(bridge, name)), name)
        app.window = Mock()
        app.window_active = False
        self.assertIs(app._ui_window(), app.window)
        self.assertFalse(app.get_state()['window_active'])
        self.assertTrue(bridge.close_window()['ok'])
        app.window.destroy.assert_called_once()

    def test_browser_external_controls_match_the_native_defaults_and_schema(self):
        html = (ROOT / 'ui.html').read_text(encoding='utf-8')
        data = html.split('<script type="application/json" id="browser-external-data">', 1)[1].split('</script>', 1)[0]
        snapshot = json.loads(data)
        self.assertEqual(snapshot['settings'], solace.default_external_settings())
        self.assertEqual(snapshot['schema'], [group for group in solace.external_ui_schema()
            if group['tab'] != 'settings'])
        native = solace.render_html()
        self.assertIn('window.solaceNative = true;', native)
        self.assertNotIn('window.solaceNative = false;', native)

    def test_runtime_contains_no_renderer_import_or_keyboard_listener(self):
        tree = ast.parse((ROOT / 'solace.py').read_text(encoding='utf-8'))
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(item.name for item in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or '')
        self.assertFalse(any(name.startswith(('dearpygui', 'solace_ingame')) for name in imports))
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        self.assertNotIn('in_game', ast.unparse(main))
        self.assertNotIn('SetWindowsHookExW(13', (ROOT / 'solace.py').read_text(encoding='utf-8'))
        self.assertEqual(solace.SOURCES, ('solace.py',))
        self.assertFalse((ROOT / 'solace_ingame.py').exists())
        self.assertEqual(solace.APP_NAME, 'Solace')
        self.assertEqual(solace.EXECUTABLE_NAME, 'Solace.exe')
        self.assertEqual(solace.UPDATE_ARCHIVE_NAME, 'Solace.zip')
        self.assertIn('solace.ico', solace.ASSETS)
        self.assertIn('Solace.webp', solace.ASSETS)

    def test_external_fresh_profile_still_requires_real_countdown_and_enable(self):
        with patch.object(solace.ExternalManager, 'supported', return_value=True):
            app = self.app()
            self.assertTrue(app.get_state()['capabilities']['external'])
            self.assertFalse(app.save_preferences(False, False, external_enabled=True)['ok'])
            self.assertFalse(app.set_external_setting('esp.names', False)['ok'])
            with patch.object(solace.time, 'monotonic', return_value=100):
                result = app.begin_external_ack()
            self.assertTrue(result['ok'])
            self.assertEqual(result['seconds'], 10)
            with patch.object(solace.time, 'monotonic', return_value=109.99):
                self.assertFalse(app.confirm_external_ack(result['token'])['ok'])
            with patch.object(solace.time, 'monotonic', return_value=110):
                self.assertTrue(app.confirm_external_ack(result['token'])['ok'])
            self.assertFalse(app.external.settings.read()['enabled'])
            self.assertTrue(app.save_preferences(False, False, external_enabled=True)['ok'])
            self.assertTrue(app.external.settings.read()['enabled'])
            self.assertTrue(app.set_external_setting('esp.names', False)['ok'])
            self.assertTrue(app.save_preferences(False, False, external_enabled=False)['ok'])
            self.assertTrue(app.external.settings.read()['acknowledged'])
            self.assertFalse(app.external.settings.read()['enabled'])

    def test_local_lua_assets_load_with_external_disabled_but_bridge_is_gated(self):
        app = self.app()
        runtime = app.get_lua_runtime()
        self.assertTrue(runtime['ok'])
        for name in ('runtime', 'worker', 'bootstrap'):
            self.assertTrue(runtime[name])
        result = app.lua_external_call({'job': 'a' * 32, 'op': 'root', 'key': 'game'})
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'External is not running')
        self.assertFalse(app.external.settings.read()['enabled'])

    def test_saved_appearance_survives_removed_menu_preferences(self):
        saved = {'snow': True, 'wallpaper': 'builtin-aurora', 'theme': 'custom',
            'custom_color': '#12ab34', 'menu_opacity': .75, 'synenter': True,
            'in_game_ui': True}
        solace.atomic_json(self.root / 'status.json', saved)
        app = self.app()
        self.assertTrue(app.save_preferences(False, False)['ok'])
        restored = solace.Settings(self.root)
        for key in ('snow', 'wallpaper', 'theme', 'custom_color', 'menu_opacity'):
            self.assertEqual(restored.get(key), saved[key])
        self.assertNotIn('synenter', restored.data)
        self.assertNotIn('in_game_ui', restored.data)

    def test_state_migration_copies_settings_and_photos_without_runtime_or_original_writes(self):
        from PIL import Image
        legacy = self.root / ('Syn' + 'tax')
        legacy.mkdir()
        image = BytesIO()
        Image.new('RGB', (2, 2), '#99c1f1').save(image, format='PNG')
        photo = 'saved-12345678.png'
        (legacy / 'wallpapers').mkdir()
        (legacy / 'wallpapers' / photo).write_bytes(image.getvalue())
        rows = [{'name': 'FIntCameraFarZPlane', 'value': '250'}]
        saved = {'snow': True, 'wallpaper': photo, 'wallpaper_name': 'Saved photo',
            'theme': 'ocean', 'LockF': False, 'f': rows, 'synenter': True,
            'saved_presets': [{'id': 'saved-preset', 'name': 'Saved preset', 'rows': rows}]}
        solace.atomic_json(legacy / 'status.json', saved)
        store = solace.ExternalSettings(legacy)
        store.update(acknowledged=True, enabled=True, world={'writes': False})
        solace.atomic_json(legacy / 'external' / 'runtime.json', {'pid': 1234})
        solace.atomic_json(legacy / 'external' / 'offsets' / 'stale.json', {'unused': True})
        before = {path.relative_to(legacy): path.read_bytes() for path in legacy.rglob('*') if path.is_file()}
        with patch.object(solace.sys, 'platform', 'linux'), patch.dict(solace.os.environ, {'XDG_CONFIG_HOME': str(self.root)}):
            migrated = solace.data_directory()
            self.assertEqual(migrated, self.root / 'Solace')
            self.assertEqual(solace.data_directory(), migrated)
        settings = solace.Settings(migrated)
        self.assertTrue(settings.get('snow'))
        self.assertEqual(settings.get('wallpaper'), photo)
        self.assertEqual(settings.get('wallpaper_name'), 'Saved photo')
        self.assertFalse(settings.get('LockF'))
        self.assertEqual(settings.get('f')[0]['name'], rows[0]['name'])
        self.assertEqual(settings.get('saved_presets')[0]['name'], 'Saved preset')
        self.assertEqual(settings.get('saved_presets')[0]['rows'][0]['value'], '250')
        self.assertEqual((migrated / 'wallpapers' / photo).read_bytes(), image.getvalue())
        self.assertTrue(solace.ExternalSettings(migrated).read()['acknowledged'])
        self.assertFalse(solace.ExternalSettings(migrated).read()['world']['writes'])
        self.assertFalse((migrated / 'external' / 'runtime.json').exists())
        self.assertFalse((migrated / 'external' / 'offsets').exists())
        self.assertEqual(before, {path.relative_to(legacy): path.read_bytes() for path in legacy.rglob('*') if path.is_file()})

    def test_existing_solace_profile_wins_and_windows_uses_localappdata(self):
        solace.atomic_json(self.root / ('Syn' + 'tax') / 'status.json', {'snow': True})
        solace.atomic_json(self.root / 'Solace' / 'status.json', {'snow': False})
        with patch.object(solace.sys, 'platform', 'win32'), patch.dict(solace.os.environ, {'LOCALAPPDATA': str(self.root)}):
            directory = solace.data_directory()
        self.assertEqual(directory, self.root / 'Solace')
        self.assertFalse(solace.Settings(directory).get('snow'))

    def test_failed_migration_leaves_destination_retryable(self):
        solace.atomic_json(self.root / ('Syn' + 'tax') / 'status.json', {'snow': True})
        with patch.object(solace.sys, 'platform', 'linux'), patch.dict(solace.os.environ, {'XDG_CONFIG_HOME': str(self.root)}):
            with patch.object(solace.shutil, 'copy2', side_effect=OSError('Fixture failure')):
                with self.assertRaises(OSError):
                    solace.data_directory()
            self.assertFalse((self.root / 'Solace').exists())
            self.assertEqual(solace.data_directory(), self.root / 'Solace')
        self.assertTrue(solace.Settings(self.root / 'Solace').get('snow'))


if __name__ == '__main__':
    unittest.main()
