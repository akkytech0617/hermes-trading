#!/bin/bash
# Stop OpenD Docker container (daily during JP business hours when US market is closed)
sudo docker stop opend 2>&1
echo "OpenD 停止完了: $(date '+%Y-%m-%d %H:%M:%S %Z')"
