"""검증 범위 안내와 실행 실패를 분리한다. 기존 저장 결과의 알려진 안내 문구도 수용한다."""
import re


def split_diagnostics(errors, warnings=()):
    """한도·원문 미일치 안내만 경고로 옮기며 DB 장애·응답 파싱 실패 등은 오류로 유지한다."""
    fatal=[];notices=list(warnings)
    for message in errors:
        if re.fullmatch(r'claim_extract: 주장 \d+개 중 앞의 \d+개만 검증합니다\.',message) or re.fullmatch(
                r'claim_extract: 원문에서 찾지 못한 주장 \d+개를 제외했습니다\.',message):
            notices.append(message)
        else:fatal.append(message)
    return fatal,list(dict.fromkeys(notices))
