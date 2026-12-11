"""표 중간에서 시작하는 검색 조각에 제목 줄을 붙인다."""
from fin_research.retrieval.table_header import MARK, with_table_header

CHUNKS = {
    'x_0009_01': ('[검색 문맥 | 주석 | 매출채권]\n(1) 구성내역은 다음과 같습니다.\n(단위:백만원)\n'
                  '구 분 | 당기말 | 전기말\n매출채권 | 3,221 | 4,940\n미수금 | 1,358,311 | 895,334'),
    'x_0009_02': '미수금 | 1,358,311 | 895,334\n미청구공사 | 3,975,124 | 4,727,487',
    'x_0009_03': '미청구공사 | 3,975,124 | 4,727,487\n보증금 | 589,918 | 490,084',
}


def added(chunk_id, chunks=CHUNKS):
    return with_table_header(chunks[chunk_id], chunk_id, chunks)


def test_a_piece_that_starts_mid_table_gets_the_column_names_and_unit():
    assert added('x_0009_02') == f'{MARK}\n(단위:백만원)\n구 분 | 당기말 | 전기말\n\n{CHUNKS["x_0009_02"]}'


def test_the_title_is_found_two_pieces_back():
    assert '구 분 | 당기말 | 전기말' in added('x_0009_03')


def test_a_piece_that_has_its_own_title_is_left_alone():
    assert added('x_0009_01') == CHUNKS['x_0009_01']


def test_the_title_of_the_next_table_in_the_overlap_is_not_used():
    chunks = {
        'x_0036_01': ('[제공한 지급보증] | (단위:백만원)\n피보증처 | 보증한도 | 보증금액\n외 | 283,000 | 270,000\n'
                      '계 | 16,008,635 | 15,995,635\n[제공받은 지급보증] | (단위:천USD, 백만원)'),
        'x_0036_02': ('계 | 16,008,635 | 15,995,635\n[제공받은 지급보증] | (단위:천USD, 백만원)\n'
                      '보증처 | 보증한도 | 보증금액'),
    }
    head = added('x_0036_02', chunks).split('\n\n')[0]
    assert '[제공한 지급보증]' in head and '피보증처' in head
    assert '제공받은' not in head


def test_a_title_from_before_a_paragraph_is_not_borrowed():
    chunks = {'x_0001_01': '구 분 | 당기말 | 전기말\n자산 | 100 | 200\n다음은 다른 내용입니다.\n기타 | 10 | 20',
              'x_0001_02': '기타 | 10 | 20\n합계 | 30 | 40'}
    assert added('x_0001_02', chunks) == chunks['x_0001_02']
