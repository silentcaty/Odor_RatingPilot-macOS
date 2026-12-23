"""跟随已启用 --record-respiration 的实验，仅查看文件，不占用串口。"""
import sys
from respiration_viewer import main

if __name__ == '__main__':
    main(['--latest'] + sys.argv[1:])
