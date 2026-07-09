#!/bin/bash
# Start OpenD Docker container (before US market open ~22:30 JST)
sudo docker start opend 2>&1
echo "OpenD 起動完了: $(date '+%Y-%m-%d %H:%M:%S %Z')"
