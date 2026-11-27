from __future__ import annotations

from tz_review.linting import is_injection
from tz_review.models import Block


class DocumentStore:
    """Изолированное чтение заранее разобранных блоков: ни путей ОС, ни eval."""
    def __init__(self,blocks: list[Block]):
        self.blocks = [b for b in blocks if not is_injection(b)]
        self.by_id = {b.id:b for b in self.blocks}
        self.read_ids: set[str] = set()

    def glossary(self) -> list[Block]:
        return [b for b in self.blocks if any(word in (b.section+' '+b.source).lower() for word in ('глоссар','термин','glossary','словар'))]

    def execute(self,name: str,args: dict) -> dict:
        if not isinstance(args,dict):
            return {'error':'Аргументы должны быть объектом.'}
        expected = {'get_block':'id','search_document':'query','list_section':'path','get_glossary':None}
        if name not in expected:
            return {'error':'Инструмент не разрешён.'}
        key = expected[name]
        if set(args) != ({key} if key else set()) or key and (not isinstance(args[key],str) or not args[key].strip()):
            return {'error':'Неверные аргументы читающего инструмента.'}
        if name == 'get_block':
            found = [self.by_id[args[key]]] if args[key] in self.by_id else []
        elif name == 'search_document':
            query = args[key].casefold()
            found = [b for b in self.blocks if query in b.text.casefold() or query in b.section.casefold()]
        elif name == 'list_section':
            path = args[key].casefold()
            found = [b for b in self.blocks if path in b.section.casefold()]
        else:
            found = self.glossary()
        # Предсказуемый предел ответа инструмента, усечение отмечается явно.
        limited = found[:80]
        self.read_ids.update(b.id for b in limited)
        return {'blocks':[b.model_dump() for b in limited], 'total':len(found),'truncated':len(found)>len(limited)}
