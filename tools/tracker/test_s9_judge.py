"""Offline S9 checks through review and tracker entry points."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve().parent
tracker = load('s9_tracker_fixtures', HERE / 'test_judge.py')
review = load('s9_review_fixtures', HERE.parent / 'hq-dashboard' / 'test_review_fit.py')


class JudgePreferences(tracker.Base):
    def test_starred_remote_gets_the_last_call_ahead_of_unstarred_local(self):
        local = self.ids['Example Co']
        remote = self.ids['Sample Labs']
        with self.storage.db as db:
            db.execute("UPDATE jobs SET status='Applied' WHERE id=?", (self.ids['Demo AI'],))
            db.execute("UPDATE jobs SET place=?, starred=0 WHERE id=?",
                       (self.profile['work_rules']['home_country'], local))
            db.execute("UPDATE jobs SET place='Remote worldwide', starred=1 WHERE id=?", (remote,))
        self.postings[local]['place'] = self.profile['work_rules']['home_country']
        self.postings[remote]['place'] = 'Remote worldwide'
        complete = Mock(return_value=tracker.answer())
        report = self.run_judge(ai=complete, limit=1)
        complete.assert_called_once()
        self.assertEqual([row['job_id'] for row in report['results']], [remote])
        self.assertEqual(report['pending'], 1)

    def test_stale_backlog_place_is_recomputed_and_invalidates_cached_judgement(self):
        job_id = self.ids['Example Co']
        profile_id = self.profile['id']
        self.profile['work_rules'].update(sponsorship_needed=True, authorized_countries=[])
        description = tracker.DESCRIPTION + ' No visa sponsorship.'
        body = dict(description=description, place_text='Sampleland', remote=False, place='out',
                    place_sentence='Old saved sentence.')
        backlog = self.work / 'search-backlog.sqlite3'
        with self.storage.db:
            self.storage.link_posting(job_id, profile_id, 'greenhouse', 'example', '1')
        with closing(sqlite3.connect(backlog)) as db, db:
            db.execute('CREATE TABLE search_backlog (profile_id, identity, body)')
            db.execute('INSERT INTO search_backlog VALUES (?, ?, ?)',
                       (profile_id, json.dumps(['greenhouse', 'example', '1']), json.dumps(body)))
        complete = Mock(return_value=tracker.answer(score=4.8))

        def run(run_id):
            return tracker.judge.judge_pending(self.storage, self.profile, tracker.EVIDENCE, tracker.TODAY, run_id,
                                               complete, 20, backlog=backlog, jobs=[job_id])

        first = run('before')
        self.assertEqual(first['results'][0]['fit'], 'Skip')
        self.assertIn('Place: outside your work rules. Posting says: No visa sponsorship.',
                      first['results'][0]['notes'])
        self.profile['work_rules']['authorized_countries'].append('Sampleland')
        second = run('after')
        self.assertEqual(second['results'][0]['fit'], 'Apply now')
        self.assertEqual(second['cached'], 0)
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(run('repeat')['cached'], 1)


class ReviewPreferences(unittest.TestCase):
    def test_configured_tenure_gap_and_rules_reach_review(self):
        shadow = review.shadow
        requirement = 'At least four years running payroll are required'
        job = dict(title='Payroll Analyst', company='Example Workshop', place_text='Remote',
                   description='Run payroll. ' + requirement)
        evidence = {'E-001': dict(what='Ran payroll for one year.',
                                 role='Payroll Analyst | Example Workshop | 2025-01 to 2026-01')}
        profile = {'id': 'fictional-review', 'goals': {'seniority': {'stretch_gap_years': 3}},
                   'review': {'rules': ['Flag rotating shifts.']}}
        raw = review.model_answer(requirement, 'out_of_reach', 'The posting asks for four years.',
                                  state='gap', years=4)
        roles = shadow.judge.work_history(profile, evidence)
        complete = Mock(return_value=raw)
        fit, _ = shadow.check_candidate(profile, job, evidence, roles, [], review.DAY, None, 'fixture', complete, 20)
        self.assertEqual(fit, 'stretch')
        prompt = complete.call_args.args[0]
        self.assertIn('a shortfall of up to 3 years', prompt)
        self.assertIn('Flag rotating shifts.', prompt)
        fit, _ = shadow.check_candidate({'id': 'fictional-review'}, job, evidence, roles, [],
                                        review.DAY, None, 'fixture', complete, 20)
        self.assertEqual(fit, 'out_of_reach')


if __name__ == '__main__':
    unittest.main()
