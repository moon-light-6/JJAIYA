"""XML 표의 논리 셀·원문 위치와 검색 청크의 행·헤더를 보존한다."""
import json
import re
from hashlib import sha256
from fin_research.ingestion.table_parser import extract_table_rows

TABLE_START='[표 시작]'
TABLE_END='[표 끝]'


def table_layout(table):
    """원본 셀 속성·빈 셀·병합 위치를 보존한 JSON 구조를 만든다."""
    return extract_table_rows(table)


def table_text(table):
    """숫자를 수정하지 않고 논리 열 위치를 유지해 표를 표시한다."""
    layout=table_layout(table);width=layout['logical_column_count'];lines=[TABLE_START]
    spans={}
    for row in layout['rows']:
        grid=['']*width
        for col,(remaining,anchor) in spans.items():grid[col]=f'[병합셀 {anchor}]'
        next_spans={c:(remaining-1,anchor) for c,(remaining,anchor) in spans.items() if remaining>1}
        for cell in row['cells']:
            col=cell['logical_column_start'];anchor=f"r{row['row_index']+1}c{col+1}"
            grid[col]='[중첩표: 별도 표 참조]' if cell.get('has_nested_table') else ' '.join(cell['text'].split()).replace('|','／')
            for offset in range(cell['colspan']):
                if offset:grid[col+offset]=f'[병합셀 {anchor}]'
                if cell['rowspan']>1:next_spans[col+offset]=(cell['rowspan']-1,anchor)
        header=bool(row['cells']) and all(c['tag']=='TH' for c in row['cells'])
        lines.append(('[표 헤더] ' if header else '')+' | '.join(grid))
        spans=next_spans
    lines.append(TABLE_END)
    def nested_tables(node):
        """직접 포함된 하위 표만 순회해 중첩 숫자가 부모 행에 합쳐지지 않게 한다."""
        for child in node:
            if child.tag=='TABLE':yield child
            else:yield from nested_tables(child)
    for nested in nested_tables(table):lines.append(table_text(nested))
    return '\n'.join(lines)


def table_metadata(element,locations):
    """표별 XPath와 원문 셀 구조를 문서 JSON에 저장한다. 모든 청크에 큰 JSON을 복제하지 않는다."""
    tables=[{'source_xpath':locations[id(t)]['xpath'],**table_layout(t)} for t in element.iter('TABLE')]
    if not tables:return {}
    text=json.dumps(tables,ensure_ascii=False,sort_keys=True)
    return {'table_layout_version':2,'table_structure_json':text,'table_structure_hash':sha256(text.encode()).hexdigest()}


_UNIT_LINE=re.compile(r'[^\n]*단위\s*[:：][^\n]*')
_UNIT_CELL=re.compile(r'단위\s*[:：]')
_COLUMN_WORDS=('구분','과목','항목','계정과목','연도','사업연도')
# 현금흐름표의 활동 구분. 이 이름이 나오면 앞 구간의 하위 구간(비현금항목의 조정 등)을 끝낸다.
_ACTIVITY=re.compile(r'(?:영업|투자|재무)\s*활동\s*(?:으로\s*인한\s*)?현금\s*흐름')
SECTION_MARK='[표 구간] '
CAPTION_MARK='[표 설명] '
_MAX_CAPTION=120


def _has_value(line,started):
    """숫자 값이 있는 본문 행인지. 열 이름 행·병합 머리글 행은 본문이 아니다(기존 판정 유지)."""
    cells=line.split('|')
    has_value=any(re.fullmatch(r'\s*\(?[-−△]?[\d,]+(?:\.\d+)?\)?\s*',v) for v in cells[1:])
    if re.sub(r'\s+','',cells[0]) in _COLUMN_WORDS:
        has_value=False
    if line.startswith('[표 헤더] '):has_value=False
    if not started and cells[0].strip().startswith('[병합셀') and all(
            not v.strip() or v.strip().startswith('[병합셀') or re.fullmatch(r'20\d{2}',v.strip()) for v in cells[1:]):
        has_value=False
    return has_value


def _section_label(line):
    """값 없이 구간 이름만 있는 행(예: '투자활동현금흐름 : |  |')의 이름. 구간 행이 아니면 None."""
    if line.startswith('[표 헤더] '):return None
    cells=line.split('|');first=cells[0].strip()
    if not first or first.startswith('[병합셀') or re.sub(r'\s+','',first) in _COLUMN_WORDS:return None
    others=[c.strip() for c in cells[1:]]
    if first.endswith((':','：')) or (others and all(not c or c.startswith('[병합셀') for c in others)):
        return first.rstrip(':：').strip() or None
    return None


def _table_units(lines):
    """표 안의 단위 셀(예: '(단위: 천원)'). 단위만 있는 표와 제목 표의 단위를 다음 표 본문에 전달한다."""
    return [cell.strip() for line in lines for cell in line.removeprefix('[표 헤더] ').split('|') if _UNIT_CELL.search(cell)]


def _unit_only(lines):
    cells=[cell.strip() for line in lines for cell in line.removeprefix('[표 헤더] ').split('|') if cell.strip()]
    return bool(cells) and all(_UNIT_CELL.search(cell) for cell in cells)


def _caption(block):
    """표 바로 앞 문단의 마지막 문장(예: '…내용은 다음과 같습니다.'). 단위 줄·검색 문맥 줄·긴 문단은 쓰지 않는다."""
    lines=[line.strip() for line in block.splitlines() if line.strip()]
    if not lines:return ''
    last=lines[-1]
    if last.startswith('[검색 문맥') or _UNIT_LINE.fullmatch(last) or len(last)>_MAX_CAPTION:return ''
    return last


def split_layout_chunks(text,context,chunk_size,chunk_overlap,splitter):
    """서술은 기존 분할기를 쓰고 표는 완전한 행과 반복 헤더·단위·구간을 붙여 분할한다.

    반환 항목: text와, 표 조각이면 table_index(문서 안 표 순서)·table_unit·table_section(조각 첫 행의 구간)·
    table_sections(조각에 걸친 구간들)·table_caption. 원문에 없는 값은 넣지 않는다.
    원문 행과 열은 바꾸지 않고, 구간·설명 표시는 [표 구간]·[표 설명] 머리 줄로만 덧붙인다.
    """
    result=[];unit='';caption='';table_index=0;pending_unit=None
    for block in re.split(r'(\[표 시작\].*?\[표 끝\])',text,flags=re.S):
        if not block.strip():continue
        if not block.startswith(TABLE_START):
            if pending_unit:result.append(pending_unit);pending_unit=None  # 표가 이어지지 않은 단위 표는 제자리에 남긴다
            units=_UNIT_LINE.findall(block)
            if units:unit=units[-1]
            caption=_caption(block)
            result.extend({'text':piece} for piece in splitter.split_text(context+'\n'+block));continue
        lines=block.splitlines()[1:-1]
        table_index+=1
        found=_table_units(lines)
        if _unit_only(lines):
            # 단위만 있는 표는 따로 조각을 만들지 않고 다음 표 본문에 붙인다. 뒤에 표가 없으면 원래대로 남긴다.
            unit=found[-1]
            pending_unit={'text':context+'\n'+block.strip(),'table_index':table_index,'table_unit':unit}
            continue
        numeric=any(_has_value(line,True) for line in lines)
        headers=[];data=[];started=False
        for line in lines:
            # 숫자 표에서 머리글 뒤의 구간 행은 본문으로 둔다. 머리글로 반복하면 다른 구간 조각에도 붙는다.
            if not started and numeric and headers and _section_label(line):started=True
            if _has_value(line,started):started=True
            (data if started else headers).append(line)
        if found:unit=found[-1]
        meta={'table_index':table_index}
        if unit:meta['table_unit']=unit.strip()
        if caption:meta['table_caption']=caption
        caption_line=[CAPTION_MARK+caption] if caption else []
        caption='';pending_unit=None
        # 여러 줄 헤더와 표 앞의 단위를 매 청크에 유지한다. 긴 한 행은 중간에서 자르지 않는다.
        prefix='\n'.join([context,unit,*caption_line,TABLE_START,*headers]).strip()
        if not data:
            if len(prefix)+len(TABLE_END)>chunk_size:
                # 숫자 표가 아닌 장문 안내용 TABLE은 전체를 거대한 헤더로 만들지 않는다.
                result.extend({'text':context+'\n'+unit+'\n'+TABLE_START+'\n[표 텍스트 조각: 열 해석은 원문 확인]\n'+piece+'\n'+TABLE_END,**meta}
                              for piece in splitter.split_text('\n'.join(lines)))
            else:result.append({'text':prefix+'\n'+TABLE_END,**meta})
            continue
        # 행마다 그 행이 속한 구간(활동 구분 > 하위 구간)을 기록한다.
        paths=[];top=sub=None
        for line in data:
            label=_section_label(line) if numeric else None
            if label and _ACTIVITY.search(label):top,sub=label,None
            elif label:sub=label
            paths.append(' > '.join(x for x in (top,sub) if x))
        reserve=max((len(SECTION_MARK)+len(p)+1 for p in paths if p),default=0)

        def emit(start,end):
            covered=list(dict.fromkeys(p for p in paths[start:end] if p))
            section=paths[start]
            head=prefix.replace(TABLE_START,(SECTION_MARK+section+'\n' if section else '')+TABLE_START,1)
            item={'text':head+'\n'+'\n'.join(data[start:end])+'\n'+TABLE_END,**meta}
            if section:item['table_section']=section
            if covered:item['table_sections']=' ; '.join(covered)
            result.append(item)

        start=0;size=0
        for index,line in enumerate(data):
            if index>start and len(prefix)+reserve+size+len(line)+len(TABLE_END)+2>chunk_size:
                emit(start,index)
                back=index;length=0
                while back>start+1 and length+len(data[back-1])+1<=chunk_overlap:
                    back-=1;length+=len(data[back])+1
                start=back;size=sum(len(row)+1 for row in data[start:index])
            size+=len(line)+1
        if start<len(data):emit(start,len(data))
    if pending_unit:result.append(pending_unit)
    return result


def split_layout_text(text,context,chunk_size,chunk_overlap,splitter):
    """split_layout_chunks의 조각 본문만 돌려준다(기존 호출 호환)."""
    return [item['text'] for item in split_layout_chunks(text,context,chunk_size,chunk_overlap,splitter)]
