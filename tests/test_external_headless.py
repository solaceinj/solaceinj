import ast
import contextlib
import ctypes
import importlib
import logging
import marshal
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import solace


class ExternalHeadlessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir='/tmp/opencode' if Path('/tmp/opencode').is_dir() else None)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = solace.ExternalSettings(self.root)
        self.config = self.store.update(enabled=True, acknowledged=True, world={'writes': False})
        self.now = 10.0
        self.frames = 0
        self.limit = 2
        self.after_wait = lambda: None
        self.foreground = 0
        self.runtime = Mock(primary=True, standalone=False, session='a' * 32,
            show=threading.Event(), closing=False)
        self.engine = Mock(stop=threading.Event())
        self.engine.snapshot.return_value = {'state': 'waiting'}
        self.channel = Mock()
        self.channel.commands.return_value = []
        self.channel.inspecting.return_value = False
        self.controller = Mock()
        self.overlay = Mock(handle=91)
        self.native = types.SimpleNamespace(user=Mock())
        self.native.user.PeekMessageW.return_value = False
        self.native.user.GetForegroundWindow.side_effect = lambda: self.foreground
        self.native.user.GetWindowThreadProcessId.side_effect = self.process_id
        self.native.user.GetCursorPos.side_effect = self.cursor
        self.native.user.MsgWaitForMultipleObjectsEx.side_effect = self.wait
        self.mocks = {}
        replacements = {
            'ExternalRuntime': {'return_value': self.runtime},
            'ExternalEngine': {'return_value': self.engine},
            'ExternalUiChannel': {'return_value': self.channel},
            'ExternalNativeInput': {'return_value': self.controller},
            'ExternalOverlay': {'return_value': self.overlay},
            'ExternalMenuWindow': {'side_effect': AssertionError('Unexpected menu')},
            'ExternalBackdrop': {'side_effect': AssertionError('Unexpected backdrop')},
            'external_windows_api': {'return_value': self.native},
            'external_preferences_lock': {'side_effect': lambda path: contextlib.nullcontext()},
            'external_window_rect': {'return_value': (100, 200, 800, 600)},
            'external_game_window': {'return_value': 0},
            'foreground_process': {'side_effect': self.process},
            'parent_alive': {'return_value': True},
            'render_external_surface': {'return_value': object()},
            'set_capture_protection': {'return_value': True},
        }
        for name, arguments in replacements.items():
            item = patch.object(solace, name, **arguments)
            self.mocks[name] = item.start()
            self.addCleanup(item.stop)
        for item in (patch.object(solace.sys, 'platform', 'win32'),
            patch.object(solace.time, 'monotonic', side_effect=lambda: self.now),
            patch.dict(sys.modules, {'dearpygui': None, 'dearpygui.dearpygui': None})):
            item.start()
            self.addCleanup(item.stop)

    def process_id(self, window, pointer):
        ctypes.cast(pointer, ctypes.POINTER(solace.wintypes.DWORD)).contents.value = 123 if window == 71 else 456
        return 1

    def cursor(self, pointer):
        point = ctypes.cast(pointer, ctypes.POINTER(solace.wintypes.POINT)).contents
        point.x, point.y = 140, 250
        return True

    def process(self):
        return self.foreground, 'robloxplayerbeta.exe' if self.foreground == 71 else 'fixture.exe'

    def wait(self, count, handles, milliseconds, mask, flags):
        self.assertGreaterEqual(milliseconds, 1)
        self.assertLessEqual(milliseconds, 84)
        self.now += milliseconds / 1000
        self.frames += 1
        self.after_wait()
        if self.frames >= self.limit:
            self.engine.stop.set()
        return 258

    def run_loop(self, **arguments):
        return solace.run_external(self.root, 77, **arguments)

    def ready(self):
        self.foreground = 71
        snapshot = {'state': 'ready', 'pid': 123, 'created': self.now}
        self.engine.snapshot.return_value = snapshot
        return snapshot

    def assert_closed(self):
        self.engine.shutdown.assert_called_once_with()
        self.runtime.close.assert_called_once_with()
        self.assertTrue(self.runtime.closing)

    def test_commands_publish_without_any_menu(self):
        self.runtime.show.set()
        self.channel.commands.side_effect = [[('refresh', {}), ('select', {'id': 17}),
            ('menu', {'visible': True})], []]
        logger = logging.getLogger('solace.external.' + str(solace.os.getpid()))
        handlers = list(logger.handlers)
        self.assertEqual(self.run_loop(), 0)
        self.engine.command.assert_has_calls([call('refresh'), call('select', id=17)])
        self.assertEqual(self.engine.command.call_count, 2)
        self.assertEqual(self.channel.publish_state.call_count, 2)
        for publication in self.channel.publish_state.call_args_list:
            self.assertIs(publication.args[1], False)
        self.assertFalse(self.runtime.show.is_set())
        self.assertEqual(self.store.read(), self.config)
        self.assertFalse(self.mocks['ExternalEngine'].call_args.args[1]['world']['writes'])
        self.assertEqual(logger.handlers, handlers)
        self.assertFalse(hasattr(solace, 'ExternalInterface'))
        for name in ('ExternalMenuWindow', 'ExternalBackdrop', 'ExternalOverlay'):
            self.mocks[name].assert_not_called()
        self.assert_closed()

    def test_acknowledgment_and_enabled_gate_runtime(self):
        for values in ({'acknowledged': False}, {'enabled': False, 'acknowledged': True}):
            with self.subTest(values=values):
                self.store.update(**values)
                self.assertEqual(self.run_loop(), 0)
                self.mocks['ExternalRuntime'].assert_not_called()
                self.mocks['ExternalEngine'].assert_not_called()

    def test_config_changes_repaint_existing_snapshot(self):
        snapshot = self.ready()
        self.limit = 10
        changed = []

        def update():
            if self.frames == 1:
                changed.append(self.store.update(theme='ocean', stream_proof=not self.config['stream_proof'], fps=15))

        self.after_wait = update
        self.assertEqual(self.run_loop(), 0)
        self.engine.configure.assert_called_once_with(changed[0])
        self.assertEqual(self.mocks['render_external_surface'].call_count, 2)
        self.assertEqual(self.overlay.draw.call_count, 2)
        self.assertEqual(self.mocks['set_capture_protection'].call_args_list,
            [call(91, self.config['stream_proof']), call(91, changed[0]['stream_proof'])])
        self.assertIs(self.mocks['render_external_surface'].call_args.args[0], snapshot)
        self.assertEqual(self.mocks['render_external_surface'].call_args.args[2:5], ((800, 600), (40, 50), False))
        self.engine.focus.assert_called_with(focused=True, inspect=False, editing=False,
            pid=123, size=(800, 600), cursor=(40, 50), blocked=False)
        self.overlay.close.assert_called_once()
        self.assert_closed()

    def test_background_inspection_keeps_context_without_rendering(self):
        self.ready()
        self.foreground = 72
        self.mocks['external_game_window'].return_value = 71
        self.channel.inspecting.return_value = True
        self.assertEqual(self.run_loop(), 0)
        self.engine.focus.assert_called_with(focused=False, inspect=True, editing=True,
            pid=123, size=(800, 600), cursor=(40, 50), blocked=True)
        self.controller.set_target.assert_called_with(0)
        self.mocks['ExternalOverlay'].assert_not_called()
        self.assert_closed()

    def test_empty_process_name_recovers_without_foreground_change(self):
        self.foreground = 71
        self.limit = 30
        self.mocks['external_game_window'].return_value = 71
        self.mocks['foreground_process'].side_effect = [(71, ''), (71, 'robloxplayerbeta.exe')]
        self.assertEqual(self.run_loop(), 0)
        self.assertEqual(self.mocks['foreground_process'].call_count, 2)
        self.assertTrue(self.engine.focus.call_args.kwargs['focused'])
        self.assertEqual(self.engine.focus.call_args.kwargs['pid'], 123)
        self.mocks['ExternalOverlay'].assert_not_called()
        self.assert_closed()

    def test_failed_process_name_retries_are_throttled_and_never_claim_focus(self):
        self.foreground = 71
        self.limit = 30
        self.mocks['external_game_window'].return_value = 71
        queried_at = []

        def unavailable():
            queried_at.append(self.now)
            return 71, ''

        self.mocks['foreground_process'].side_effect = unavailable
        self.assertEqual(self.run_loop(), 0)
        self.assertEqual(len(queried_at), 2)
        self.assertGreaterEqual(queried_at[1] - queried_at[0], 1)
        self.assertTrue(all(not item.kwargs['focused'] for item in self.engine.focus.call_args_list))
        self.mocks['ExternalOverlay'].assert_not_called()
        self.assert_closed()

    def test_successful_process_name_remains_cached(self):
        self.foreground = 71
        self.limit = 30
        self.assertEqual(self.run_loop(), 0)
        self.mocks['foreground_process'].assert_called_once_with()
        self.assertTrue(self.engine.focus.call_args.kwargs['focused'])
        self.assert_closed()

    def test_focus_loss_hides_existing_overlay(self):
        self.ready()
        self.mocks['external_game_window'].return_value = 71

        def unfocus():
            self.foreground = 72

        self.after_wait = unfocus
        self.assertEqual(self.run_loop(), 0)
        self.overlay.draw.assert_called_once()
        self.overlay.show.assert_called_with(False)
        self.controller.set_target.assert_called_with(0)
        self.overlay.close.assert_called_once()

    def test_unfresh_snapshots_never_create_overlay(self):
        for values in ({'created': 9.0}, {'pid': 999}, {'state': 'waiting'}):
            with self.subTest(values=values):
                self.engine.stop.clear()
                self.frames = 0
                self.ready().update(values)
                self.assertEqual(self.run_loop(), 0)
                self.mocks['ExternalOverlay'].assert_not_called()

    def test_stop_or_parent_closure_stops_promptly(self):
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                self.engine.stop.clear()
                self.runtime.reset_mock()
                self.engine.shutdown.reset_mock()
                self.frames = 0
                self.now = 10.0
                self.limit = 20
                self.mocks['parent_alive'].return_value = True
                stop = self.store.path.parent / 'session.stop'
                stop.unlink(missing_ok=True)

                def close():
                    if stopped:
                        stop.touch()
                    else:
                        self.mocks['parent_alive'].return_value = False

                self.after_wait = close
                self.assertEqual(self.run_loop(), 0)
                self.assertLess(self.now, 10.4)
                self.assertLess(self.frames, self.limit)
                self.assertTrue(any(item.kwargs.get('force') for item in self.runtime.update.call_args_list))
                self.assert_closed()

    def test_promotion_is_rechecked_before_owner_shutdown(self):
        self.mocks['parent_alive'].return_value = False
        (self.store.path.parent / 'session.stop').touch()

        def promote(now, force=False):
            if force:
                self.runtime.standalone = True
                return True
            return False

        self.runtime.update.side_effect = promote
        self.assertEqual(self.run_loop(), 0)
        self.assertEqual(self.channel.publish_state.call_count, 2)
        self.assertTrue(self.runtime.standalone)
        self.assert_closed()

    def test_duplicate_owner_does_not_start_engine(self):
        self.runtime.primary = False
        self.assertEqual(self.run_loop(), 0)
        self.mocks['ExternalEngine'].assert_not_called()
        self.runtime.publish.assert_not_called()
        self.runtime.close.assert_called_once()
        self.assertFalse(self.runtime.closing)
        self.assertEqual(self.store.read(), self.config)

    def test_native_quit_cleans_engine_and_owner(self):
        def quit_message(pointer, window, low, high, remove):
            ctypes.cast(pointer, ctypes.POINTER(solace.wintypes.MSG)).contents.message = 0x12
            return True

        self.native.user.PeekMessageW.side_effect = quit_message
        self.assertEqual(self.run_loop(), 0)
        self.channel.publish_state.assert_not_called()
        self.assert_closed()

    def test_wait_failure_publishes_error_and_cleans_overlay(self):
        self.ready()
        self.native.user.MsgWaitForMultipleObjectsEx.side_effect = None
        self.native.user.MsgWaitForMultipleObjectsEx.return_value = 0xFFFFFFFF
        self.assertEqual(self.run_loop(), 1)
        status = solace.config_json((self.store.path.parent / 'status.json').read_bytes())
        self.assertEqual(status['state'], 'error')
        self.assertEqual(status['session'], self.runtime.session)
        self.overlay.close.assert_called_once()
        self.assert_closed()

    def test_engine_cleanup_failure_still_closes_overlay_and_owner(self):
        self.ready()
        self.engine.shutdown.side_effect = RuntimeError('Fixture cleanup failed')
        self.assertEqual(self.run_loop(), 0)
        self.overlay.close.assert_called_once()
        self.assert_closed()


class ExternalPackageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir='/tmp/opencode' if Path('/tmp/opencode').is_dir() else None)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = 'value = 1\n'
        self.contents = {'ui.html': b'fixture', 'solace.ico': b'fixture', 'Solace.webp': b'fixture',
            'solace': marshal.dumps(compile(source, 'solace.py', 'exec'))}
        for name in ('ui.html', 'solace.ico', 'Solace.webp'):
            (self.root / name).write_bytes(self.contents[name])
        (self.root / 'solace.py').write_text(source, encoding='utf-8')
        self.modules = {name: None for name in ('pymem', 'pymem.process', 'pystray',
            'pystray._win32', 'PIL.Image', 'PIL.ImageOps', 'PIL.ImageColor')}
        self.archive = Mock()
        self.archive.toc = {name: None for name in ('ui.html', 'solace.ico', 'Solace.webp', 'solace',
            'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll',
            'webview/lib/runtimes/win-x64/native/webview2loader.dll')}
        self.archive.extract.side_effect = self.contents.__getitem__
        self.archive.open_embedded_archive.return_value = types.SimpleNamespace(toc=self.modules)
        self.reader = types.SimpleNamespace(CArchiveReader=Mock(return_value=self.archive))

    def verify(self):
        with patch('builtins.print'), patch.object(importlib, 'import_module', return_value=self.reader):
            solace.verify_package('fixture.exe', self.root)

    def test_package_contains_desktop_runtime(self):
        self.verify()

    def test_obsolete_menu_modules_are_rejected(self):
        for name in ('dearpygui', 'dearpygui.dearpygui', 'solace_ingame'):
            with self.subTest(name=name):
                self.modules[name] = None
                with self.assertRaises(AssertionError):
                    self.verify()
                del self.modules[name]

    def test_obsolete_menu_native_library_is_rejected(self):
        self.archive.toc['dearpygui/_dearpygui.pyd'] = None
        with self.assertRaises(AssertionError):
            self.verify()

    def test_build_excludes_native_menu_dependency(self):
        tree = ast.parse(Path(solace.__file__).read_text(encoding='utf-8'))
        build = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'build_windows')
        arguments = next(node.value for node in ast.walk(build) if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == 'args' for target in node.targets))
        pairs = [(left.value, right.value) for left, right in zip(arguments.elts, arguments.elts[1:])
            if isinstance(left, ast.Constant) and isinstance(right, ast.Constant)]
        self.assertIn(('--exclude-module', 'dearpygui'), pairs)
        self.assertIn(('--exclude-module', 'solace_ingame'), pairs)
        self.assertNotIn(('--collect-all', 'dearpygui'), pairs)
        self.assertNotIn('dearpygui', (ROOT / 'requirements.txt').read_text(encoding='utf-8').lower())


if __name__ == '__main__':
    unittest.main()
