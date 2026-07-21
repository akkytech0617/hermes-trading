#!/bin/bash
# 米国市場が閉まっている日本の営業時間中にOpenDコンテナを停止する
sudo docker stop opend 2>&1
echo "OpenD 停止完了: $(date '+%Y-%m-%d %H:%M:%S %Z')"
