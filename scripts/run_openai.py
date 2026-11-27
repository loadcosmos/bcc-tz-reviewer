"""Один проверяемый запуск OpenAI с закрытым ключом, логом и общим лимитом затрат."""
from __future__ import annotations
import argparse,fcntl,json,logging,math,os,subprocess,sys,uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from dotenv import dotenv_values

PRICES={'gpt-6.2-sol':(2.,.1,10.),'gpt-6.2-astra':(8.,.4,40.)}
PRICE_SOURCE='https://developers.openai.com/api/docs/pricing'
DEFAULT_LEDGER=str(Path.home()/'context/reports/bcc-hackathon/openai-spend-2026-11-27.json')

@contextmanager
def book(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix(path.suffix+'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        value=json.loads(path.read_text()) if path.exists() else {'limit_usd':4.5,'usage_cost_usd':0.,'budget_consumed_usd':0.,'reserved':{},'runs':[]}
        yield value
        path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
        fcntl.flock(lock,fcntl.LOCK_UN)

class ClockFormatter(logging.Formatter):
    def formatTime(self,record,datefmt=None):return datetime.fromtimestamp(record.created,ZoneInfo('Asia/Almaty')).isoformat(timespec='seconds')

def main():
    p=argparse.ArgumentParser();p.add_argument('input');p.add_argument('--output-dir',default='out');p.add_argument('-o','--output');p.add_argument('--model',choices=PRICES,default='gpt-6.2-sol');p.add_argument('--key-file',default=str(Path.home()/'.hermes/.env'));p.add_argument('--ledger',default=DEFAULT_LEDGER);p.add_argument('--budget-usd',type=float,default=1.25);p.add_argument('--log');p.add_argument('--baseline',action='store_true');p.add_argument('--context');p.add_argument('--timeout',type=float,default=60);p.add_argument('--budget-seconds',type=int,default=600)
    args=p.parse_args()
    if not math.isfinite(args.budget_usd) or args.budget_usd<=0:p.error('--budget-usd должен быть положительным')
    count=subprocess.run(['grep','-c','^TZ_REVIEW_OPENAI_API_KEY=',args.key_file],capture_output=True,text=True)
    if not count.stdout.strip().isdigit() or int(count.stdout.strip())<1:raise SystemExit('TZ_REVIEW_OPENAI_API_KEY не найден.')
    key=dotenv_values(args.key_file).get('TZ_REVIEW_OPENAI_API_KEY')
    if not key:raise SystemExit('TZ_REVIEW_OPENAI_API_KEY пуст.')
    ledger=Path(args.ledger);reservation=uuid.uuid4().hex
    with book(ledger) as state:
        remaining=state['limit_usd']-state['budget_consumed_usd']-sum(state['reserved'].values())
        cap=min(args.budget_usd,remaining)
        if cap<.15:raise SystemExit('Общий денежный бюджет исчерпан; запросы не отправлялись.')
        state['reserved'][reservation]=cap
    incoming,cached,outgoing=PRICES[args.model]
    os.environ.update(OPENAI_API_KEY=key,LLM_PROVIDER='openai_compat',OPENAI_BASE_URL='https://api.openai.com/v1',OPENAI_MODEL=args.model,CRITIC_MODEL=args.model,OPENAI_API_MODE='responses',OPENAI_REASONING_EFFORT='low',OPENAI_MAX_COMPLETION_TOKENS='4096',OPENAI_SERVICE_TIER='default',OPENAI_PRICE_INPUT=str(incoming),OPENAI_PRICE_CACHED=str(cached),OPENAI_PRICE_OUTPUT=str(outgoing),TZ_REVIEW_MAX_COST_USD=str(cap),TZ_REVIEW_PARALLELISM='3',TZ_REVIEW_BATCH_SIZE='8',TZ_REVIEW_BUDGET_S=str(args.budget_seconds),LLM_TIMEOUT=str(args.timeout),CRITIC_TOOLS='auto',TZ_REVIEW_ANALYSIS_MODE='multi')
    logger=logging.getLogger('tz_review');logger.setLevel(logging.INFO);logger.propagate=False
    formatter=ClockFormatter('%(asctime)s %(message)s');stream=logging.StreamHandler(sys.stdout);stream.setFormatter(formatter);logger.addHandler(stream)
    if args.log:
        path=Path(args.log);path.parent.mkdir(parents=True,exist_ok=True);handler=logging.FileHandler(path,encoding='utf-8');handler.setFormatter(formatter);logger.addHandler(handler)
    output=Path(args.output) if args.output else Path(args.output_dir)/(Path(args.input).stem+'.report.md')
    result=None;cost=0.;consumed=cap;code=1
    try:
        from tz_review import api
        from tz_review.diagnostics import read_diagnostics
        logger.info('Начало: %s; модель %s; режим Responses API.',Path(args.input).name,args.model)
        result=api.review(args.input,context_dir=args.context,baseline=args.baseline);api.save(result,str(output));diag=read_diagnostics(result.passport)
        cost=diag.get('usage_cost_usd',0);consumed=diag.get('budget_consumed_usd',0)
        usage={'model':result.passport.model_version,'usage_cost_usd':cost,'budget_consumed_usd':consumed,'price_per_million':{'input':incoming,'cached_input':cached,'output':outgoing},'pricing_source':PRICE_SOURCE,'service_tier':'default','usage':diag.get('openai_usage',[]),'review_id':result.review_id}
        output.with_suffix('.usage.json').write_text(json.dumps(usage,ensure_ascii=False,indent=2)+'\n')
        logger.info('Сохранён отчёт %s. Статус %s. Цена по usage $%.6f; консервативный расход $%.6f.',output.name,result.passport.status,cost,consumed)
        code={'complete':0,'partial':2,'failed':1}[result.passport.status]
    except Exception as error:logger.error('Запуск остановлен: %s. Детали с путями и ключами не выводятся.',type(error).__name__)
    finally:
        with book(ledger) as state:
            state['reserved'].pop(reservation,None);state['usage_cost_usd']+=cost;state['budget_consumed_usd']+=consumed
            state['runs'].append({'run':reservation,'review_id':result.review_id if result else None,'model':args.model,'usage_cost_usd':cost,'budget_consumed_usd':consumed,'finished_at':datetime.now(ZoneInfo('Asia/Almaty')).isoformat(),'status':result.passport.status if result else 'failed'})
            logger.info('Общий расход: usage $%.6f; с резервом неизвестного usage $%.6f; остаток до стопа $%.6f.',state['usage_cost_usd'],state['budget_consumed_usd'],state['limit_usd']-state['budget_consumed_usd']-sum(state['reserved'].values()))
    raise SystemExit(code)
if __name__=='__main__':main()
