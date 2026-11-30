import ast
import copy
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import solace


def fixture_profile():
    tree = ast.parse(Path(solace.__file__).read_text(encoding='utf-8'))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
        and node.name == 'run_tests')
    assignment = next(node for node in function.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'EXTERNAL_FIXTURE_PROFILE'
            for target in node.targets))
    return ast.literal_eval(assignment.value)


class ExternalVersionTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = fixture_profile()

    def headers(self, metadata):
        external = '\n'.join([metadata, *(f'namespace {group} {{'
            + ''.join(f'uintptr_t {name}=0x{value:x};' for name, value in fields.items())
            + '}' for group, fields in self.profile['offsets'].items())])
        theo = metadata + '\nnamespace FFlags { uintptr_t First=0x2000; }'
        return external, theo

    def test_embedded_suffixed_and_overlong_versions_are_not_partial_matches(self):
        version = self.profile['version']
        malformed = (version + 'z', version + '-backup', version + '_backup',
            'prefix-' + version, 'prefix_' + version, 'version-' + 'f' * 65,
            'version-' + 'a' * 7)
        for metadata in malformed:
            with self.subTest(metadata=metadata):
                external, theo = self.headers('// ' + metadata)
                with self.assertRaisesRegex(ValueError, 'External version ambiguous'):
                    solace.parse_external_profile(external)
                document = solace.parse_theo(theo)
                self.assertEqual(document['version'], '')
                self.assertFalse(solace.matches_identity(document, {'version': version}))

    def test_complete_comment_version_tokens_preserve_bounds_and_hex_case(self):
        for version in ('version-deadbeef', self.profile['version'], 'version-' + 'A' * 64):
            for metadata in ('// Roblox Version: ' + version, '/* [' + version + '] */'):
                with self.subTest(metadata=metadata):
                    external, theo = self.headers(metadata)
                    self.assertEqual(solace.parse_external_profile(external)['version'], version.lower())
                    self.assertEqual(solace.parse_theo(theo)['version'], version.lower())

    def test_invalid_mentions_do_not_shadow_the_valid_version(self):
        version = self.profile['version']
        external, theo = self.headers('// version-deadbeef-backup\n// ' + version)
        self.assertEqual(solace.parse_external_profile(external)['version'], version)
        self.assertEqual(solace.parse_theo(theo)['version'], version)

    def test_provider_json_preserves_the_declared_roblox_version(self):
        document = {'Roblox Version': self.profile['version'], 'Offsets': self.profile['offsets']}
        self.assertEqual(solace.parse_external_profile(json.dumps(document)),
            solace.validate_external_profile(self.profile))
        document['Roblox Version'] = 'version-deadbeef'
        self.assertEqual(solace.parse_external_profile(json.dumps(document))['version'], 'version-deadbeef')

    def test_provider_json_requires_version_and_complete_typed_offsets(self):
        for version, offsets in [(None, self.profile['offsets']), ('version-unknown', self.profile['offsets']),
                (self.profile['version'], {}), (self.profile['version'], [])]:
            with self.subTest(version=version, offsets=type(offsets).__name__), self.assertRaises(ValueError):
                solace.parse_external_profile(json.dumps({'Roblox Version': version, 'Offsets': offsets}))
        document = {'Roblox Version': self.profile['version'], 'Offsets': copy.deepcopy(self.profile['offsets'])}
        document['Offsets']['Instance']['Parent'] = True
        with self.assertRaisesRegex(ValueError, 'Invalid external offset'):
            solace.parse_external_profile(json.dumps(document))

    def test_header_failure_recovers_only_from_same_version_json(self):
        version = self.profile['version']
        document = json.dumps({'Roblox Version': version, 'Offsets': self.profile['offsets']})
        calls = []

        def fetch(address, *args, **kwargs):
            calls.append(address)
            response = solace.requests.Response()
            response.status_code = 404 if address.endswith('.hpp') else 200
            response._content = b'missing' if response.status_code == 404 else document.encode('utf-8')
            response._content_consumed = True
            response.url = address
            return response

        with tempfile.TemporaryDirectory() as directory:
            store = solace.ExternalProfileStore(directory, get=fetch)
            self.addCleanup(store.close)
            self.assertEqual(store.document(version), solace.validate_external_profile(self.profile))
            self.assertEqual(calls, [f'https://offsets.imtheo.lol/{version}/offsets.hpp',
                f'https://offsets.imtheo.lol/{version}/offsets.json'])
            self.assertTrue((store.directory / (version + '.json')).is_file())

    def test_wrong_version_json_never_becomes_a_current_profile(self):
        version = self.profile['version']
        calls = []

        def fetch(address, *args, **kwargs):
            calls.append(address)
            response = solace.requests.Response()
            response.status_code = 200
            response._content = json.dumps({'Roblox Version': 'version-deadbeef',
                'Offsets': self.profile['offsets']}).encode('utf-8')
            response._content_consumed = True
            return response

        with tempfile.TemporaryDirectory() as directory:
            store = solace.ExternalProfileStore(directory, get=fetch)
            self.addCleanup(store.close)
            with self.assertRaisesRegex(ValueError, 'Offsets unavailable for Roblox ' + version):
                store.document(version)
            self.assertEqual(len(calls), 2)
            self.assertTrue(all('/' + version + '/' in address for address in calls))
            self.assertEqual(store.cached, {})
            self.assertFalse(store.directory.exists())

    def test_background_cache_cannot_return_a_different_roblox_version(self):
        response = solace.requests.Response()
        response.status_code = 200
        response._content = self.headers(self.profile['version'])[0].encode('utf-8')
        response._content_consumed = True
        get = Mock(return_value=response)
        wrong = copy.deepcopy(self.profile)
        wrong['version'] = 'version-deadbeef'
        with tempfile.TemporaryDirectory() as directory:
            store = solace.ExternalProfileStore(directory, get=get)
            self.addCleanup(store.close)
            store.cached[self.profile['version']] = wrong
            self.assertEqual(store.document(self.profile['version'], background=True)['version'],
                self.profile['version'])
            get.assert_called_once()


class ExternalSessionOffsetTests(unittest.TestCase):
    def setUp(self):
        self.profile = fixture_profile()
        self.profile['version'] = 'version-' + uuid.uuid4().hex
        self.persistent = tempfile.TemporaryDirectory()
        self.addCleanup(self.persistent.cleanup)

    def store(self, get=None):
        store = solace.ExternalProfileStore(self.persistent.name, get=get)
        self.addCleanup(store.close)
        return store

    def response(self):
        response = solace.requests.Response()
        response.status_code = 200
        response._content = json.dumps(self.profile).encode('utf-8')
        response._content_consumed = True
        return response

    def test_detected_version_download_uses_an_isolated_system_temp_directory(self):
        get = Mock(side_effect=lambda *args, **kwargs: self.response())
        store = self.store(get)
        profile = store.document(self.profile['version'])
        self.assertEqual(profile, self.profile)
        self.assertEqual(store.directory.parent.parent, Path(tempfile.gettempdir()))
        self.assertFalse(store.directory.is_relative_to(Path(self.persistent.name)))
        self.assertTrue((store.directory / (profile['version'] + '.json')).is_file())
        self.assertFalse((Path(self.persistent.name) / 'external' / 'offsets').exists())
        self.assertEqual(get.call_args.args[0],
            solace.EXTERNAL_OFFSET_URL.rsplit('/', 1)[0] + '/' + profile['version'] + '/offsets.hpp')
        self.assertEqual(store.document(profile['version']), profile)
        get.assert_called_once()

    def test_restarted_session_ignores_previous_and_persistent_offsets(self):
        first = self.store(Mock(side_effect=lambda *args, **kwargs: self.response()))
        first.document(self.profile['version'])
        legacy = Path(self.persistent.name) / 'external' / 'offsets' / (self.profile['version'] + '.json')
        solace.atomic_json(legacy, self.profile)
        get = Mock(side_effect=solace.requests.ConnectionError('offline'))
        second = self.store(get)
        self.assertNotEqual(first.directory, second.directory)
        with self.assertRaises(solace.requests.ConnectionError):
            second.document(self.profile['version'])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(second.cached, {})
        self.assertFalse(second.directory.exists())

    def test_close_removes_only_session_files_and_rejects_further_use(self):
        marker = Path(self.persistent.name) / 'settings.json'
        marker.write_text('{}', encoding='utf-8')
        store = self.store(Mock(side_effect=lambda *args, **kwargs: self.response()))
        store.document(self.profile['version'])
        root = store.directory.parent
        self.assertTrue(root.is_dir())
        store.close()
        store.close()
        self.assertFalse(root.exists())
        self.assertEqual(marker.read_text(encoding='utf-8'), '{}')
        self.assertEqual(store.cached, {})
        for operation in (lambda: store.document(self.profile['version']), lambda: store.save(self.profile)):
            with self.assertRaisesRegex(RuntimeError, 'Download cancelled'):
                operation()
        self.assertFalse(root.exists())

    def test_close_during_download_cannot_recreate_session_files(self):
        entered = threading.Event()
        release = threading.Event()

        def fetch(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise RuntimeError('Fixture wait expired')
            return self.response()

        store = self.store(fetch)
        store.save(self.profile)
        root = store.directory.parent
        pending = None
        try:
            self.assertEqual(store.document(self.profile['version'], background=True), self.profile)
            self.assertTrue(entered.wait(2))
            with store.lock:
                pending = store.pending[self.profile['version']]
            store.close()
            self.assertFalse(root.exists())
        finally:
            release.set()
            if pending is not None:
                with self.assertRaisesRegex(RuntimeError, 'Download cancelled'):
                    pending.result(timeout=3)
        self.assertFalse(root.exists())
        self.assertEqual(store.cached, {})

    def test_engine_cleanup_failure_still_removes_temp_offsets(self):
        engine = solace.ExternalEngine(self.persistent.name)
        self.addCleanup(engine.profiles.close)
        engine.profiles.save(self.profile)
        root = engine.profiles.directory.parent
        engine.memory = Mock()
        engine.memory.close.side_effect = OSError('Fixture cleanup failed')
        with self.assertRaisesRegex(OSError, 'Fixture cleanup failed'):
            engine.shutdown()
        self.assertFalse(root.exists())


class ExternalGeometryRegressionTests(unittest.TestCase):
    @staticmethod
    def transform(rotation, value, inverse=False):
        return tuple(sum(rotation[column * 3 + row if inverse else row * 3 + column] * value[column]
            for column in range(3)) for row in range(3))

    @staticmethod
    def clip(matrix, position):
        if not solace.ExternalGeometry.valid(matrix, 16) or not solace.ExternalGeometry.valid(position):
            return None
        vector = (*position, 1.)
        return tuple(sum(matrix[row * 4 + column] * vector[column] for column in range(4)) for row in (0, 1, 3))

    def reference_box(self, matrix, corners, size):
        lines = []
        for first, second in solace.EXTERNAL_BOX_EDGES:
            a, b = self.clip(matrix, corners[first]), self.clip(matrix, corners[second])
            if not a or not b or max(a[2], b[2]) < .001:
                continue
            if min(a[2], b[2]) < .001:
                fraction = (.001 - a[2]) / (b[2] - a[2])
                near = tuple(left + fraction * (right - left) for left, right in zip(a, b))
                a, b = (near, b) if a[2] < .001 else (a, near)
            points = tuple(((value[0] / value[2] + 1) * size[0] / 2,
                (1 - value[1] / value[2]) * size[1] / 2) for value in (a, b))
            line = solace.ExternalGeometry.clip_line(*points, size)
            if line:
                lines.append(line)
        points = [point for line in lines for point in line]
        if not points:
            return None
        bounds = (min(point[0] for point in points), min(point[1] for point in points),
            max(point[0] for point in points), max(point[1] for point in points))
        return bounds if bounds[2] - bounds[0] >= 2 and bounds[3] - bounds[1] >= 2 else None

    def test_rotations_preserve_forward_and_inverse_transforms(self):
        rng = random.Random(2411)
        for unused in range(200):
            angle = rng.uniform(-math.pi, math.pi)
            rotation = (math.cos(angle), 0., math.sin(angle), 0., 1., 0.,
                -math.sin(angle), 0., math.cos(angle))
            value = tuple(rng.uniform(-1000, 1000) for axis in range(3))
            for inverse in (False, True):
                self.assertEqual(solace.ExternalGeometry.transform(rotation, value, inverse),
                    self.transform(rotation, value, inverse))

    def test_rotated_body_corners_preserve_previous_bounds(self):
        rng = random.Random(1125)
        for unused in range(40):
            angle = rng.uniform(-math.pi, math.pi)
            part = {'position': tuple(rng.uniform(-50, 50) for axis in range(3)),
                'rotation': (math.cos(angle), 0., math.sin(angle), 0., 1., 0.,
                    -math.sin(angle), 0., math.cos(angle)),
                'size': tuple(rng.uniform(.1, 8) for axis in range(3))}
            expected = tuple(tuple(a + b for a, b in zip(part['position'], self.transform(part['rotation'],
                tuple(part['size'][axis] * (.5 if index & (1 << axis) else -.5) for axis in range(3)))))
                for index in range(8))
            self.assertEqual(solace.ExternalGeometry.corners(part), expected)

    def test_boxes_match_reference_across_viewport_and_near_plane(self):
        rng = random.Random(601)
        matrix = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 1., 0.)
        for unused in range(100):
            angle = rng.uniform(-math.pi, math.pi)
            part = {'position': (rng.uniform(-8, 8), rng.uniform(-8, 8), rng.uniform(-2, 8)),
                'rotation': (math.cos(angle), 0., math.sin(angle), 0., 1., 0.,
                    -math.sin(angle), 0., math.cos(angle)), 'size': (2., 4., 1.5)}
            corners = solace.ExternalGeometry.corners(part)
            self.assertEqual(solace.ExternalGeometry.box(matrix, corners, (800, 600)),
                self.reference_box(matrix, corners, (800, 600)))

    def test_invalid_projection_inputs_remain_rejected(self):
        matrix = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.)
        corners = ((0., 0., 0.),) * 8
        self.assertIsNone(solace.ExternalGeometry.box((math.nan,) + matrix[1:], corners, (800, 600)))
        self.assertIsNone(solace.ExternalGeometry.box(matrix, corners[:7], (800, 600)))
        self.assertIsNone(solace.ExternalGeometry.project(matrix, (math.inf, 0, 0), (800, 600)))


class ExternalStandaloneTests(unittest.TestCase):
    @staticmethod
    def dispatch(arguments):
        tree = ast.parse(Path(solace.__file__).read_text(encoding='utf-8'))
        guard = next(node for node in reversed(tree.body) if isinstance(node, ast.If)
            and ast.unparse(node.test) == "__name__ == '__main__'")
        namespace = vars(solace).copy()
        namespace['__name__'] = '__main__'
        namespace['main'] = Mock()
        namespace['run_external_standalone'] = Mock(return_value=17)
        namespace['run_external'] = Mock(return_value=19)
        with patch.object(sys, 'argv', ['solace.py', *arguments]):
            try:
                exec(compile(ast.Module(body=guard.body, type_ignores=[]), solace.__file__, 'exec'), namespace)
            except SystemExit as result:
                namespace['exit_code'] = result.code
        return namespace

    def test_external_argument_opens_main_external_tab(self):
        state = self.dispatch(['--external'])
        state['run_external_standalone'].assert_not_called()
        state['main'].assert_called_once_with(initial_page='external')
        state['run_external'].assert_not_called()
        self.assertNotIn('exit_code', state)

    def test_companion_arguments_keep_parent_and_stop_path(self):
        state = self.dispatch(['--external-companion', 'fixture', '1234', 'fixture.stop'])
        state['run_external'].assert_called_once_with('fixture', 1234, 'fixture.stop')
        state['run_external_standalone'].assert_not_called()
        state['main'].assert_not_called()
        self.assertEqual(state['exit_code'], 19)

    def test_malformed_companion_does_not_start_ui(self):
        for arguments in (['--external-companion'], ['--external-companion', 'fixture', 'bad', 'stop']):
            state = self.dispatch(arguments)
            self.assertEqual(state['exit_code'], 1)
            state['run_external'].assert_not_called()
            state['main'].assert_not_called()

    def test_plain_launch_still_uses_main(self):
        state = self.dispatch([])
        state['main'].assert_called_once_with()
        state['run_external_standalone'].assert_not_called()

    def test_standalone_defers_first_launch_acceptance_to_ui(self):
        with tempfile.TemporaryDirectory(prefix='solace-external-test-') as directory:
            with patch.object(solace.sys, 'platform', 'win32'), \
                patch.object(solace, 'main', return_value=0) as run:
                self.assertEqual(solace.run_external_standalone(directory), 0)
            self.assertFalse(solace.ExternalSettings(directory).path.exists())
            run.assert_called_once_with(initial_page='external', directory=directory)

class ExternalCoordinationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='solace-external-test-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.store = solace.ExternalSettings(self.root)
        self.store.update(acknowledged=True, enabled=True, theme='ocean')
        self.runtime = {'pid': 1234, 'session': 'a' * 32, 'standalone': True, 'created': solace.time.time()}

    def manager(self):
        manager = solace.ExternalManager(self.root, solace.__file__)
        manager.supported = Mock(return_value=True)
        return manager

    def test_main_startup_adopts_without_disabling_or_spawning(self):
        with patch.object(solace.ExternalManager, 'supported', return_value=True), \
            patch.object(solace, 'external_runtime', return_value=self.runtime), \
            patch.object(solace.subprocess, 'Popen') as spawn:
            app = solace.Api(self.root)
            try:
                self.assertTrue(app.settings.get('external_enabled'))
                self.assertTrue(self.store.read()['enabled'])
                app.external.start_if_enabled()
                self.assertTrue(app.external.status()['running'])
                self.assertEqual(app.external.session, self.runtime['session'])
                self.assertEqual(app.external.channel.commands(), [])
                spawn.assert_not_called()
            finally:
                app.shutdown()
        self.assertTrue(self.store.read()['enabled'])
        self.assertFalse((self.store.path.parent / 'session.stop').exists())

    def test_adoption_keeps_html_state_settings_and_commands_on_same_session(self):
        channel = solace.ExternalUiChannel(self.root, self.runtime['session'])
        channel.publish_state({'state': 'ready', 'entities': [{'id': 17, 'display': 'Fixture'}], 'selected': 17}, True)
        solace.atomic_json(self.store.path.parent / 'status.json', {**self.runtime,
            'state': 'ready', 'players': 1, 'message': 'Roblox connected'})
        manager = self.manager()
        with patch.object(solace, 'external_runtime', return_value=self.runtime), \
            patch.object(solace.subprocess, 'Popen') as spawn:
            manager.start_if_enabled()
            self.assertEqual(manager.status()['players'], 1)
            view = manager.view()
            self.assertEqual(view['data']['snapshot']['players'][0]['id'], 17)
            self.assertEqual(manager.channel.session, channel.session)
            self.assertEqual(channel.commands(), [])
            manager.command('select', {'id': 17})
            self.assertEqual(channel.commands(), [('select', {'id': 17})])
            manager.set_setting('esp.names', False)
            self.assertFalse(self.store.read()['esp']['names'])
            spawn.assert_not_called()

    def test_missing_runtime_reports_a_hidden_menu(self):
        manager = self.manager()
        with patch.object(solace, 'external_runtime', return_value={}):
            self.assertFalse(manager.view()['data']['snapshot']['menu_open'])
        self.assertFalse(solace.ExternalUiChannel(self.root, 'b' * 32).state()['menu_open'])

    def test_shutdown_does_not_stop_a_promoted_owned_process(self):
        manager = self.manager()
        process = manager.process = Mock(pid=1234)
        process.poll.return_value = None
        manager.session = self.runtime['session']
        with patch.object(solace, 'external_runtime', return_value=self.runtime):
            manager.shutdown()
        process.wait.assert_not_called()
        process.terminate.assert_not_called()
        process.kill.assert_not_called()
        self.assertFalse(manager.stop_path.exists())
        self.assertIsNone(manager.process)

    def test_explicit_disable_still_disables_adopted_standalone(self):
        manager = self.manager()
        manager.active = True
        with patch.object(solace, 'external_runtime', return_value=self.runtime):
            manager.status()
            manager.configure(False)
        self.assertFalse(self.store.read()['enabled'])
        self.assertTrue(self.store.read()['acknowledged'])

    def test_standalone_request_promotes_existing_shared_instance(self):
        instance = MagicMock(primary=False)
        path = self.store.path.parent / 'runtime.json'
        solace.atomic_json(path, {**self.runtime, 'standalone': False})
        previous = path.read_bytes()
        with patch.object(solace, 'SingleInstance', return_value=instance) as acquire, \
            patch.object(solace, 'external_runtime', return_value={**self.runtime, 'standalone': False}):
            runtime = solace.ExternalRuntime(self.root, standalone=True)
            self.assertFalse(runtime.primary)
            runtime.close()
        acquire.assert_called_once_with(self.store.path.parent / 'instance')
        claim = solace.config_json((self.store.path.parent / 'standalone.json').read_bytes())
        self.assertEqual(claim, {'pid': 1234, 'session': self.runtime['session']})
        self.assertEqual(path.read_bytes(), previous)
        instance.close.assert_called_once()

    def test_matching_promotion_is_visible_before_owner_polls(self):
        solace.atomic_json(self.store.path.parent / 'runtime.json', {**self.runtime, 'standalone': False})
        solace.atomic_json(self.store.path.parent / 'standalone.json', {'pid': 1234, 'session': self.runtime['session']})
        with patch.object(solace.sys, 'platform', 'win32'), patch.object(solace, 'parent_alive', return_value=True):
            self.assertTrue(solace.external_runtime(self.root)['standalone'])
        solace.atomic_json(self.store.path.parent / 'standalone.json', {'pid': 1234, 'session': 'b' * 32})
        with patch.object(solace.sys, 'platform', 'win32'), patch.object(solace, 'parent_alive', return_value=True):
            self.assertFalse(solace.external_runtime(self.root)['standalone'])

    def test_standalone_waits_for_a_closing_owner_to_release_guard(self):
        first = MagicMock(primary=False)
        replacement = MagicMock(primary=True)
        with patch.object(solace, 'SingleInstance', side_effect=[first, replacement]), \
            patch.object(solace, 'external_runtime', return_value={}), patch.object(solace.time, 'sleep'):
            runtime = solace.ExternalRuntime(self.root, standalone=True)
            self.assertTrue(runtime.primary)
            first.close.assert_called_once()
            replacement.listen.assert_called_once()
            runtime.close()
        replacement.close.assert_called_once()

    def test_stale_or_dead_runtime_is_not_adopted(self):
        path = self.store.path.parent / 'runtime.json'
        solace.atomic_json(path, {**self.runtime, 'created': solace.time.time() - 6})
        with patch.object(solace.sys, 'platform', 'win32'), patch.object(solace, 'parent_alive', return_value=True):
            self.assertEqual(solace.external_runtime(self.root), {})
        solace.atomic_json(path, self.runtime)
        with patch.object(solace.sys, 'platform', 'win32'), patch.object(solace, 'parent_alive', return_value=False):
            self.assertEqual(solace.external_runtime(self.root), {})
        solace.atomic_json(path, {**self.runtime, 'closing': True})
        with patch.object(solace.sys, 'platform', 'win32'), patch.object(solace, 'parent_alive', return_value=True):
            self.assertEqual(solace.external_runtime(self.root), {})

    def test_simultaneous_main_initialization_and_standalone_keep_enabled(self):
        def read_runtime(directory):
            try:
                return solace.config_json((Path(directory) / 'external' / 'runtime.json').read_bytes())
            except OSError:
                return {}
        barrier = threading.Barrier(2)
        errors = []
        runtime_holder = []
        manager = self.manager()
        def initialize():
            try:
                barrier.wait(2)
                manager.initialize(False)
            except Exception as error:
                errors.append(error)
        with patch.object(solace, 'SingleInstance', return_value=MagicMock(primary=True)), \
            patch.object(solace, 'external_runtime', side_effect=read_runtime):
            thread = threading.Thread(target=initialize)
            thread.start()
            barrier.wait(2)
            runtime_holder.append(solace.ExternalRuntime(self.root, standalone=True))
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertFalse(errors)
            self.assertTrue(self.store.read()['enabled'])
            runtime_holder[0].close()


if __name__ == '__main__':
    unittest.main()
