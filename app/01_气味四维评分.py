# -*- coding: utf-8 -*-
"""四项 7 分量表同页，全部选择后空格/按钮继续；默认演示。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment import main

if __name__ == "__main__":
    main("dimensions")
