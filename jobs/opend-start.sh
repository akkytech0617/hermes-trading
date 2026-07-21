#!/bin/bash
# 米国市場の開始前（JST 22:30頃）にOpenDコンテナを起動する
sudo docker start opend 2>&1
echo "OpenD 起動完了: $(date '+%Y-%m-%d %H:%M:%S %Z')"
