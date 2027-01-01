#!/bin/bash
# Finder may start us in $HOME. Launch all child processes from this project.
set -eu
cd -P -- "$(dirname -- "$0")/.."
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV __PYVENV_LAUNCHER__ QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH
export PYTHONNOUSERSITE=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYGAME_HIDE_SUPPORT_PROMPT=1

python="${ODOR_PYTHON:-}"
if [[ -z "$python" ]]; then
    for candidate in /Applications/PsychoPy.app/Contents/MacOS/python \
                     "$HOME/Applications/PsychoPy.app/Contents/MacOS/python" \
                     "$PWD/.venv/bin/python"; do
        if [[ -x "$candidate" ]]; then python="$candidate"; break; fi
    done
fi
if [[ ! -f "$python" || ! -x "$python" ]]; then
    if [[ "${ODOR_FINDER:-}" == 1 ]]; then
        /usr/bin/osascript -e 'display alert "找不到 PsychoPy" message "请将 PsychoPy.app 放进应用程序，再运行 02 环境检查。"'
    fi
    echo "未找到可执行的 Python。请将 PsychoPy.app 放入“应用程序”，或通过 ODOR_PYTHON 指定解释器完整路径。" >&2
    exit 1
fi
# py2app bundles keep the standard library (including encodings) in Resources.
# Set this in the parent shell so QProcess, pyglet and observer inherit it.
if [[ "$python" == *.app/Contents/MacOS/python* ]]; then
    export PYTHONHOME="${python%/MacOS/*}/Resources"
    if [[ -f "$PYTHONHOME/lib/python3.11/certifi/cacert.pem" && -z "${SSL_CERT_FILE:-}" ]]; then
        export SSL_CERT_FILE="$PYTHONHOME/lib/python3.11/certifi/cacert.pem"
    fi
fi
case "${1:-}" in
    --check) shift; exec "$python" -B macos/check.py "$@" ;;
    --test)  shift; export QT_QPA_PLATFORM=offscreen
             exec "$python" -B -c 'import unittest; unittest.main(module=None)' discover -s tests "$@" ;;
    *)       exec "$python" -B run.py "$@" ;;
esac
