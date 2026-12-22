"""Explainable research priorities. These scores are not financial forecasts."""
import re


def rank_lead(lead):
    category=lead.get('category','')
    fit={'Home services':25,'Dental practices':25,'Clinics':25,'Property services':25,
         'Consultants':22,'Hospitality':18}.get(category,10)
    audit=lead.get('audit') or {}
    listed=lead.get('website_status') or ('website' if lead.get('website') else 'no_website_listed')
    readable=audit.get('status')=='checked'
    if listed in ('no_website_listed','social_only'):
        need=25
    elif readable:
        weights={'contact':22,'viewport':12,'title':6,'https':8}
        need=min(45,sum(weights.get(code,0) for code in {x.get('code') for x in audit.get('issues',[])}))
    else:
        need=0
    contact=(15 if lead.get('email') else 0)+(5 if lead.get('phone') else 0)
    complete=bool(lead.get('name') and re.fullmatch(r'(node|way|relation):\d+',lead.get('source_key',''))
                  and lead.get('latitude') is not None and lead.get('longitude') is not None)
    evidence=(5 if complete else 0)+(5 if readable else 0)
    parts=[{'label':'Website-project fit (estimate)','value':fit,'max':25},
           {'label':'Website opportunity'+(' (listing only)' if listed!='website' else ''),'value':need,'max':45},
           {'label':'Published contact options','value':contact,'max':20},
           {'label':'Evidence readiness','value':evidence,'max':10}]
    return {'score':sum(x['value'] for x in parts),'parts':parts,'provisional':not readable,
            'budget':'Unknown','roi':'Not measured'}
