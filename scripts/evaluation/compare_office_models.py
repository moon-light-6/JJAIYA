"""저장소 경로와 무관하게 고정 자료 기반 모델 비교 도구를 실행한다."""
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'src'),str(root)]
from evaluation.office_compare import main
if __name__=='__main__':main()
