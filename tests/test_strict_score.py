import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'eval'))
from strict_score import evaluate_run


def run(title,reason,quote=None,kind='incomplete',category='defect'):
    source='Требование: при необходимости отправить код SMS. Отдельный текст, не относящийся к условию SMS.'
    return {'blocks':[{'id':'B001','text':source}],'passport':{'notes':[]},'findings':[{'id':'F-01','kind':kind,'category':category,'status':'confirmed','title':title,'rationale':reason,'evidence':[{'block_id':'B001','quote':quote or source}]}]}
GOLD={'defects':[{'id':'D1','class':'incomplete','quotes':['при необходимости отправить код SMS'],'note':'Когда нужен код подтверждения?'}],'traps':[{'id':'T1','quote':'при необходимости отправить код SMS','why_not_defect':'Условие определено в другом документе.'}],'residual':[]}


def test_full_block_plus_generic_error_reason_does_not_match_defect_or_trap():
    score=evaluate_run(GOLD,run('Ошибки и сбои','Поведение при ошибке не описано.'))
    assert score['soft_found_count']==1 and score['found_count']==0
    assert len(score['soft_trap_triggers'])==1 and not score['trap_triggers']


def test_verified_short_focus_matches_the_actual_problem():
    score=evaluate_run(GOLD,run('Неясное условие SMS','Не задано условие отправки кода SMS.','отправить код SMS'))
    assert score['found_count']==1 and score['matched_defects']['D1']['finding']['evidence'][0]['_fragment']


def test_non_atomic_question_cannot_match_an_ambiguity_by_category_alias():
    gold={'defects':[{'id':'D1','class':'ambiguity','quotes':['при необходимости отправить код SMS'],'also_accept':['question_to_customer']}],'traps':[],'residual':[]}
    score=evaluate_run(gold,run('Несколько независимых действий','Отправить код SMS — самостоятельное действие.',kind='non_atomic',category='question'))
    assert score['found_count']==0


def test_trap_explanation_cannot_supply_the_positive_matching_words():
    score=evaluate_run(GOLD,run('Другой документ','Условие определено в другом документе.'))
    assert not score['trap_triggers']
