import copy
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import solace


class OffsetAutoFallbackTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.identity = {'version': 'version-1234567890abcdef', 'timestamp': 1234,
            'image_size': 0x100000}
        self.process = SimpleNamespace(identity=copy.deepcopy(self.identity))
        self.local_document = {'schema': 1, 'source': 'local',
            'version': self.identity['version'], 'identity': copy.deepcopy(self.identity),
            'created': 1.0, 'flags': {'First': 0x2000},
            'layout': {'Pointer': 0x1100, 'ToFlag': 48, 'ToValue': 32}}

    def store(self, source='theo', on_source_change=None):
        get = Mock(side_effect=solace.requests.ConnectionError('offline'))
        return solace.OffsetStore(self.temporary.name, source, get,
            on_source_change=on_source_change), get

    def test_missing_theo_offsets_dump_once_and_switch_to_local(self):
        changed = Mock()
        store, get = self.store(on_source_change=changed)
        with patch.object(solace, 'EDumper') as dumper:
            dumper.return_value.dump.return_value = copy.deepcopy(self.local_document)
            result = store.document(self.identity, process=self.process)
            cached = store.document(self.identity, process=self.process)
        self.assertEqual(result, self.local_document)
        self.assertEqual(cached, self.local_document)
        self.assertEqual(store.source, 'local')
        changed.assert_called_once_with('local')
        dumper.assert_called_once_with(self.process, store.cancel)
        dumper.return_value.dump.assert_called_once_with({})
        self.assertEqual(get.call_count, 2)
        self.assertTrue((store.directory / 'latest.json').is_file())

    def test_theo_cache_is_used_before_dump_fallback(self):
        source = '\n'.join((self.identity['version'],
            'namespace FFlagList { uintptr_t Pointer=0x1100; }',
            'namespace FFlags { uintptr_t First=0x2000; }'))
        cached_theo = solace.parse_theo(source)
        store, _ = self.store()
        solace.atomic_json(store.directory / (self.identity['version'] + '.json'), cached_theo)
        with patch.object(solace, 'EDumper') as dumper:
            result = store.document(self.identity, process=self.process)
        self.assertEqual(result, cached_theo)
        self.assertEqual(store.source, 'theo')
        dumper.assert_not_called()

    def test_local_source_dumps_for_detected_process_without_cached_identity(self):
        changed = Mock()
        store, get = self.store('local', changed)
        with patch.object(solace, 'EDumper') as dumper:
            dumper.return_value.dump.return_value = copy.deepcopy(self.local_document)
            result = store.document(self.identity, process=self.process)
        self.assertEqual(result, self.local_document)
        self.assertEqual(store.source, 'local')
        changed.assert_not_called()
        dumper.assert_called_once_with(self.process, store.cancel)
        get.assert_not_called()

    def test_missing_theo_offsets_without_process_does_not_change_source(self):
        store, _ = self.store()
        with self.assertRaises(solace.requests.ConnectionError):
            store.document(self.identity)
        self.assertEqual(store.source, 'theo')

    def test_local_dump_identity_must_match_detected_process(self):
        store, _ = self.store()
        changed_process = SimpleNamespace(identity={**self.identity, 'timestamp': 4321})
        with patch.object(solace, 'EDumper') as dumper:
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                store.document(self.identity, process=changed_process)
        dumper.assert_not_called()

    def test_api_settings_reflect_automatic_local_selection(self):
        app = solace.Api(self.temporary.name)
        try:
            app.offset_store._get = Mock(side_effect=solace.requests.ConnectionError('offline'))
            log_id = app.log_id
            with patch.object(solace, 'EDumper') as dumper:
                dumper.return_value.dump.return_value = copy.deepcopy(self.local_document)
                app.offset_store.document(self.identity, process=self.process)
            self.assertEqual(app.get_state()['settings']['offset_source'], 'local')
            self.assertEqual(solace.config_json(app.settings.path.read_text())['offset_source'], 'local')
            self.assertEqual(app.log_id, log_id)
        finally:
            app.shutdown()


if __name__ == '__main__':
    unittest.main()
