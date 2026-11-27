"""Диагностика внутри разрешённого контрактом Passport.notes, без изменения models.py."""
from __future__ import annotations
import json

PREFIX='TZ_REVIEW_DIAGNOSTICS='


def read_diagnostics(passport):
    for note in reversed(passport.notes):
        if note.startswith(PREFIX):
            try:
                value=json.loads(note[len(PREFIX):])
                return value if isinstance(value,dict) else {}
            except ValueError: return {}
    return {}


def write_diagnostics(passport,**fields):
    value=read_diagnostics(passport); value.update(fields)
    passport.notes[:]=[note for note in passport.notes if not note.startswith(PREFIX)]
    passport.notes.append(PREFIX+json.dumps(value,ensure_ascii=False,separators=(',',':')))
