"""Owner projections do not relax the normal source mutation boundary."""
import json
import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from rename import rename


class OwnerFixtureTests(unittest.TestCase):
    def test_generated_type_metadata_suffix_tracks_emitted_notification_class(self):
        source='class Lookup { object Find() => assembly.GetType(ns + ".Notifications"); string Vendor => "Unity.Notifications"; }'
        result=rename.csharp(source,'notifications','Editor/Lookup.cs')
        self.assertIn('ns + ".Notification"',result)
        self.assertIn('"Unity.Notifications"',result)

    def test_pilot_pending_notes_join_the_canonical_unreleased_section(self):
        files={'package.json':b'{"name":"com.riseon.utils","version":"6.1.3"}',
               'CHANGELOG.md':b'# Changes\n\n## Unreleased - AI CLI\n\n- Typed actions.\n\n## [Unreleased]\n\n## [6.1.3] - 2026-12-11\n\n- Released fact.\n'}
        result,_=rename.plan(files,'utils',{'com.riseon.utility':'7.0.0'})
        text=result['CHANGELOG.md'].decode()
        self.assertEqual(text.count('## [Unreleased]'),1)
        self.assertNotIn('## Unreleased -',text)
        self.assertIn('### AI CLI\n\n- Typed actions.',text)
        self.assertIn('## [6.1.3] - 2026-12-11\n\n- Released fact.',text)

    def test_singular_namespace_does_not_shadow_imported_consumer_types(self):
        source='using RiseOn.Transitions; namespace RiseOn.Scene { class Effect { private Transition value = new Transition(); } }'
        result=rename.csharp(source,'scene','Runtime/Effect.cs')
        self.assertIn('private global::RiseOn.Transition.Transition value',result)
        self.assertIn('new global::RiseOn.Transition.Transition()',result)
        source='using RiseOn.Propositions; namespace RiseOn.Debug.Editor { class Leaf : Proposition { } }'
        self.assertIn(': global::RiseOn.Proposition.Proposition',rename.csharp(source,'debug','Editor/Leaf.cs'))

    def test_toc_anchors_follow_actual_headings_instead_of_lowercase_pack_words(self):
        text='## Opening notifications\n\n[Open](#opening-notifications)\n\n## Notifications\n\n[Pack](#notifications)\n'
        result=rename.markdown(text,{})
        self.assertIn('[Open](#opening-notifications)',result)
        self.assertIn('## Notification\n',result)
        self.assertIn('[Pack](#notification)',result)

    def test_normal_plan_still_rejects_owners_but_memory_projection_maps_them(self):
        files={'package.json':json.dumps(dict(name='com.riseon.serializables',version='3.0.2',dependencies={'com.riseon.utils':'6.1.3'})).encode()}
        before=dict(files)
        with self.assertRaises(ValueError):rename.plan(files,'serializables',{})
        result,_=rename.external_fixture(files,'serializables',{'com.riseon.serialization':'4.0.0','com.riseon.utility':'7.0.0'})
        manifest=json.loads(result['package.json'])
        self.assertEqual(manifest['name'],'com.riseon.serialization')
        self.assertEqual(manifest['dependencies'],{'com.riseon.utility':'7.0.0'})
        self.assertEqual(files,before)

    def test_projection_rejects_unrelated_owner_or_package(self):
        files={'package.json':b'{"name":"com.riseon.ui","version":"1.0.0"}'}
        for owner in ['ui','serializables','transitions']:
            with self.assertRaises(ValueError):rename.external_fixture(files,owner,{})


if __name__=='__main__':unittest.main()
