
> **凍結文書（2026-07-24 凍結）**
> このリポジトリレビューは凍結された設計履歴です。指摘事項は WP3.5 等で対応済み。現行仕様は `docs/DATA_CONTRACT.md`・`docs/RUNBOOK.md`・実装コードを参照。以後更新しない。

## 1. はっきりおかしい / 危険な穴

### A. `insert_intent` が状態機械をバイパスできる

`update_intent_status` は遷移を厳格に見る一方、`insert_intent` は `status` を好きに渡せます。

```python
# これが可能（リポジトリは止めない）
repo.insert_intent(..., status="filled")
```

**意図**: 新規は常に `pending` のはず。  
**結果**: SM の意味が「UPDATE 時だけ」になり、不整合データを簡単に作れる。

---

### B. 設計上の `partial` が実装にない

設計図（C2 / DATA_CONTRACT）は `filled/partial` を描いているが、実装の状態は次だけです。

- `pending → submitted → filled | rejected | cancelled | expired`

部分約定のモデルがありません。

- `insert_fill` は何度でも足せる
- Intent は一度 `filled` にしたら終端で触れない
- 「一部約定して残り open」を status で表現できない

**現状の垂直スライス（全部約定前提）では動くが、部分約定が入るとロジック不足**です。

---

### C. `apply_fill_to_position` と `insert_fill` が結びついていない

約定反映は呼び出し側が正しく並べる前提です。

```text
insert_fill(...)           # 履歴だけ
apply_fill_to_position(...) # 建玉だけ
update_intent_status(...filled)
```

どれか欠けると:

- fill があるのに position が変わらない
- position だけ変わって fill がない

**トランザクションもメソッド結合もない**ので、整合性は呼び出し側任せです。

---

### D. qty / side の入力検証が弱い

`apply_fill_to_position` は:

- `qty <= 0` を拒否しない（0 株 BUY、負の qty など）
- float の `new_qty == 0` 比較（小数株だと閉じ損ねる可能性）

`insert_intent` も qty>0 / side∈{BUY,SELL} を見ません（domain の `precheck_intent` とは別経路）。

---

## 2. 設計意図と実装のギャップ

### E. Intent 重複抑制キーが未実装

設計: `(symbol, side, reason_code, policy_id, trade_date)` で dedup。  
repository: **UNIQUE も dedup メソッドもない**。同じ BUY を何度でも `insert_intent` できる。

---

### F. `complete_loop_step` が `completed` を立てない

各 `*_ok` は更新するが、5つ揃っても `completed=1` にはしません。  
playbook では「全部 true で completed」とあるので、**判定ロジックが未実装 or 呼び出し側任せで穴**です。

---

### G. Order 更新 API がない

`insert_order` はあるが、status 更新メソッドがない。  
Intent は遷移するのに Order 行が `submitted` のまま残りやすい。

---

### H. Safety と Position のガードが二重だが完全一致ではない

| 層 | oversell / 未保有 |
|---|---|
| `precheck_intent` | Deny |
| `apply_fill_to_position` | ValueError |

これは良い。ただし:

- symbol 正規化（`US.` 有無）は **どちらも positions キーと厳密一致**
- precheck は blocklist で `US.` を剥がすが、positions 参照では剥がさない

キー不一致があると、safety 通過後に fill で落ちる、またはその逆が起き得ます。

---

## 3. 微妙だが気になる点

### I. SELL 後も `avg_cost` を据え置き

部分売却後も平均取得単価を維持（テストでも明示）。  
会計的には一般的ですが、**実現損益は positions に残らない**（fills から都度計算が必要）。バグというよりモデルの選択。

### J. `list_pending_intents` が全日付

`trade_date` で絞らない。古い pending も priority 順で出てくる。  
意図的なら stale 検知とセットが必要。今の repository だけでは stale 処理なし。
