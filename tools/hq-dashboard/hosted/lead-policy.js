/* Browser boundary for lead_ranker.py.
   Exact rational scores; server/browser parity fixtures are maintained in test_lead_policy.py.
   Private context/Want are joined after model processing, never supplied in a prompt. */
const LEAD_RUBRIC_VERSION='v3.2';
const LeadPolicy=(()=>{
 //
 function normalizeImportance(value){if(typeof value==='string'){const token=value.split(';',1)[0].trim().toLowerCase();
  if(['core','required','requested','must','mandatory'].includes(token))return 'must';
  if(['preferred','nice','bonus','plus','advantageous'].includes(token))return 'nice'}
  throw Error('Each requirement needs its original clause and scope rationale: invalid importance')}
 const bad=m=>{throw Error(m)},gcd=(a,b)=>b?gcd(b,a%b):a<0n?-a:a;
 function R(x){if(x===null||x===undefined)return null;if(Array.isArray(x))return x;
  if(typeof x==='boolean'||typeof x==='number')bad('Use exact decimal text');
  const s=String(x);let n,d;if(/^[-+]?\d+\/\d+$/.test(s)){[n,d]=s.split('/').map(BigInt)}else if(/^[-+]?\d+(?:\.\d+)?$/.test(s)){const [a,b='']=s.split('.');n=BigInt(a+b);d=10n**BigInt(b.length)}else bad('Invalid exact number');
  if(!d)bad('Invalid denominator');const g=gcd(n,d);return[n/g,d/g]}
 function profileWeight(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 1) {
   bad('Want weight must be 0..1');
  }
  const [digits, exponent] = String(value).split('e');
  const weight = R(digits);
  if (exponent === undefined) return weight;
  return [weight[0], weight[1] * 10n ** BigInt(-Number(exponent))];
 }
 const add=(a,b)=>R([a[0]*b[1]+b[0]*a[1],a[1]*b[1]]).map((v,i,ar)=>v/gcd(ar[0],ar[1]));
 const mul=(a,b)=>{const n=a[0]*b[0],d=a[1]*b[1],g=gcd(n,d);return[n/g,d/g]},neg=a=>[-a[0],a[1]],sub=(a,b)=>add(a,neg(b)),ge=(a,b)=>a[0]*b[1]>=b[0]*a[1],gt=(a,b)=>a[0]*b[1]>b[0]*a[1];
 const t=x=>R(String(x)),fmt=x=>x===null?null:x[1]===1n?String(x[0]):`${x[0]}/${x[1]}`;
 const date=x=>{if(typeof x!=='string'||!/(?:Z|[+-]\d\d:\d\d)$/.test(x)||!Number.isFinite(Date.parse(x)))bad('Timezone-aware date required');return Date.parse(x)};
 const bool=x=>{if(typeof x!=='boolean')bad('Real boolean required');return x};
 function validate(v,s){if(s.type==='object'){if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).sort().join('|')!==s.required.slice().sort().join('|'))bad('Missing/unexpected extraction fields');for(const[k,p]of Object.entries(s.properties))validate(v[k],p)}
  else if(s.type==='array'){if(!Array.isArray(v))bad('Expected array');for(const x of v)validate(x,s.items)}
  else{const types=Array.isArray(s.type)?s.type:[s.type];if(!types.includes(v===null?'null':typeof v))bad('Invalid extraction type');if(s.enum&&!s.enum.includes(v))bad('Invalid extraction enum');if(typeof v==='string'&&s.pattern&&!new RegExp(s.pattern).test(v))bad('Invalid extraction number')}}

 const levels = new Map(['A1', 'A2', 'B1', 'B2', 'C1', 'C2', 'NATIVE'].map((level, index) => [level, index]));
 for (const [alias, standard] of [['FLUENT', 'C1'], ['NEAR-NATIVE', 'C2'], ['NEAR NATIVE', 'C2']]) {
  levels.set(alias, levels.get(standard));
 }

 function languageConflicts(clauses, languages) {
  const known = new Map();
  for (const language of languages) {
   const code = language.code.trim().toLowerCase();
   const level = levels.get(language.level.trim().toUpperCase());
   if (code && level !== undefined) known.set(code, Math.max(level, known.get(code) ?? level));
  }
  const conflicts = [];
  for (const clause of clauses) {
   if (clause.force !== 'required' || !clause.clause.trim() || !clause.options.length) continue;
   const gaps = clause.options.map(option => {
    const code = option.code.trim().toLowerCase();
    const label = (option.level || '').trim().toUpperCase();
    const minimum = levels.get(label);
    const actual = known.get(code);
    return actual !== undefined && minimum !== undefined && actual < minimum ? code + ' is below ' + label : '';
   });
   if (gaps.every(Boolean)) conflicts.push('“' + clause.clause + '” (' + gaps.join(', ') + ')');
  }
  return conflicts;
 }

 function packetSchema(schema, analysis) {
  if (!analysis || !Object.hasOwn(analysis, 'english_clause') || !Object.hasOwn(schema.properties, 'language_clauses')) return schema;
  const properties = {...schema.properties};
  const language = properties.language_clauses.items.properties;
  delete properties.language_clauses;
  properties.english_clause = language.clause;
  properties.english_force = language.force;
  const blockers = properties.hard_blockers.items;
  const kind = blockers.properties.kind;
  properties.hard_blockers = {...properties.hard_blockers, items: {...blockers,
   properties: {...blockers.properties, kind: {...kind, enum: [...kind.enum, 'other_language']}}}};
  return {...schema, properties, required: Object.keys(properties)};
 }

 function rank(out,key,employer,now=new Date().toISOString(),context={},want={},schema,profile={},postingText=null){
  if(out.rubric_version!==LEAD_RUBRIC_VERSION)bad('Rubric version mismatch; nothing saved');
  if(!key||!employer)bad('Canonical identity required');if(schema)validate(out.analysis,packetSchema(schema,out.analysis));
  const a=out.analysis,n=date(now),matches=out.matches;if(!Array.isArray(matches))bad('Requirement matches required');
  const softEnglish = profile.work_rules?.legacy_english_soft_flag === true;
  const blockers=[];
  for (const blocker of a.hard_blockers) {
   if (!blocker.confirmed || !blocker.clause.trim() || !blocker.conflict.trim()) bad('Hard blocker needs confirmed conflict');
   if (softEnglish && blocker.kind === 'other_language' && /\bEnglish\b|\bC[12]\b/i.test(blocker.clause)) {
    bad('English is a soft flag only, never a hard blocker');
   }
   if (blocker.kind !== 'other_language') blockers.push(blocker.clause + '; ' + blocker.conflict);
  }
  const normalizeText = value => value.trim().replace(/\s+/g, ' ').toLowerCase();
  const normalizedText = postingText === null ? null : normalizeText(postingText);
  const clauses = (a.language_clauses ?? []).filter(clause =>
   normalizedText === null || normalizedText.includes(normalizeText(clause.clause)));
  const englishTrigger = /\b(?:C[12]|near[ -]native|native|fluent|fluency)\b|excellent\s+(?:written|verbal)\b/i;
  let englishFlag = softEnglish && a.english_force === 'required' && englishTrigger.test(a.english_clause);
  const hardLanguageClauses = clauses.filter(clause => {
   if (softEnglish && clause.force === 'required' && clause.options.length &&
       clause.options.every(option => option.code.trim().toLowerCase() === 'en') &&
       englishTrigger.test(clause.clause)) {
    englishFlag = true;
    return false;
   }
   return true;
  });
  blockers.push(...languageConflicts(hardLanguageClauses, profile.work_rules?.languages ?? []));
  const stretchGap = profile.goals?.seniority?.stretch_gap_years ?? 2;
  if (!Number.isInteger(stretchGap) || stretchGap < 0) bad('Stretch gap must be a nonnegative whole number');
  const gapLimit = t(stretchGap);
  const weight = profileWeight(profile.recommendations?.want_weight ?? 0);
  const flags=['title_seniority','source_open','eligibility_clear','requirements_complete','deadline_verified','imminent_filling_verified','urgency_conflict'];flags.forEach(k=>bool(a[k]));
  const allowed=['owner_hold','owner_check_complete','packet_assessed','base_cv_version','cv_keyword_passed','preparation_clear','preparation_holds','adjudication_pending','plausible_half_coverage','language_adjudication_pending','english_adjudication_pending','applied','applied_at','work_model','verify_state'];
  if(Object.keys(context).some(k=>!allowed.includes(k)))bad('Unexpected private context');
  for(const k of allowed.filter(k=>!['base_cv_version','preparation_holds','applied_at','work_model','verify_state'].includes(k)))if(k in context)bool(context[k]);
  for(const m of matches){if(!['strong','partial','gap'].includes(m.level))bad('Invalid requirement evidence level');
   m.importance=normalizeImportance(m.importance);
   for(const field of ['clause','rationale'])if(typeof m[field]!=='string'||!m[field].trim())bad('Each requirement needs its original clause and scope rationale: invalid '+field)}
  const core=matches.filter(m=>m.importance!=='nice');let total=t(0);
  for(const m of matches){
   if(m.importance!=='nice')total=add(total,t(!m.evidence||m.level==='gap'?0:m.level==='strong'?1:'.5'.replace(/^\./,'0.')))}
  const C=core.length?mul(total,R(`1/${core.length}`)):null;
  // The page supplies the same tenure settings as Python.
  const floors=(typeof HQ_SETTINGS==="undefined"?{}:HQ_SETTINGS.documented_relevant_years||{}),priority={NONE:0,MET:0,TEACHABLE:1,HEAVY:2,UNKNOWN:3,'SENIORITY MISMATCH':4,HARD:5};
  let yr={kind:'NONE',gap:null,penalty:t(0),reason:''};
  for(const c of a.years_clauses){for(const k of ['equivalent_experience_accepted','legal_minimum','legal_conflict_confirmed'])bool(c[k]);
   let q={kind:'NONE',gap:null,penalty:t(0),reason:''};const req=R(c.required_years),rel=c.relevant_years===null?(c.years_domain in floors?t(floors[c.years_domain]):null):R(c.relevant_years);
   if(req&&(!ge(req,t(0))))bad('Negative required years');if(rel&&!ge(rel,t(0)))bad('Negative relevant years');
   if(c.relevant_years!==null&&!c.relevant_years_source.trim())bad('Years source required');
   if(!req){if(c.legal_minimum){q.kind='UNKNOWN';q.reason='Confirm the legal or contractual minimum'}}else if(!rel){q.kind='UNKNOWN';q.reason='Confirm documented years in the required work'}else{q.gap=sub(req,rel);
    const yearsLabel = value => policyNumber(fmt(value)).replace(/\.?0+$/, '');
    const known = c.relevant_years===null&&typeof HQ_SETTINGS!=="undefined"?HQ_SETTINGS.documented_years_labels[c.years_domain]:null;
    q.reason=`asks for ${yearsLabel(req)} years; you have ${known || "about "+yearsLabel(rel)} in the relevant work`;
    if(!gt(q.gap,t(0))){q.kind=ge(q.gap,t(0))?'TEACHABLE':'MET';q.reason=''}
    else if(c.legal_minimum){q.kind=c.relevant_years!==null&&c.legal_conflict_confirmed?'HARD':'UNKNOWN';q.reason+=q.kind==='HARD'?'; confirmed legal or contractual minimum':'; confirm exact tenure against the legal minimum'}
    else if(gt(q.gap,gapLimit)&&(ge(q.gap,t(5))||a.title_seniority)&&!c.equivalent_experience_accepted)q.kind='SENIORITY MISMATCH';
    else if(gt(q.gap,gapLimit)){q.kind='HEAVY';q.penalty=t('0.75')}else{q.kind='TEACHABLE';q.penalty=t('0.25')}}
   const higher = priority[q.kind]-priority[yr.kind] || Number(gt(q.penalty,yr.penalty))-Number(gt(yr.penalty,q.penalty)) ||
    Number(q.gap!==null)-Number(yr.gap!==null) || (q.gap && yr.gap && (Number(gt(q.gap,yr.gap))-Number(gt(yr.gap,q.gap)))) ||
    Number(q.reason>yr.reason)-Number(q.reason<yr.reason);
   if(higher>0)yr=q;
  }
  let A=C===null?null:sub(sub(add(t(2),mul(t(3),C)),yr.penalty),t(englishFlag ? '0.25' : '0'));if(A&&!ge(A,t(0)))A=t(0);
  const work=R(a.work),growth=R(a.growth);for(const v of [work,growth])if(v&&(!ge(v,t(0))||gt(v,t(5))))bad('Direction outside 0-5');
  const D=work&&growth?add(mul(t('0.7'),work),mul(t('0.3'),growth)):null;
  if(Object.keys(want).some(k=>!['want','actor','at'].includes(k)))bad('Invalid private Want');
  const w=want.want||'',wv={'':t('2.5'),Neutral:t('2.5'),Dream:t(5),Yes:t(4),No:t(0)};
  const dream = w === 'Dream' && (profile.recommendations?.dream_priority_at_zero_weight === true || gt(weight, t(0)));
  if(!(w in wv)||w&&(!want.actor||!want.actor.trim()||!want.at))bad('Explicit Want needs actor and time');if(w)date(want.at);const V=wv[w];
  const dl=a.deadline===null?null:date(a.deadline);let U=t('2.5');
  if(a.deadline_verified&&dl!==null){const delta=dl-n;if(delta>=0&&delta<=48*3600000)U=t(5);else if(delta>48*3600000&&delta<=7*86400000)U=t(4);else if(delta>7*86400000&&delta<=14*86400000)U=t(3)}
  if(a.imminent_filling_verified&&!ge(U,t(3)))U=t(3);
  const Q=A&&D?add(mul(sub(t(1),weight),add(add(mul(t('0.6'),A),mul(t('0.3'),D)),mul(t('0.1'),U))),mul(weight,V)):null;
  const checked=a.source_checked_at===null?null:date(a.source_checked_at);if(checked!==null&&checked-n>300000)bad('Source check is in the future');
  const fresh=checked!==null&&n-checked<=86400000,holds=[...(context.preparation_holds||[])];
  if(!context.packet_assessed)holds.push('packet unassessed');if(!context.base_cv_version||!context.cv_keyword_passed)holds.push('versioned base CV keyword check pending');
  if(!context.preparation_clear)holds.push('preparation clearance pending');if(context.adjudication_pending)holds.push('requirement adjudication pending');if(context.language_adjudication_pending||context.english_adjudication_pending)holds.push('Language clause adjudication pending');
  const half=C&&ge(C,t('0.5')),supported=half&&A&&ge(A,t('3.25'))||context.adjudication_pending&&context.plausible_half_coverage;
  let lane,reason;
  // Preserve the confirmed legal-years conflict.
  if(blockers.length||yr.kind==='HARD'){lane='Archive';reason='Confirmed restriction: '+[...blockers,...(yr.kind==='HARD'?[yr.reason]:[])].join('; ')}
  else if(context.owner_hold||w==='No'){lane='Monitor';reason=(typeof HQ_SETTINGS==="undefined"?"Owner recommendation hold":HQ_SETTINGS.recommendation_hold_reason)}
  else if(yr.kind==='SENIORITY MISMATCH'){lane='Monitor';reason='Seniority mismatch: '+yr.reason}
  else if(!a.source_open||!fresh||!a.eligibility_clear||!a.requirements_complete||C===null||a.urgency_conflict||yr.kind==='UNKNOWN'||a.deadline_verified&&dl!==null&&dl<n){lane='Verify';reason='Resolve source freshness, availability, eligibility or requirements'}
  else if(yr.kind==='HEAVY'){const high=D&&ge(D,t('3.5'));lane=dream&&half||high&&half&&ge(A,t('3.25'))||(dream||high)&&context.adjudication_pending&&context.plausible_half_coverage?'Stretch':'Monitor';reason=yr.reason+(holds.length?'; prepare/review: '+holds.join('; '):'')}
  else if(!context.owner_check_complete){lane=supported||!holds.length&&dream&&half?'Stretch':'Monitor';reason='Owner-hold check pending'+(lane==='Monitor'?'; low supported coverage':'')}
  else if(!holds.length&&half&&(ge(A,t(4))||dream)){lane='Ready';reason='Shared checks passed; honest application can go now; tailoring optional'}
  else if(supported){lane='Stretch';reason='Prepare/review: '+(holds.join('; ')||'teachable coverage gaps')}
  else{lane='Monitor';reason='Low supported coverage; reassess in weekly review'}
  let state=null;if(lane==='Verify'){state=context.verify_state||{due_at:new Date(n+86400000).toISOString(),previous_due_at:null,renewal_reason:''};date(state.due_at);if(state.previous_due_at&&(date(state.due_at)<=date(state.previous_due_at)||!state.renewal_reason.trim()))bad('Invalid Verify renewal')}
  let why=`Fits: ${matches.filter(m=>m.level!=='gap'&&m.evidence).map(m=>m.requirement).join(', ')||'coverage not established'}. Teachable gaps: ${matches.filter(m=>m.level!=='strong'||!m.evidence).map(m=>m.unsupported_scope||m.requirement).join(', ')||'none identified'}. ${lane}: ${reason}. Work model: ${context.work_model??'Unknown'}.`;
  if (yr.reason) why += ' ' + (yr.kind==='SENIORITY MISMATCH'?'Seniority mismatch':'Years') + ': ' + yr.reason + '.';
  if (D===null) why += ' Direction Unknown; review duties and growth before numeric ranking.';
  if (state?.renewal_reason) why += ' Verify renewed: ' + state.renewal_reason + '.';
  if (state && date(state.due_at)<=n) why += ' Verify overdue; resolve or explicitly renew with a reason.';
  why = why.replace(/\bE-\d+\b/g,'private evidence');
  return{rubric_version:LEAD_RUBRIC_VERSION,A:fmt(A),D:fmt(D),V:fmt(V),U:fmt(U),Q:fmt(Q),want:w||'Not set',lane,
   tags:lane==='Ready'?[...(w==='Dream'?['Dream']:[]),...(ge(A,t(4))?['Safe bet']:[])]:[],why,
   next_action:lane==='Verify'?(yr.kind==='UNKNOWN'?yr.reason||'Confirm documented years in the required work':'Check the exact source, eligibility and requirement clauses'):'',
   strip:context.applied?'Follow-up':'',label:context.applied?'Applied '+(context.applied_at||'date Unknown'):'',years_class:yr.kind,years_reason:yr.reason,verify_state:state};
 }
 return{rank,validate};
})();
const policyNumber=v=>{if(v===null||v===undefined)return 'Unknown';const[ns,ds='1']=String(v).split('/');let n=BigInt(ns),d=BigInt(ds),sign=n<0n?'-':'';if(n<0n)n=-n;n*=100n;let cents=n/d;if(2n*(n%d)>=d)cents++;return`${sign}${cents/100n}.${String(cents%100n).padStart(2,'0')}`};
function humanPolicyNotes(f){
 const s=String(f.summary||'Review the posting before deciding.');
 if(/\bE-\d+\b|[A-Za-z]:[\\/]|(?:work|evidence|audits|tools)[\\/]|\b(?:rubric|score|threshold|weighted)\b/i.test(s))throw Error('Put evidence references and scoring details in private agent notes.');
 return 'Lane: '+String(f.lane||'Verify')+'\nWhy it fits: '+s+'\nNext step: Review the original posting and remaining application checks.';
}
