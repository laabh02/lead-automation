"""Evidence-based drafts without a paid model or invented revenue claims."""


def compose(lead, settings, followup=False):
    name = lead['name'].replace('\r', ' ').replace('\n', ' ')[:120]
    portfolio = settings.get('portfolio', 'https://thelaabhvarma.netlify.app')
    signature = settings.get('sender_name', 'Laabh')
    if followup:
        return (f'Re: Website idea for {name}',
                f"Hi {name} team,\n\nFollowing up on my website note. If a redesign or a clearer enquiry experience is on your list, I would be happy to discuss what would be useful for your business.\n\nYou can see my work here: {portfolio}\n\nWould a short conversation be useful?\n\n{signature}\n\nIf this is not relevant, let me know and I will not follow up.")
    issues = lead.get('audit', {}).get('issues', [])
    if issues:
        priority = {'contact': 0, 'https': 1, 'viewport': 2, 'title': 3}
        finding = sorted(issues, key=lambda x: priority.get(x.get('code'), 9))[0]
        opener = f"I was looking at {lead['website']} and noticed that {finding['pitch']}. This is from a basic website check, so I would want to verify it with you."
    else:
        opener = f"I came across {name} and wanted to ask whether improving your website or enquiry experience is something you are considering."
    body = (f"Hi {name} team,\n\n{opener}\n\nI design and build custom business websites. I would be happy to suggest a focused improvement around your services and how visitors get in touch.\n\nMy work: {portfolio}\n\nWould you be open to a short conversation?\n\n{signature}\n\nIf this is not relevant, let me know and I will not follow up.")
    return f'Website idea for {name}', body
