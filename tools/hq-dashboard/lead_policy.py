"""v3.2 production boundary for supplied posting assessments.


Extraction is model work; arithmetic and disposition are ranker work. Private
Want and packet clearance are joined by the caller, never accepted from a model.
"""
import importlib.util
import json
import re
from pathlib import Path
import sys
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
RUBRIC_VERSION = 'v3.2'


def load_ranker():
    name = 'hq_lead_ranker_v32'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HERE / 'lead_ranker.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # dataclasses needs the module registered
        spec.loader.exec_module(module)
    return sys.modules[name]


ranker = load_ranker()
if ranker.RUBRIC_VERSION != RUBRIC_VERSION:
    raise ValueError('Rubric version mismatch: ranker and adapter; nothing scored')

#
SCORING_PROMPT = """RUBRIC_VERSION: v3.2
Extract and group distinct core task clauses BEFORE reading evidence or historical decisions.
Retain original clauses and alternatives; preferred requirements stay preferred. Do not
multiply one platform into several tasks or count years as another core task.
Each match importance is exactly "must" for core, required or requested requirements
and "nice" for preferred requirements. Put free-text nuance in rationale.
Rate each match strong (direct stated/verified support), partial (adjacent support,
name unsupported scope), or gap. No usable evidence means gap. No invented skills.
Return analysis inputs, not a computed score or lane. Extract each exact language clause
with its force and language options. Put alternatives in one clause and independent
requirements in separate clauses. Use language codes and CEFR levels A1 through C2,
native, or null when the minimum is unclear. Use C1 for fluent and C2 for near-native.
Keep language clauses out of task coverage and hard_blockers. Code checks proficiency.
Years: preserve each distinct original clause, lower endpoint of required range;
omit preferred-only years. Use only documented relevant years with a source;
missing tenure stays Unknown. Never infer an applicant history or borrow general
support years for a specialist tool. Private tenure defaults are joined locally.
Extract equivalent-experience alternatives and legal minima faithfully. A legal
conflict needs independent confirmation and exact documented tenure; never infer it.
Only confirmed geography/authorization, non-substitutable credential, closed posting
or established fraud can be extracted as hard blockers; quote the conflict.
403/timeouts/redirects or unknown eligibility require verification, never a hard blocker.
Assess direction from actual duties against the user's goals. Lanes are ordered from
highest to lowest priority. For work, give the strongest applicable lane a baseline
of 5 for the first lane, 4 for the second, 3 for the third, 2 for the fourth, and 1
thereafter. For growth, consider progression in those lanes and stretch interests.
Use a 0-5 scale, explain half points, and use null for both if no goal applies.
Goals and review rules are user preferences, never evidence of qualifications.
Extract verified deadline and source-check facts; unknown dates stay null.
Private Want joins locally. Never infer or return Want, owner holds or packet clearance.
Copy advertised pay faithfully; Unknown is no penalty.
No applications, outreach, unsolicited CVs or letters. Never hide teachable-gap leads.
"""


def scoring_prompt(profile=None):
    prefs = ranker.hq_settings.preference_module().resolve(profile) if profile else None
    return SCORING_PROMPT + '\nUSER GOALS AND REVIEW RULES JSON:\n' + json.dumps(
        {'goals': prefs.goals if prefs else {}, 'review_rules': prefs.review['rules'] if prefs else []},
        ensure_ascii=False)


def profile_at(root):
    path = root / 'profile.json'
    if path.is_file():
        return ranker.hq_settings.preference_module()._component('search_profile').load(path)
    return {}


EXACT_PATTERN = r'^[-+]?(?:[0-9]+(?:\.[0-9]+)?|[0-9]+/0*[1-9][0-9]*)$'


def obj(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


def extraction_schema(*, legacy=False):
    text = {'type': 'string'}
    boolean = {'type': 'boolean'}
    # Exact numbers as text ("3", "2.5", "7/2"; a decimal or an integer fraction, never both); words such as "About 3" cannot reach the ranker.
    exact = {'type': ['string', 'null'], 'pattern': EXACT_PATTERN}
    clause = obj(dict(clause=text, required_years=exact, years_domain=text,
                      relevant_years=exact, relevant_years_source=text,
                      equivalent_experience_accepted=boolean, legal_minimum=boolean,
                      legal_conflict_confirmed=boolean))
    force = {'type': 'string', 'enum': ['required', 'requested', 'preferred', 'negated', 'none', 'unknown']}
    kinds = ['geography', 'credential', 'closed', 'fraud']
    language = {'type': 'array', 'items': obj(dict(clause=text, force=force,
        options={'type': 'array', 'items': obj(dict(code=text, level={'type': ['string', 'null']}))}))}
    if legacy:
        kinds.append('other_language')
    return obj(dict(work=exact, growth=exact, direction_reason=text,
                    **(dict(english_clause=text, english_force=force) if legacy else dict(language_clauses=language)),
                    title_seniority=boolean, years_clauses={'type':'array','items':clause},
                    hard_blockers={'type':'array','items':obj(dict(
                        kind={'type':'string','enum':kinds},
                        clause=text, conflict=text, confirmed=boolean))}, source_open=boolean,
                    source_checked_at={'type':['string','null']}, eligibility_clear=boolean,
                    requirements_complete=boolean, deadline={'type':['string','null']},
                    deadline_verified=boolean, imminent_filling_verified=boolean,
                    urgency_conflict=boolean))


def instant(value):
    if value is None:
        return None
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    ranker.aware(result, 'assessment timestamp')
    return result


def read_wants(path):
    """Private sidecar, keyed by exact canonical posting URL, never part of bank."""
    path = Path(path)
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def validate_shape(value, schema):
    """Validate CLI/fake-runner output too, not just the provider's schema promise."""
    kind = schema['type']
    if kind == 'object':
        if not isinstance(value, dict) or set(value) != set(schema['required']):
            raise ValueError('Missing or unexpected extraction fields')
        for key, spec in schema['properties'].items():
            validate_shape(value[key], spec)
    elif kind == 'array':
        if not isinstance(value, list):
            raise ValueError('Expected extraction array')
        for item in value:
            validate_shape(item, schema['items'])
    else:
        allowed = kind if isinstance(kind, list) else [kind]
        actual = 'null' if value is None else 'boolean' if type(value) is bool else 'string' if isinstance(value, str) else 'invalid'
        if actual not in allowed or 'enum' in schema and value not in schema['enum']:
            raise ValueError('Invalid extraction type or value')
        if isinstance(value, str) and 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            raise ValueError(f'Extraction number is not an exact number: {value!r}')


#
def normalize_importance(value):
    if isinstance(value, str):
        token = value.split(';', 1)[0].strip().lower()
        if token in ('core', 'required', 'requested', 'must', 'mandatory'):
            return 'must'
        if token in ('preferred', 'nice', 'bonus', 'plus', 'advantageous'):
            return 'nice'
    raise ValueError('Each requirement needs its original clause and scope rationale: invalid importance')


def rank_result(out, key, employer, now=None, context=None, want=None, return_lead=False,
                review_only=False, *, profile=None, posting_text=None):
    if out.get('rubric_version') != RUBRIC_VERSION:
        raise ValueError('Rubric version mismatch: expected v3.2; nothing scored or written')
    now = now or datetime.now(timezone.utc)
    data = out.get('analysis')
    legacy = isinstance(data, dict) and 'english_clause' in data
    validate_shape(data, extraction_schema(legacy=legacy))
    data = dict(data)
    prefs = ranker.hq_settings.preference_module().resolve(profile) if profile else None
    soft_english = bool(prefs and prefs.work_rules.get('legacy_english_soft_flag'))
    language_clauses = data.pop('language_clauses', ())
    if posting_text is not None:
        normalized_text = ' '.join(posting_text.split()).lower()
        language_clauses = [clause for clause in language_clauses
                            if ' '.join(clause['clause'].split()).lower() in normalized_text]
    if soft_english:
        hard_language_clauses = []
        for clause in language_clauses:
            if (clause['force'] == 'required' and
                    {option['code'].strip().lower() for option in clause['options']} == {'en'} and
                    ranker.LEGACY_ENGLISH_TRIGGER.search(clause['clause'])):
                data.update(english_clause=clause['clause'], english_force=clause['force'])
            else:
                hard_language_clauses.append(clause)
        language_clauses = hard_language_clauses
    language_blockers = ranker.language_conflicts(language_clauses,
                                                 prefs.work_rules['languages'] if prefs else ())
    data.pop('direction_reason')
    data['years_clauses'] = tuple(ranker.YearsClause(**{k:v for k,v in c.items() if k != 'clause'}) for c in data['years_clauses'])
    blockers = []
    for b in data['hard_blockers']:
        if not b['confirmed'] or not b['clause'].strip() or not b['conflict'].strip():
            raise ValueError('Hard blocker requires an exact clause and confirmed conflict')
        if soft_english and b['kind'] == 'other_language' and re.search(r'\bEnglish\b|\bC[12]\b', b['clause'], re.I):
            raise ValueError('English is a soft flag only, never a hard blocker')
        if b['kind'] != 'other_language':
            blockers.append(b['clause'] + '; ' + b['conflict'])
    data['hard_blockers'] = tuple(blockers) + language_blockers
    for name in ('source_checked_at', 'deadline'):
        data[name] = instant(data[name])
    groups = []
    for m in out['matches']:
        rating = {'strong':'S','partial':'P','gap':'T'}.get(m.get('level'))
        if rating is None:
            raise ValueError('Invalid requirement evidence level')
        m['importance'] = normalize_importance(m.get('importance'))
        for field in ('clause', 'rationale'):
            if not isinstance(m.get(field), str) or not m[field].strip():
                raise ValueError('Each requirement needs its original clause and scope rationale: invalid ' + field)
        if rating != 'T' and not m.get('evidence'):
            rating = 'T'
        groups.append(ranker.Requirement(m['requirement'], rating,
                      'preferred' if m.get('importance') == 'nice' else 'core',
                      m['clause'], m['rationale'], m.get('evidence',''), m.get('unsupported_scope','')))
    # Caller-owned packet/provenance only. Model output cannot clear these gates.
    context = dict(context or {})
    permitted = {'owner_hold','owner_check_complete','packet_assessed','base_cv_version',
                 'cv_keyword_passed','preparation_clear','preparation_holds','adjudication_pending',
                 'plausible_half_coverage','language_adjudication_pending','english_adjudication_pending','applied','applied_at',
                 'work_model','verify_state'}
    if set(context) - permitted:
        raise ValueError('Unexpected private policy context')
    context['preparation_holds'] = tuple(context.get('preparation_holds', ()))
    if context.get('applied_at'):
        context['applied_at'] = instant(context['applied_at'])
    if context.get('verify_state'):
        state = context['verify_state']
        context['verify_state'] = ranker.VerifyState(instant(state['due_at']), instant(state.get('previous_due_at')), state.get('renewal_reason',''))
    private = dict(want or {})
    if set(private) - {'want','actor','at'}:
        raise ValueError('Invalid private Want record')
    lead = ranker.Lead(key=key, employer=employer, groups=tuple(groups), **data, **context,
                       legacy_english_soft_flag=soft_english,
                       **(dict(want_weight=ranker.exact(str(prefs.recommendations['want_weight'])),
                               dream_priority_at_zero_weight=prefs.recommendations.get('dream_priority_at_zero_weight', False),
                               stretch_gap_years=prefs.goals['seniority']['stretch_gap_years']) if prefs else {}),
                       want=private.get('want',''), want_actor=private.get('actor',''), want_at=instant(private.get('at')))
    if review_only:
        # Posting reviews keep their extraction and evidence checks. The tracker judge supplies Fit.
        result = dict(rubric_version=RUBRIC_VERSION, want=ranker.want_label(lead))
        if language_blockers:
            result['language_conflicts'] = list(language_blockers)
        return result
    item = ranker.assess(lead, now)
    value = lambda v: None if v is None else str(v)
    state = item.verify_state
    result = dict(rubric_version=RUBRIC_VERSION, A=value(ranker.compute_a(lead)[1]),
                D=value(ranker.compute_d(lead)), V=value(ranker.want_value(lead)),
                U=value(ranker.compute_u(lead, now)), Q=value(ranker.compute_q(lead, now)),
                want=ranker.want_label(lead), lane=item.lane, tags=list(item.tags),
                why=item.why, next_action=item.next_action, strip=item.strip, label=item.label,
                years_class=ranker.years_rule(lead)[0],
                years_reason=ranker.years_rule(lead)[3],
                verify_state=None if state is None else dict(due_at=state.due_at.isoformat(),
                    previous_due_at=state.previous_due_at.isoformat() if state.previous_due_at else None,
                    renewal_reason=state.renewal_reason))
    return (result, lead) if return_lead else result
