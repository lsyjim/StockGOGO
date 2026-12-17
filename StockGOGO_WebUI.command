#!/bin/zsh
# 在 Finder 雙擊即可啟動新版「科技藍」介面（等同在專案資料夾執行 python main_web.py）。
# 輸出會寫到 log/webui_YYYYMMDD.log。
cd "$(dirname "$0")" || exit 1
for PY in "$STOCKGOGO_PYTHON" /opt/anaconda3/bin/python "$HOME/anaconda3/bin/python" "$HOME/miniconda3/bin/python" "$(command -v python3)"; do
  if [ -n "$PY" ] && [ -x "$PY" ] && "$PY" -c "import webview" >/dev/null 2>&1; then
    nohup "$PY" main_web.py >/dev/null 2>&1 &
    disown
    exit 0
  fi
done
osascript -e 'display alert "StockGOGO 新介面無法啟動" message "找不到已安裝 pywebview 的 Python。請在終端機執行：pip install -r requirements-webui.txt"'
exit 1
