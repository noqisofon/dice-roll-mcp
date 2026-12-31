# dice-roll-mcp

`1d6+1` や `4d6kh3` などのダイス式言語を入力として受け取り、擬似乱数によるロール結果と内訳を返す Python 製 MCP（Model Context Protocol）サーバーです。

## サポートしているダイス式文法

| 記法 | 意味 | 例 |
| --- | --- | --- |
| `NdM` / `dM` | `M` 面ダイスを `N` 個振る（`N` 省略時は `1`、大文字 `D` も可） | `1d6`, `d20`, `2D10` |
| `d%` / `Nd%` | 100面ダイス（パーセンタイル） | `d%`, `2d%` |
| `khN` / `kN` | 上位 `N` 個を採用（Keep Highest、`N` 省略時は `1`） | `4d6kh3`, `2d20kh` |
| `klN` | 下位 `N` 個を採用（Keep Lowest、`N` 省略時は `1`） | `2d20kl1`, `2d20kl` |
| `dlN` / `dN` | 下位 `N` 個を除外（Drop Lowest、`N` 省略時は `1`） | `4d6dl1`, `4d6d` |
| `dhN` | 上位 `N` 個を除外（Drop Highest、`N` 省略時は `1`） | `4d6dh1`, `4d6dh` |
| `!` | 最大値が出たときに振り足し（Exploding Dice） | `1d6!`, `4d6!kh3` |
| 四則演算・括弧 | `+`, `-`, `*`, `/`, `//`, 単項 `+`/`-`, `(...)` | `1d6+1`, `(2d6+3)*2`, `-1d4+10` |

### 細かな仕様・安全上限

- **振り足しと Keep/Drop の併用（例: `4d6!kh3`）**: 振り足し（`!`）で追加された出目も独立した 1 個のダイスとしてロール結果に加えられ、その全出目に対して Keep/Drop を適用します。
- **Keep/Drop のバリデーション**: 指定数は `1` 以上が必要です（`kh0` 等はエラー）。また、「除外数がダイス数以上（例: `1d6d6`, `2d6dl2`, `1d6!dl1`）」の指定は `!` の有無にかかわらずエラーになり、`!` がないダイスで「採用数がダイス数より大きい（例: `2d6kh5`）」指定も打ち間違い防止のためエラーになります。
- **安全上限**: `eval()` は使用せず、専用の再帰下降パーサーで以下の上限を適用して安全に評価します。
  - 式長: 最大 `500` 文字 / 括弧のネスト: 最大 `32` 段
  - 1 ダイス項の個数: `1`〜`200` / 面数: `1`〜`1,000,000`
  - 1 回のツール呼び出し（`count` 回の繰り返し合計）の総ロール数: 最大 `1,000` 回
  - 数値リテラル・演算途中結果・合計値の絶対値: 最大 `10^15`（オーバーフローや非有限値 `inf`/`nan` はエラー）

## セットアップ & 起動

Python 3.10 以上と [`uv`](https://docs.astral.sh/uv/) を推奨します。

```bash
uv sync
uv run dice-roll-mcp
```

`python -m dice_roll_mcp` でも起動できます。トランスポートはデフォルトで `stdio` です（`--transport streamable-http` / `--transport sse` も指定可能）。

## MCP クライアント設定例

Claude Desktop や Cursor などの MCP 設定ファイルに以下のように登録できます。

```json
{
  "mcpServers": {
    "dice-roll": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/dice-roll-mcp",
        "run",
        "dice-roll-mcp"
      ]
    }
  }
}
```

## 提供ツール

### `roll_dice`

| パラメータ | 型 | デフォルト | 説明 |
| --- | --- | --- | --- |
| `expression` | `string` | （必須） | 評価するダイス式（例: `"1d6+1"`, `"4d6kh3"`） |
| `count` | `integer` | `1` | 同じ式を振る回数（`1`〜`100`） |
| `seed` | `integer \| null` | `null` | 再現可能な擬似乱数を得るための任意シード値 |

#### 返却例（`expression="4d6kh3 + 2"`, `seed=42`）

```json
{
  "expression": "4d6kh3 + 2",
  "count": 1,
  "total": 15,
  "results": [
    {
      "total": 15,
      "breakdown": "[6, 1, 6; dropped: 1] + 2 = 15",
      "rolls": [
        {
          "notation": "4d6kh3",
          "count": 4,
          "sides": 6,
          "rolls": [6, 1, 1, 6],
          "kept": [6, 1, 6],
          "dropped": [1],
          "exploded": 0,
          "subtotal": 13
        }
      ]
    }
  ],
  "seed": 42
}
```

## テスト

```bash
uv run pytest -v
```
