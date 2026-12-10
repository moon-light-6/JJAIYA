"""설치 전에도 저장소 루트에서 SAI Research Office를 실행한다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sai_research_office.cli import main

if __name__ == '__main__':
    main()
