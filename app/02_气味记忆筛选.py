# -*- coding: utf-8 -*-
"""四项气味评分同页，之后记忆分类与体验评分；不使用麦克风。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment import main

if __name__ == "__main__":
    main("memory")
