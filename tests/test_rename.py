"""Regression classes from rename review 2. All transports are offline."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from riseon import bytes_format
from test_tooling import good, codes
from rename import rename as migration
from tooling_test_support import guard_user_wide_state


class RenameTests(unittest.TestCase):
    def test_moved_maintenance_script_and_its_callers_share_the_mapping(self):
        script = 'tools/test_utils_generator.py'
        files = {script: b'print("fixture")\n', script + '.meta': b'guid: 123\n',
                 'Core/Generator~/README.md': b'python -I tools/test_utils_generator.py --unity-data DATA --workdir WORK\n'
                    b'[check](../../tools/test_utils_generator.py)\n',
                 'tools/check.py': b'run("tools/test_utils_generator.py")\n',
                 '.github/workflows/check.yml': b'run: python tools/test_utils_generator.py\n',
                 'ThirdParty/README.md': b'tools/test_utils_generator.py\n',
                 'notes.txt': b'prefix_test_utils_generator.py test_utils_generator.py.bak\n'}
        after, _ = migration.plan(files, 'utils', {})
        target = 'tools/test_utility_generator.py'
        self.assertNotIn(script, after)
        self.assertEqual(after[target], files[script])
        self.assertEqual(after[target + '.meta'], files[script + '.meta'])
        command = after['Core/Generator~/README.md'].decode().splitlines()[0].split()[2]
        self.assertEqual(command, target)
        self.assertIn(command, after)
        for path in ('Core/Generator~/README.md', 'tools/check.py', '.github/workflows/check.yml'):
            self.assertNotIn(script.encode(), after[path])
            self.assertIn(target.encode(), after[path])
        self.assertEqual(after['ThirdParty/README.md'], files['ThirdParty/README.md'])
        self.assertIn(b'prefix_test_utils_generator.py', after['notes.txt'])
        dependent, _ = migration.plan({'README.md': files['Core/Generator~/README.md']}, 'data', {})
        self.assertIn(target.encode(), dependent['README.md'])

    def test_token_and_vendor_boundaries_preserve_behavior_and_guid(self):
        source = 'using RiseOn.Utils; namespace RiseOn.Propositions { class X { string x = "CollectionUtilsExtra"; object y = nameof(Propositions); void F() { CollectionUtils.F(); Unity.Notifications.X(); } } }'
        files = {'Runtime/Test.cs': source.encode(), 'Runtime/Test.cs.meta': b'guid: 123\r\n',
                 'Runtime/ThirdParty/Test.cs': source.encode(), 'CHANGELOG.md': b'# History\n\n## [1.0.0]\nOld CollectionUtils\n',
                 'Runtime/Vendor/Test.cs': source.encode()}
        after, changes = migration.plan(files, 'propositions', {})
        text = after['Runtime/Test.cs'].decode('utf-8-sig')
        self.assertIn('RiseOn.Utility', text)
        self.assertIn('nameof(Proposition)', text)
        self.assertIn('CollectionUtility.F()', text)
        self.assertIn('"CollectionUtilsExtra"', text)
        self.assertIn('Unity.Notifications.X()', text)
        self.assertEqual(bytes_format.inspect(after['Runtime/Test.cs']), [])
        for path in files.keys() - {'Runtime/Test.cs'}:
            self.assertEqual(after[path], files[path])
        self.assertTrue(all(set(c['rules']) <= migration.RULE_KINDS for c in changes))
        native = 'string x = "Unity.Notifications.Android"; string y = "namespace Unity.Notifications.iOS { }";'
        self.assertEqual(migration.csharp(native, 'notifications', 'Core/Generator~/Tests/Program.cs'), native)
        self.assertEqual(migration.markdown('Notifications uses Unity.Notifications.Android.', {}),
                         'Notification uses Unity.Notifications.Android.')

    def test_native_rules_and_dependent_ui_contracts_are_renamed(self):
        files = {
            'Runtime/Platforms/Android/consumer-rules.pro': b'-keep class com.riseon.friends.** { *; }\n',
            'Runtime/Decisions/Android/bootstrap.pro': b'-keep class com.riseon.bootstrapper.Decision { *; }\n',
            'Editor/DependentSettings.cs': bytes_format.canonical(
                b'class Settings { void Show() { Help("Open Bootstrapper settings"); } }'),
            'tools/process_support.py': b'Path(__file__).resolve().parents[2]/"Utils/tools"\n'
                b'raise RuntimeError("Data maintenance tools require Utils 6 tools. Clone Utils beside Data or set RISEON_UTILS_TOOLS.")\n',
            'tools/check.py': b'parser.add_argument("--utils", help="Local Utils/Core package")\n'
                b'load(args.utils); load(args.serializables)\n'
                b'load(repos/"Bootstrapper/tools/check.py")\n',
            'README.md': b'python check.py --utils ../Utils/Core --serializables ../Serializables\n'
        }
        after, changes = migration.plan(files, 'data', {})
        self.assertIn(b'com.riseon.friend', after['Runtime/Platforms/Android/consumer-rules.pro'])
        self.assertIn(b'com.riseon.bootstrap.Decision', after['Runtime/Decisions/Android/bootstrap.pro'])
        self.assertIn(b'Open Bootstrap settings', after['Editor/DependentSettings.cs'])
        self.assertIn(b'Utility/tools', after['tools/process_support.py'])
        self.assertIn(b'Clone Utility beside Data', after['tools/process_support.py'])
        self.assertIn(b'require Utility tools', after['tools/process_support.py'])
        self.assertIn(b'RISEON_UTILITY_TOOLS', after['tools/process_support.py'])
        self.assertNotIn(b'RISEON_UTILS_TOOLS', after['tools/process_support.py'])
        self.assertIn(b'"--utility"', after['tools/check.py'])
        self.assertIn(b'args.utility', after['tools/check.py'])
        self.assertIn(b'args.serialization', after['tools/check.py'])
        self.assertIn(b'Bootstrap/tools/check.py', after['tools/check.py'])
        self.assertIn(b'--utility ../Utility/Core --serialization ../Serialization', after['README.md'])
        self.assertEqual(migration.retired_native_tokens(after['Runtime/Platforms/Android/consumer-rules.pro']), [])
        self.assertEqual(migration.retired_native_tokens(after['Runtime/Decisions/Android/bootstrap.pro']), [])
        self.assertTrue(any('documentation' in c['rules'] or 'identifier' in c['rules'] for c in changes))

    def test_native_contract_detection_checks_qualified_classes_and_preserves_vendor_ids(self):
        stale = b'-keep class com.riseon.bootstrapper.Decision { *; }\n-keep class com.riseon.friends.** { *; }'
        self.assertEqual(migration.retired_native_tokens(stale),
                         ['com.riseon.bootstrapper', 'com.riseon.friends'])
        files = {'bridge' + suffix: stale for suffix in ['.pro', '.java', '.gradle', '.kts', '.kt', '.mm', '.swift', '.cpp', '.pbxproj', '.xcconfig', '.plist']}
        files['bridge.PRO'] = stale
        files['Editor/Settings.cs'] = bytes_format.canonical(
            b'class S { string help = "Open Bootstrapper settings"; string vendor = "Vendor.Bootstrapper"; }')
        files['CHANGELOG.md'] = b'Historical Bootstrapper release'
        files['ThirdParty/vendor.pro'] = stale
        after, _ = migration.plan(files, 'audio', {})
        for path in files:
            if path.startswith('bridge'):
                self.assertEqual(migration.retired_native_tokens(after[path]), [], path)
        self.assertIn(b'Vendor.Bootstrapper', after['Editor/Settings.cs'])
        owner_after, _ = migration.plan({'Editor/Settings.cs': files['Editor/Settings.cs']}, 'bootstrapper', {})
        self.assertIn(b'Vendor.Bootstrapper', owner_after['Editor/Settings.cs'])
        self.assertEqual(after['CHANGELOG.md'], files['CHANGELOG.md'])
        self.assertEqual(after['ThirdParty/vendor.pro'], stale)

    def test_markdown_links_follow_paths_and_identifier_heading_anchors(self):
        files = {'README.md': b'## Utils\n\n'
                 b'[Notifications](Runtime/Notifications/README.md)\n'
                 b'[Transitions](Runtime/Transitions/README.md)\n'
                 b'[Utils](#utils) [ColorUtils](Editor/Utils/README.md#colorutils)\n'}
        after, _ = migration.plan(files, 'scene', {})
        self.assertIn(b'[Notification](Runtime/Notifications/README.md)', after['README.md'])
        self.assertIn(b'[Transition](Runtime/Transitions/README.md)', after['README.md'])
        self.assertIn(b'## Utility\n', after['README.md'])
        self.assertIn(b'[Utility](#utility)', after['README.md'])
        self.assertIn(b'Editor/Utility/README.md#colorutility', after['README.md'])
        # A missing self-link target has no known transformed heading slug.
        self.assertEqual(migration.markdown('[Utils](#utils)', {}), '[Utility](#utils)')
        history = '## [1.0.0]\nOld Utils [ColorUtils](Editor/Utils/README.md#colorutils).'
        self.assertEqual(migration.historical_markdown(history),
                         '## [1.0.0]\nOld Utils [ColorUtils](Editor/Utility/README.md#colorutility).')

    def test_verify_rejects_retired_native_contract_in_the_full_tree(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            migration.git(root, 'init', '-q')
            path = root / 'consumer-rules.pro'
            path.write_bytes(b'-keep class com.riseon.friends.** { *; }\n')
            migration.git(root, 'add', '.')
            migration.git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                          'commit', '-qm', '~Fixture')
            result = migration.verify(root, 'HEAD', 'fixture', {})
            self.assertIn('retired native package ID: consumer-rules.pro: com.riseon.friends',
                          result['unexpected'])
            before = migration.read_tree(root)
            after, _ = migration.plan(before, 'fixture', {})
            migration.apply_plan(root, before, after)
            self.assertTrue(migration.verify(root, 'HEAD', 'fixture', {})['ok'])

    def test_unity_collisions_are_qualified_without_rebinding_pack_calls(self):
        source = 'class X { void F() { ColorUtility.ToHtmlStringRGB(x); HandleUtility.Repaint(); PrefabUtility.GetIconForGameObject(x); PrefabUtils.F(); UnityEditor.PrefabUtility.F(); } }'
        changed = migration.csharp(source, 'utils', 'Core/Editor/Test.cs')
        for expected in ['UnityEngine.ColorUtility.ToHtmlStringRGB', 'UnityEditor.HandleUtility.Repaint',
                         'UnityEditor.PrefabUtility.GetIconForGameObject', 'PrefabUtility.F()']:
            self.assertIn(expected, changed)
        self.assertNotIn('UnityEditor.UnityEditor', changed)

    def test_partial_boot_entry_detection_and_exact_segment_casing(self):
        for modifiers in ['public static', 'public static partial', 'public partial static', 'public unsafe static partial']:
            for name, valid in [('WrongSdk', False), ('RemoteConfigInit', False), ('NotificationCloudSdk', True)]:
                files = good(name='com.riseon.notification.cloud', namespace='RiseOn.Notification.Cloud')
                files['Runtime/Entry.cs'] = bytes_format.canonical((modifiers + ' class ' + name + ' { public static object Boot { get; } }').encode())
                self.assertEqual('E_SDK_NAME' not in codes(files), valid, (modifiers, name))
        # A correct sibling or a mention in a comment cannot hide a wrong entry.
        source = 'public static class NotificationCloudSdk {} public static partial class WrongSdk { public static object Boot => null; }'
        self.assertEqual(migration.sdk_classes(source), ['WrongSdk'])
        self.assertEqual(migration.sdk_classes('// public static class WrongSdk { public static object Boot; }'), [])
        self.assertEqual(migration.sdk_name('com.riseon.remoteconfig'), 'RemoteConfigSdk')
        self.assertEqual(migration.sdk_name('com.riseon.appupdate'), 'AppUpdateSdk')
        self.assertEqual(migration.sdk_name('com.riseon.addressable'), 'AddressableSdk')
        self.assertEqual(migration.sdk_name('com.riseon.platform'), 'PlatformSdk')
        self.assertEqual(migration.sdk_name('com.riseon.storereview'), 'StoreReviewSdk')
        self.assertEqual(migration.sdk_name('com.riseon.analytics.appsflyer'), 'AnalyticsAppsFlyerSdk')
        self.assertEqual(migration.sdk_name('com.riseon.ads.admob.native'), 'AdsAdMobNativeSdk')

    def test_metadata_versions_docs_paths_and_history_are_consistent(self):
        manifest = {'name': 'com.riseon.notifications.cloud', 'version': '1.0.0', 'displayName': 'RiseOn Notifications Cloud', 'dependencies': {'com.riseon.notifications': '2.1.0', 'com.riseon.debug': '3.0.2'}}
        versions = {'com.riseon.notification.cloud': '2.0.0', 'com.riseon.notification': '3.0.0', 'com.riseon.debug': '4.0.0'}
        files = {'package.json': json.dumps(manifest).encode(), 'README.md': b'| `com.riseon.notifications` | 2.1.0 |\n{"com.riseon.debug": "3.0.2"}', 'CHANGELOG.md': b'# Changelog\n\n## [1.0.0]\nOld name\n', 'Runtime/PushSdk.cs': b'public static partial class PushSdk { public static object Boot { get; } }', 'Runtime/PushSdk.cs.meta': b'guid: abc\n'}
        after, _ = migration.plan(files, 'notifications', versions)
        actual = json.loads(after['package.json'])
        self.assertEqual(actual['displayName'], 'RiseOn Notification Cloud')
        self.assertEqual(actual['dependencies'], {'com.riseon.notification': '3.0.0', 'com.riseon.debug': '4.0.0'})
        self.assertIn(b'| `com.riseon.notification` | 3.0.0 |', after['README.md'])
        self.assertIn(b'"com.riseon.debug": "4.0.0"', after['README.md'])
        self.assertEqual(migration.markdown('"com.riseon.debug": "file:D:/Debug"', versions), '"com.riseon.debug": "file:D:/Debug"')
        self.assertEqual(after['Runtime/NotificationCloudSdk.cs.meta'], b'guid: abc\n')
        self.assertTrue(after['CHANGELOG.md'].endswith(b'## [1.0.0]\nOld name\n'))

    def test_text_effect_keeps_the_exact_public_name(self):
        package = 'com.riseon.texteffect'
        self.assertEqual(migration.namespace_name(package), 'RiseOn.TextEffect')
        self.assertEqual(migration.sdk_name(package), 'TextEffectSdk')
        self.assertNotIn('E_NAMESPACE', codes(good(name=package, namespace='RiseOn.TextEffect')))
        self.assertIn('E_NAMESPACE', codes(good(name=package, namespace='RiseOn.Texteffect')))
        self.assertEqual(migration.namespace_name('com.riseon.texteffects'), 'RiseOn.Texteffects')

    def test_namespace_and_retired_package_lint(self):
        self.assertIn('E_NAMESPACE', codes(good(name='com.riseon.other', namespace='RiseOn.Wrong')))
        self.assertNotIn('E_NAMESPACE', codes(good(name='com.riseon.analytics.appsflyer', namespace='RiseOn.Analytics.AppsFlyer')))
        self.assertIn('E_LEGACY_NAME', codes(good(name='com.riseon.utils.platformkit', namespace='RiseOn.Utils.Platformkit')))

    def test_excluded_repository_rejected(self):
        for repo in ['UI', 'Serializables', 'Transitions', 'ProjectTemplate']:
            with self.assertRaisesRegex(ValueError, 'Excluded repository'):
                migration.plan({}, repo, {})
        with self.assertRaisesRegex(ValueError, 'Excluded package'):
            migration.plan({'package.json':b'{"name":"com.riseon.ui"}'}, 'disguised-name', {})
        with self.assertRaisesRegex(ValueError, 'consumer projects'):
            migration.plan({'ProjectSettings/ProjectVersion.txt':b'm_EditorVersion: 6000.3'}, 'disguised-name', {})

    def test_dotnet_lock_project_identity_matches_renamed_assembly(self):
        data = b'{"version":1,"dependencies":{"net8.0":{"riseon.bootstrapper.generator":{"type":"Project"}}}}'
        after, _ = migration.plan({'Generator~/Tests/packages.lock.json': data}, 'bootstrapper', {})
        raw = after['Generator~/Tests/packages.lock.json']
        self.assertIn(b'riseon.bootstrap.generator',raw)
        self.assertIn(b'\r\n',raw)
        self.assertFalse(raw.endswith(b'\n'))

    def test_closure_rejects_old_and_new_package_guid_collision(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as directory:
            roots=[]
            for name in ['com.riseon.utils','com.riseon.utility']:
                root=Path(directory)/name;root.mkdir();roots.append(root)
                migration.git(root,'init','-q')
                (root/'package.json').write_text(json.dumps(dict(name=name,version='1.0.0',dependencies={})),encoding='utf-8')
                (root/'Code.cs.meta').write_bytes(b'guid: 1234567890abcdef1234567890abcdef\n')
                migration.git(root,'add','.')
            self.assertFalse(migration.check_closure(roots)['ok'])
            self.assertTrue(migration.check_closure(roots[1:])['ok'])

    def test_verify_rejects_unmapped_edits_and_checks_git_bytes(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            migration.git(root, 'init', '-q')
            (root/'Runtime').mkdir()
            (root/'Runtime/Test.cs').write_bytes(b'using RiseOn.Utils; class Test {}\n')
            migration.git(root, 'add', '.')
            migration.git(root, '-c', 'user.name=Rename fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', '~Fixture')
            after, _ = migration.plan(migration.read_tree(root), 'utils', {})
            for path, data in after.items(): (root/path).write_bytes(data)
            self.assertTrue(migration.verify(root, 'HEAD', 'utils', {})['ok'])
            migration.git(root, 'add', '.')
            self.assertEqual(bytes_format.inspect(migration.git(root, 'show', ':Runtime/Test.cs')), [])
            (root/'Runtime/Test.cs').write_bytes(after['Runtime/Test.cs'].replace(b'class Test', b'public class Test'))
            self.assertFalse(migration.verify(root, 'HEAD', 'utils', {})['ok'])
            (root/'Runtime/Test.cs').write_bytes(after['Runtime/Test.cs'])
            (root/'unrelated.txt').write_bytes(b'unapproved')
            self.assertFalse(migration.verify(root, 'HEAD', 'utils', {})['ok'])

    def test_apply_removes_only_emptied_old_folders_before_unity_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = {'Runtime/Bootstrapper.androidlib/build.gradle': b'unchanged',
                      'Runtime/Bootstrapper.androidlib.meta': b'guid: preserved',
                      'Runtime/Keep/File.txt': b'keep'}
            for path, data in before.items():
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_bytes(data)
            after, _ = migration.plan(before, 'bootstrapper', {})
            migration.apply_plan(root, before, after)
            self.assertFalse((root/'Runtime/Bootstrapper.androidlib').exists())
            self.assertEqual((root/'Runtime/Bootstrap.androidlib.meta').read_bytes(), b'guid: preserved')
            self.assertEqual((root/'Runtime/Keep/File.txt').read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
