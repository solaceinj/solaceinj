from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import MagicMock, Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import solace


class ExternalLaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.request = self.root / 'launch-page.json'
        self.app = Mock()
        self.app.lock = threading.RLock()
        self.app._closing = False
        self.app._background = False
        self.app._main_window_shown = False
        self.app.settings.get.return_value = False
        self.app.settings.preferences.return_value = {"snow": False}
        self.window = MagicMock()
        self.window.events.loaded.wait.return_value = True
        self.instance = Mock(primary=True)
        self.after_start = lambda: None
        self.webview = types.SimpleNamespace(create_window=Mock(return_value=self.window), start=self.start)
        self.mocks = {}
        for name, arguments in {
            'SingleInstance': {'return_value': self.instance},
            'Api': {'return_value': self.app},
            'configure_logging': {},
            'render_html': {'return_value': 'html'},
            'prepare_wine_webview': {},
            'set_window_layout': {},
        }.items():
            item = patch.object(solace, name, **arguments)
            self.mocks[name] = item.start()
            self.addCleanup(item.stop)
        item = patch.dict(sys.modules, {'webview': self.webview})
        item.start()
        self.addCleanup(item.stop)

    def start(self, callback, **arguments):
        callback()
        self.after_start()

    def test_external_initial_page_preserves_directory_and_preferences(self):
        solace.main(initial_page='external', directory=self.root)
        self.mocks['Api'].assert_called_once_with(self.root, background=False)
        self.mocks['SingleInstance'].assert_called_once_with(self.root)
        self.mocks['configure_logging'].assert_called_once_with(self.root)
        self.assertEqual(self.mocks['render_html'].call_args.kwargs, {'initial_page': 'external'})
        self.window.run_js.assert_called_once_with('switchPage("external");')
        self.assertFalse(self.request.exists())
        self.assertFalse(solace.ExternalSettings(self.root).path.exists())
        self.window.show.assert_called_once()
        self.app.shutdown.assert_called_once()

    def test_plain_launch_keeps_default_page(self):
        solace.main(directory=self.root)
        self.assertEqual(self.mocks['render_html'].call_args.kwargs, {'initial_page': 'external'})
        self.window.run_js.assert_called_once_with('switchPage("external");')
        self.assertFalse(self.request.exists())

    def test_desktop_launch_uses_solace_title_and_starts_no_menu(self):
        solace.main(directory=self.root)
        self.assertEqual(self.webview.create_window.call_args.args[0], 'Solace ' + solace.DISPLAY_VERSION)
        self.assertNotIn('in_game', self.app._mock_children)
        self.app.start.assert_called_once()

    def test_external_request_switches_existing_application(self):
        secondary = Mock(primary=False)
        self.mocks['SingleInstance'].side_effect = [self.instance, secondary]

        def existing():
            solace.main(initial_page='external', directory=self.root)
            self.assertTrue(self.request.exists())
            self.instance.listen.call_args.args[0]()

        self.after_start = existing
        solace.main(initial_page='flags', directory=self.root)
        self.assertEqual(self.mocks['SingleInstance'].call_args_list, [call(self.root), call(self.root)])
        self.mocks['Api'].assert_called_once()
        self.webview.create_window.assert_called_once()
        self.window.run_js.assert_called_once_with('switchPage("external");')
        self.app.desktop.restore.assert_called_once()
        secondary.close.assert_called_once()
        self.assertFalse(self.request.exists())

    def test_stale_page_request_is_discarded(self):
        solace.atomic_json(self.request, {'page': 'external', 'created': solace.time.time() - 60})
        solace.main(initial_page='flags', directory=self.root)
        self.window.run_js.assert_not_called()
        self.assertFalse(self.request.exists())

    def test_invalid_page_request_does_not_block_restore(self):
        def invalid():
            solace.atomic_json(self.request, {'page': 'external', 'created': 'invalid'})
            self.instance.listen.call_args.args[0]()

        self.after_start = invalid
        solace.main(initial_page='flags', directory=self.root)
        self.window.run_js.assert_not_called()
        self.app.desktop.restore.assert_called_once()
        self.assertFalse(self.request.exists())


class ExternalInitialPageTests(unittest.TestCase):
    def test_render_html_selects_only_supported_initial_page(self):
        self.assertIn('window.solaceInitialPage = "external";', solace.render_html())
        for page, expected in (('external', 'external'), ('lua', 'lua'), ('flags', 'flags'), ('unsupported', 'external')):
            with self.subTest(page=page):
                html = solace.render_html(initial_page=page)
                self.assertIn('window.solaceInitialPage = "' + expected + '";', html)
                self.assertNotIn("window.solaceInitialPage = 'external';", html)


if __name__ == '__main__':
    unittest.main()
