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


def split_layout_text(text,context,chunk_size,chunk_overlap,splitter):
    """서술은 기존 분할기를 쓰고 표는 완전한 행과 반복 헤더·단위를 붙여 분할한다."""
    result=[];unit=''
    for block in re.split(r'(\[표 시작\].*?\[표 끝\])',text,flags=re.S):
        if not block.strip():continue
        if not block.startswith(TABLE_START):
            units=re.findall(r'[^\n]*단위\s*[:：][^\n]*',block)
            if units:unit=units[-1]
            result.extend(splitter.split_text(context+'\n'+block));continue
        lines=block.splitlines()[1:-1];headers=[];data=[];started=False
        for line in lines:
            cells=line.split('|')
            has_value=any(re.fullmatch(r'\s*\(?[-−△]?[\d,]+(?:\.\d+)?\)?\s*',v) for v in cells[1:])
            if re.sub(r'\s+','',cells[0]) in ('구분','과목','항목','계정과목','연도','사업연도'):
                has_value=False
            if line.startswith('[표 헤더] '):has_value=False
            if not started and cells[0].strip().startswith('[병합셀') and all(
                    not v.strip() or v.strip().startswith('[병합셀') or re.fullmatch(r'20\d{2}',v.strip()) for v in cells[1:]):
                has_value=False
            if has_value:started=True
            (data if started else headers).append(line)
        # 여러 줄 헤더와 표 앞의 단위를 매 청크에 유지한다. 긴 한 행은 중간에서 자르지 않는다.
        prefix='\n'.join([context,unit,TABLE_START,*headers]).strip()
        if not data:
            if len(prefix)+len(TABLE_END)>chunk_size:
                # 숫자 표가 아닌 장문 안내용 TABLE은 전체를 거대한 헤더로 만들지 않는다.
                result.extend(context+'\n'+unit+'\n'+TABLE_START+'\n[표 텍스트 조각: 열 해석은 원문 확인]\n'+piece+'\n'+TABLE_END
                              for piece in splitter.split_text('\n'.join(lines)))
            else:result.append(prefix+'\n'+TABLE_END)
            continue
        rows=[]
        for line in data:
            if rows and len(prefix)+len('\n'.join(rows+[line]))+len(TABLE_END)+2>chunk_size:
                result.append(prefix+'\n'+'\n'.join(rows)+'\n'+TABLE_END)
                overlap=[];length=0
                for old in reversed(rows):
                    if length+len(old)+1>chunk_overlap:break
                    overlap.insert(0,old);length+=len(old)+1
                rows=overlap
            rows.append(line)
        if rows:result.append(prefix+'\n'+'\n'.join(rows)+'\n'+TABLE_END)
    return result
