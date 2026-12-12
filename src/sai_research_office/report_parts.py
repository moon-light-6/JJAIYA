"""보고서의 주제 경계와 코드 생성 표를 원문 내용으로 확인한다."""
import re
from decimal import Decimal


def sections(text):
    """제목을 포함한 절을 그대로 보존한다. 숫자·표 행을 잘라내지 않는다."""
    return [part for part in re.split(r'(?m)(?=^## )',text) if part.strip()]


def heading(part):
    """두 번째 수준 제목만 읽는다."""
    match = re.match(r'^##\s+(.+)',part)
    return match[1].strip() if match else ''


def topic_sections(text, plan, topic):
    """영문 주제 ID와 승인된 한글 제목을 함께 사용한다."""
    titles = {topic} | {s.get('title',s['id']) for s in plan.get('subtopics',[]) if s['id']==topic}
    return '\n\n'.join(p.strip() for p in sections(text) if heading(p) in titles)


def verification_report(run, target):
    """새로 독립 검증한 장부와 코드가 재생성한 내용이 같은 표만 중복 추출에서 제외한다."""
    from .fact_ledger import ledger_table
    from fin_research.research.nodes.writer import statements_section
    from fin_research.research.state import Finding
    facts = run.fact_ledger.get(target.key,[])
    expected = {'검증된 수치 장부':ledger_table(facts)} if facts else {}
    numbers = [n for f in run.findings.get(target.key,[]) for q in f.get('question_results',[])
               for n in q.get('numbers',[]) if n.get('unit')=='원' and not n['metric'].startswith(('difference:','growth_rate:'))]
    def checked(number):
        return any(f['metric']==number['metric'] and f['unit']==number['unit'] and
            f['context']==number['context'] and Decimal(f['value'])==Decimal(number['value']) for f in facts)
    if numbers and all(checked(n) for n in numbers):
        try:
            expected['재무제표 원문'] = '## 재무제표 원문\n\n'+statements_section(
                [Finding.model_validate(f) for f in run.findings.get(target.key,[])])
        except ValueError:
            pass  # 과거 형식 또는 검증 불명확 표는 기존 추출·검증 경로에 남긴다.
    from .verification_notes import TITLE, verified_note_section
    note_section = verified_note_section(run, target)
    remaining, checked_sections = [], []
    for part in sections(run.drafts.get(target.key,'')):
        title = heading(part)
        if note_section and title == TITLE and part.strip() == note_section.strip():
            checked_sections.append({'title': title, 'method': 'separate_review_metadata_exact_render_match'})
        elif title in expected and part.strip()==expected[title].strip():
            checked_sections.append({'title':title,'method':'fresh_db_verification_and_exact_render_match'})
        else:
            remaining.append(part)
    return '\n\n'.join(remaining), checked_sections
