"""Честный статус при пропуске вызовов из-за цены; применим и к сохранённым отчётам."""
from __future__ import annotations
import re
from tz_review.diagnostics import read_diagnostics,write_diagnostics


def cost_limit_note(note):
    return note.startswith('Ценовой лимит:') or note.startswith(('Проход ','Невыполнены проходы:')) and 'достигнут денежный бюджет api' in note.casefold()


def apply_budget_status(passport):
    data=read_diagnostics(passport)
    notes=[n for n in passport.notes if not n.startswith('TZ_REVIEW_DIAGNOSTICS=') and cost_limit_note(n)]
    if not data.get('cost_skipped_calls') and not notes:return False
    stages=[row['pass'] for row in data.get('passes',[]) if row.get('reason')=='cost_limit']
    stages += [row['pass'] for row in data.get('critic_skipped',[]) if row.get('reason')=='cost_limit']
    for note in notes:
        match=re.search(r'Проход ([^ ]+) не выполнен|Невыполнены проходы: ([^.]+)',note)
        if match:stages.append(match[1] or match[2])
    stages=list(dict.fromkeys(stages)) or ['вызов модели (этап указан в журнале)']
    if passport.status!='partial':data.setdefault('status_before_cost_correction',passport.status)
    passport.status='partial'
    summary='Пропущено из-за ценового лимита: '+', '.join(stages)+'. Полная проверка не выполнена.'
    if summary not in passport.notes:passport.notes.append(summary)
    skipped=data.get('cost_skipped_calls') or sum(bool(re.search(r'Проход .* не выполнен|Невыполнены проходы:',n)) for n in notes) or 1
    write_diagnostics(passport,**{**data,'cost_limited':True,'cost_skipped_calls':skipped,'cost_skipped_stages':stages})
    return True
