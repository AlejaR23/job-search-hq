"""Shared fictional packets for S9's Python and hosted policy."""
from copy import deepcopy
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid


HERE = Path(__file__).resolve().parent
STAMP = '2026-11-07T12:00:00+00:00'


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = load('lead_policy')
fixtures = load('lead_policy_fixtures')


def packet(ratings='S', *, languages=(), years=(), **changes):
    out = fixtures.fictional_result(ratings)
    del out['analysis']['english_clause']
    del out['analysis']['english_force']
    out['analysis'].update(language_clauses=list(languages), years_clauses=list(years), **changes)
    return out


def language(clause, *options, force='required'):
    return dict(clause=clause, force=force, options=[dict(code=code, level=level) for code, level in options])


class LeadPreferences(unittest.TestCase):
    def test_prompt_and_legacy_search_use_profile_lane_priority(self):
        search = load('daily_search')
        lanes = [
            dict(id='records', label='Records', titles=['Payroll Analyst'], duties=['Maintain records']),
            dict(id='payroll', label='Payroll Operations', titles=['Payroll Analyst'], duties=['Run payroll']),
        ]
        profile = {'goals': {'lanes': lanes, 'stretch_interests': ['Audit controls']},
                   'review': {'rules': ['Flag postings with rotating shifts.']}}
        original = policy.scoring_prompt(profile)
        self.assertLess(original.index('"records"'), original.index('"payroll"'))
        lanes[0]['priority'] = 8
        prompt = policy.scoring_prompt(profile)
        self.assertLess(prompt.index('"payroll"'), prompt.index('"records"'))
        self.assertIn('Run payroll', prompt)
        self.assertIn('Audit controls', prompt)
        self.assertIn('Flag postings with rotating shifts.', prompt)
        self.assertNotIn('AI/agent work 5', prompt)
        self.assertIn('use null for both if no goal applies', prompt)
        self.assertNotIn('Flag postings with rotating shifts.', policy.scoring_prompt())
        self.assertEqual([lane for lane, _, _ in search.lane_matches(profile, 'Payroll Analyst', '')],
                         ['payroll', 'records'])
        self.assertNotIn('priority', lanes[1])

    def test_pc_analysis_loads_profile_and_flags_the_posted_language_gap(self):
        ai = load('ai_tasks')
        profile = load('test_search_profile').minimal()
        profile['review']['rules'] = ['Flag rotating shifts.']
        profile['work_rules']['languages'] = [{'code': 'de', 'level': 'B1'}]
        posted = language('German C1 is required.', ('de', 'C1'))
        unquoted = language('German C2 is required.', ('de', 'C2'))
        runner = Mock(return_value=packet(languages=[posted, unquoted]))
        bank = dict(rubric_version='v3.2', rules='Use the fictional evidence.',
                    entries={'E-999': dict(level='stated', text='Processed payroll records.')})
        text = posted['clause'] + ' Process payroll records.' * 12
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'profile.json').write_text(json.dumps(profile), encoding='utf-8')
            tasks = ai.Tasks(root, runner=runner, bank_loader=lambda: bank)
            with patch.object(ai, 'ROOT', root):
                key = tasks.submit(dict(kind='analyze', requestId=str(uuid.uuid4()), posting={'text': text}))
                tasks.process_one()
            self.assertEqual(tasks.list_tasks()[0]['status'], 'done')
            saved = tasks.posting(key)
            self.assertFalse(saved['reviewed'])
        self.assertEqual(saved['fit']['flags'], ['Language gap for “German C1 is required.” (de is below C1)'])
        self.assertIn('Flag rotating shifts.', runner.call_args.args[0])

    def test_python_and_hosted_policy_agree(self):
        english = language('Fluent English is required.', ('en', 'C1'))
        german = language('German C1 is required.', ('de', 'C1'))
        alternative = language('German C1 or English C1 is required.', ('de', 'C1'), ('en', 'C1'))
        unknown_option = language('German C1 or Dutch C1 is required.', ('de', 'C1'), ('nl', 'C1'))
        profile = {'work_rules': {'languages': [{'code': 'EN', 'level': 'c2'}, {'code': 'de', 'level': 'B1'}]}}
        tenure = dict(clause='Five years required.', required_years='5', years_domain='',
                      relevant_years='2', relevant_years_source='Fictional documented tenure',
                      equivalent_experience_accepted=False, legal_minimum=False, legal_conflict_confirmed=False)
        dream = dict(want='Dream', actor='user', at=STAMP)
        cases = []

        def add(name, out, expected, *, profile=None, want=None, text=None):
            cases.append(dict(name=name, out=out, expected=expected, profile=profile or {},
                              want=want or {}, text=text))

        add('unknown proficiency', packet(languages=[english, german]), {'lane': 'Ready', 'A': '5'})
        add('met', packet(languages=[english]), {'lane': 'Ready', 'A': '5'}, profile=profile)
        add('confirmed gap', packet(languages=[english, german]), {'lane': 'Archive', 'A': '5'},
            profile=profile, text='Fluent English is required. German C1\n is required.')
        add('unquoted requirement', packet(languages=[german]), {'lane': 'Ready'},
            profile=profile, text='Experience with payroll is required.')
        add('same rule for English', packet(languages=[english]), {'lane': 'Archive'},
            profile={'work_rules': {'languages': [{'code': 'en', 'level': 'B1'}]}})
        add('satisfied alternative', packet(languages=[alternative]), {'lane': 'Ready'}, profile=profile)
        add('unknown alternative', packet(languages=[unknown_option]), {'lane': 'Ready'}, profile=profile)
        add('preferred', packet(languages=[dict(german, force='preferred')]), {'lane': 'Ready'}, profile=profile)
        add('missing minimum', packet(languages=[language('German desired.', ('de', None))]),
            {'lane': 'Ready'}, profile=profile)
        add('zero want weight', packet('P'), {'lane': 'Stretch', 'Q': '59/20'}, want=dream)
        add('positive want weight', packet('P'), {'lane': 'Ready', 'Q': '277/80'}, want=dream,
            profile={'recommendations': {'want_weight': 0.25}})
        add('small positive weight', packet('P'), {'lane': 'Ready'}, want=dream,
            profile={'recommendations': {'want_weight': 1e-7}})
        add('explicit decline', packet(), {'lane': 'Monitor'}, want=dict(dream, want='No'))
        add('default tenure', packet(years=[tenure], title_seniority=True),
            {'lane': 'Monitor', 'years_class': 'SENIORITY MISMATCH'})
        add('custom tenure', packet(years=[tenure], title_seniority=True),
            {'lane': 'Ready', 'years_class': 'TEACHABLE'}, profile={'goals': {'seniority': {'stretch_gap_years': 3}}})
        add('legal minimum stays binding', packet(years=[dict(tenure, legal_minimum=True,
            legal_conflict_confirmed=True)]), {'lane': 'Archive', 'years_class': 'HARD'},
            profile={'goals': {'seniority': {'stretch_gap_years': 4}}})
        add('unknown direction', packet(work=None, growth=None), {'D': None, 'Q': None})
        add('unconfirmed legal years', packet(years=[dict(tenure, legal_minimum=True)]),
            {'lane': 'Verify', 'years_class': 'UNKNOWN'})
        legacy = fixtures.fictional_result('S')
        legacy['analysis'].update(english_clause='Fluent English is required.', english_force='required')
        add('legacy packet', legacy, {'lane': 'Ready', 'A': '5'})

        browser = r"""
const fs = require('node:fs'), vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const policy = vm.runInNewContext(fs.readFileSync(input.path, 'utf8') + '\nLeadPolicy;',
                                 {HQ_SETTINGS: input.settings});
process.stdout.write(JSON.stringify(input.cases.map(c => policy.rank(c.out, 'posting', 'Example Workshop',
  input.now, input.context, c.want, input.schema, c.profile, c.text))));
"""
        context = fixtures.cleared_context()
        done = subprocess.run(['node', '-e', browser], check=True, capture_output=True, encoding='utf-8',
                              input=json.dumps(dict(path=str(HERE / 'hosted' / 'lead-policy.js'), cases=cases,
                                  now=STAMP, context=context, schema=policy.extraction_schema(),
                                  settings=policy.ranker.SETTINGS)))
        for case, hosted in zip(cases, json.loads(done.stdout), strict=True):
            with self.subTest(case=case['name']):
                result = policy.rank_result(deepcopy(case['out']), 'posting', 'Example Workshop',
                                            datetime.fromisoformat(STAMP), context, case['want'],
                                            profile=case['profile'], posting_text=case['text'])
                for key, expected in case['expected'].items():
                    self.assertEqual(result[key], expected)
                for record in (result, hosted):
                    if record['verify_state']:
                        state = record['verify_state']
                        for date_key in ('due_at', 'previous_due_at'):
                            if state[date_key]:
                                state[date_key] = datetime.fromisoformat(state[date_key]).isoformat()
                self.assertEqual(result, hosted)


if __name__ == '__main__':
    unittest.main()
