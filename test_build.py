import importlib.util
import json
from pathlib import Path
import unittest
import tempfile

spec = importlib.util.spec_from_file_location('builder', Path(__file__).with_name('build.py'))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class BuilderTests(unittest.TestCase):
    def test_decode_rsc_and_reject_patch_drift(self):
        # Actual Kayn RSC section shape and observed first row (2026-12-04).
        row = {'ids': [6692, 3071, 6333], 'play': 104, 'win_rate': 54.807692307692314, 'pick_rate': 5.19}
        section = lambda title, rows: ['$', 'section', None, {'children': [{'children': title}, {'data': rows}]}]
        obj = [{'isAramMayhem': True, 'query': {'patch':'16.23', 'tier':'all', 'region':'global'}},
               section('Core builds',[row]), section('Starter items',[dict(row, ids=[1036,3133])])]
        rsc = '0:' + json.dumps(obj) + '\n'
        # Intentionally split a record across streamed chunks.
        page = ''.join('<script>self.__next_f.push([1,' + json.dumps(c) + '])</script>' for c in (rsc[:80],rsc[80:]))
        decoded = builder.decode_opgg(page,'16.23')['routes'][0]
        self.assertEqual(decoded['wins'],57)
        self.assertAlmostEqual(decoded['pick_rate'],.0519)
        self.assertAlmostEqual(decoded['win_rate'],57/104)
        with self.assertRaises(ValueError): builder.decode_opgg(page,'16.24')
        with self.assertRaises(ValueError): builder.decode_opgg('<h1>Captcha</h1>','16.23')

    def test_holding_denominator_and_no_made_up_openers(self):
        stats = builder.item_evidence({'3111': {'games': 100, 'wins': 52}}, 1000, {'3111': {}})
        self.assertEqual(stats['3111']['pick_rate'], .1)
        with self.assertRaises(ValueError): builder.item_evidence({'3111': {'games': 100, 'wins': 52}},0,{'3111':{}})
        with self.assertRaises(ValueError): builder.item_evidence({'3111': {'games': 10, 'wins': 12}},100,{'3111':{}})

    def test_prefixed_item_id_and_unknown_id_rejected(self):
        self.assertEqual(builder.normalize_id('6697', {'126697':{}}),'126697')
        self.assertEqual(builder.normalize_id('126697', {'126697':{}}),'126697')
        with self.assertRaises(ValueError): builder.normalize_id('9999',{'126697':{}})

    def test_foreign_shrinkage_keeps_its_own_sample_size(self):
        items={i:{'total':3000,'types':['Damage']} for i in ['3078','3004','6333']}
        row={'ids':[3078,3004,6333],'play':100,'win_rate':.7,'pick_rate':.2}
        r=builder.make_route(row,0,'opgg','routes',items,.5,{})
        self.assertEqual(r['games'],100)
        self.assertEqual(r['win_rate'],.7)
        self.assertAlmostEqual(r['estimate'],195/350)
        self.assertEqual(r['source'],'opgg')

    def test_nonfinite_and_percentage_units_rejected(self):
        for value in (float('nan'),float('inf'),51,-.1):
            with self.assertRaises(ValueError): builder.rate(value)

    def test_real_cn_cohorts_keep_distinct_denominators(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = {
                'heroes': {'141': {'win_rate': .5}}, 'core_builds': {'141': []},
                'equipment_heroes': {'141': {'games': 1000}},
                'equipment_recommendation_heroes': {'141': {'games': 500}},
                'hero_item_holdings': {'141': {'2517': {'games': 200, 'wins': 120}}},
                'hero_items': {'141': {'2517': {'games': 100, 'wins': 65}}},
                'hero_augment_items': {'141': {'3081': {'total': 80, 'items': [
                    {'item':'2517','games':20,'wins':15,'style_holders':40}]}}},
            }
            for name, value in data.items(): builder.write(root/(name+'.json'), value)
            b = builder.build_band(root,'141',{'2517':{}})
            self.assertEqual(b['item_stats']['2517']['games'],200)
            self.assertEqual(b['item_stats']['2517']['pick_rate'],.2)
            self.assertEqual(b['recommendation_stats']['2517']['games'],100)
            self.assertEqual(b['recommendation_stats']['2517']['pick_rate'],.2)
            self.assertEqual(b['augment_items']['3081']['2517']['pick_rate'],.5)
            self.assertEqual(b['starters'],[])
            high = root/'bands/high'
            builder.write(high/'heroes.json',data['heroes'])
            self.assertIsNone(builder.build_band(high,'141',{'2517':{}}))


if __name__ == '__main__': unittest.main()
