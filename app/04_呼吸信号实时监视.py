"""空闲时单独读取嗅觉仪，不发送任何阀门命令；勿与实验程序同时运行。"""
import sys
from respiration_viewer import main

if __name__ == '__main__':
    main(['--serial'] + sys.argv[1:])
