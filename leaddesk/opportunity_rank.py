"""Project-chat ranking: payment 30, fit 25, clarity 20, schedule 15, freshness 10."""
import math
import re
from datetime import datetime, timezone, date
from .common import RuleError

DEFAULTS={'target_hourly':500,'weekly_hours':20,'active_projects':0}

def number(value,label,minimum=0,maximum=1e12):
    try:
        if isinstance(value,bool):raise ValueError()
        result=float(value)
        if not math.isfinite(result) or not minimum<=result<=maximum:raise ValueError()
        return result
    except (ValueError,TypeError):raise RuleError('Enter a valid '+label+'.') from None

def validate_preferences(values):
    out={**DEFAULTS,**{k:v for k,v in values.items() if k in DEFAULTS}}
    out['target_hourly']=number(out['target_hourly'],'hourly target',1,1e7)
    out['weekly_hours']=number(out['weekly_hours'],'weekly capacity',1,168)
    active=number(out['active_projects'],'active project count',0,100)
    if active!=int(active):raise RuleError('Use a whole active project count.')
    out['active_projects']=int(active)
    return out

def validate_assessment(values):
    if not isinstance(values,dict):raise RuleError('Invalid project estimates.')
    out={}
    for field,label,low,high in [('budget_amount','budget amount',0,1e12),('fee_percent','fee percentage',0,100),
                               ('effort_min','minimum effort',.1,100000),('effort_max','maximum effort',.1,100000),('inr_rate','INR conversion rate',.000001,1e8)]:
        if values.get(field) not in ('',None):out[field]=number(values[field],label,low,high)
    if 'effort_min' in out and 'effort_max' in out and out['effort_min']>out['effort_max']:raise RuleError('Maximum effort must be at least minimum effort.')
    currency=str(values.get('currency') or '').upper()
    if currency and not re.fullmatch('[A-Z]{3}',currency):raise RuleError('Use a three-letter currency code.')
    if currency:out['currency']=currency
    unit=values.get('budget_unit')
    if unit:
        if unit not in ('project','hour'):raise RuleError('Choose project or hourly budget.')
        out['budget_unit']=unit
    deadline=str(values.get('deadline') or '')
    if deadline:
        try:date.fromisoformat(deadline)
        except ValueError:raise RuleError('Use a valid deadline date.') from None
        out['deadline']=deadline
    return out

def rank_opportunity(item,category,preferences=None,at=None):
    prefs=validate_preferences(preferences or {})
    at=at or datetime.now(timezone.utc)
    source=dict(item.get('source_assessment',{}))
    # Older stored feed rows contain our own canonical budget string, not typed fields.
    if item.get('source')=='Freelancer' and source.get('budget_amount') is None:
        match=re.fullmatch(r'(\d+(?:\.\d+)?)(?: – \d+(?:\.\d+)?)? ([A-Z]{3})( / hour| project budget)',item.get('budget',''))
        if match:source.update(budget_amount=float(match[1]),currency=match[2],budget_unit='hour' if match[3]==' / hour' else 'project')
    a={**source,**item.get('assessment',{})}
    text=(item.get('title','')+' '+item.get('description','')).lower()
    unknown=[]
    # These are editable planning ranges, never claimed observations of actual effort.
    suggested=(8,24) if re.search(r'landing page|small fix|bug fix',text) else (80,200) if category=='Mobile apps' else (24,80)
    effort_min=a.get('effort_min',suggested[0]);effort_max=a.get('effort_max',suggested[1])
    if not a.get('effort_min') or not a.get('effort_max'):unknown.append('Effort uses an editable planning estimate')
    # A single entered bound must never invert the effective range.
    if effort_min>effort_max:
        if not a.get('effort_max'):effort_max=effort_min
        else:effort_min=effort_max
        unknown.append('Complete both effort bounds to confirm the range')
    amount=a.get('budget_amount');currency=a.get('currency','')
    rate=1 if currency=='INR' else a.get('inr_rate')
    fee=a.get('fee_percent');unit=a.get('budget_unit','project')
    if amount is None:unknown.append('Budget needs confirmation')
    if not currency or rate is None:unknown.append('Currency conversion needs confirmation')
    if fee is None:unknown.append('Platform fees need confirmation')
    gross_inr=amount*rate if amount is not None and rate is not None else None
    net_hourly=None
    if gross_inr is not None and fee is not None:
        net_hourly=gross_inr*(1-fee/100)/(effort_max if unit=='project' else 1)
    payment=round(30*min(1,net_hourly/prefs['target_hourly']),1) if net_hourly is not None else 0
    fit=25 if category!='Other — review fit' else 0
    description=item.get('description','')
    clarity=(10 if len(description)>400 else 5 if len(description)>100 else 0)
    clarity+=5 if re.search(r'\b(deliver|build|implement|fix|create|requirements|milestone)\w*\b',text) else 0
    clarity+=5 if re.search(r'acceptance|test|handover|specification',text) else 0
    schedule=0;weeks_needed=effort_max/prefs['weekly_hours']
    if prefs['active_projects']>=1:unknown.append('One main project is already active; confirm a later start')
    elif a.get('deadline'):
        days=(date.fromisoformat(a['deadline'])-at.date()).days
        capacity=max(0,days/7*prefs['weekly_hours'])
        schedule=15 if capacity>=effort_max else 7 if capacity>=effort_min else 0
    else:
        schedule=5;unknown.append('Deadline needs confirmation')
    age=None
    try:
        published=datetime.fromisoformat(item.get('published','').replace('Z','+00:00'))
        if not published.tzinfo:published=published.replace(tzinfo=timezone.utc)
        age=(at-published).total_seconds()/86400
        if age<0:age=None
    except (ValueError,TypeError):pass
    fresh=10 if age is not None and age<=3 else 6 if age is not None and age<=14 else 2 if age is not None and age<=30 else 0
    if age is None:unknown.append('Posting date needs confirmation')
    parts=[{'label':'Payment value after entered platform fees','value':payment,'max':30},
           {'label':'Website or app project fit','value':fit,'max':25},{'label':'Scope clarity signals (estimate)','value':clarity,'max':20},
           {'label':'Schedule fit at your weekly capacity','value':schedule,'max':15},{'label':'Freshness','value':fresh,'max':10}]
    questions=['Effort is a planning estimate. Verify scope, total fees, taxes, currency conversion and payment terms; net value here deducts only entered platform fees.',
               'Verify the client and current availability on the original listing. No legitimacy check has been completed.']
    if item.get('location')!='Worldwide':questions.append('Check location, timezone and work eligibility.')
    flags=['Unverified client']
    if re.search(r'pay.*(registration|deposit)|unpaid|crypto wallet|telegram',description,re.I):flags.append('Review payment/contact wording; keyword flag only')
    return {'score':round(sum(p['value'] for p in parts),1),'parts':parts,'provisional':bool(unknown),'uncertainties':unknown,
            'questions':questions,'client_flags':flags,'category':category,'net_hourly_inr':round(net_hourly,2) if net_hourly is not None else None,
            'gross_project_inr':gross_inr if unit=='project' else None,'effort_min':effort_min,'effort_max':effort_max,
            'weeks_needed':round(weeks_needed,1),'age_days':age,'inputs':a,'target_hourly':prefs['target_hourly']}
