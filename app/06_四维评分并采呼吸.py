"""四维评分同时记录呼吸；先关闭04，运行本程序后用05查看波形。"""
import sys
from experiment import main

if __name__ == '__main__':
    if '--record-respiration' not in sys.argv:
        sys.argv.append('--record-respiration')
    main('dimensions')
