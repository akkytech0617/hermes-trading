# config/seed

これらは初期シード案（ドラフト）であり、自動ではどこにも投入されない。

実際の ledger への投入は、cutover 手順で以下のコマンドを使って手動で行う。

```bash
trade-core policy upsert --policy-id p1 --version 1 --status active \
  --capital-share 1.0 --hypothesis "..." --params-file config/seed/initial_policy.json

trade-core universe add --kind sector_etf XLK XLF XLE XLV XLI
trade-core universe add --kind stock AAPL MSFT NVDA AMZN GOOGL
```

投入前後は `trade-core policy list`、`trade-core universe list`、
`trade-core context policy` で確認すること。
