#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if (( $# == 0 )); then
    read "target?请输入现有 Aurora 程序目录的完整路径："
    [[ -n "$target" ]] || exit 1
    set -- --target "$target"
fi
print "请先关闭 Aurora 窗口。更新会重建 Mac 桌面组件并复制代码，保留记忆和模型。"
if [[ -x /opt/homebrew/bin/python3 ]]; then
    /opt/homebrew/bin/python3 install_update.py "$@"
else
    python3 install_update.py "$@"
fi
result=$?
if (( result != 0 )); then
    read "reply?请保留上方错误信息，按回车关闭…"
fi
exit $result
