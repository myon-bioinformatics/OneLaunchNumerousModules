# olnm WebMCP試作

olnmの道具をブラウザのエージェントへWebMCPで登録する試作である。
olnm本番（stdlib単一ファイル）は変更せず、本ディレクトリへ別置きする。

## 登録する道具

ブラウザ側で安全に呼べる読み取り専用の道具だけを登録する。
シェル実行・ファイル変更・ネットワークを伴うone-linerは登録しない。

- `olnm_ls`: カタログ行の一覧（section・offlineで絞り込み）
- `olnm_grep`: 名前と説明の検索（全語一致）
- `olnm_like`: 打ち間違いや断片に近い名前
- `olnm_sections`: セクション名の一覧
- `olnm_show`: ヘルプ行のみ（シェル定義本体は返さない）
- `olnm_calc`: olnm calcと同じ上限の有界な算術評価

各定義の説明には、何を返すかと制約を書く。入力スキーマは
`additionalProperties: false` で閉じ、秘密らしい引数名と同名重複は
登録前に拒否する。

## 登録の形

登録変換の正本はPSWBの汎用部品 `pswlib/webmcp.py`（PSWB #949/#950）
である。改訂版 `window.toolManager.registerTool()` では説明・
スキーマを `naturalLanguageProperties` の下へ入れなければ、登録が
成功してもエージェントに道具が見えない。旧入口
`document.modelContext.registerTool()` は説明・スキーマを最上位に置く。
生成ページのJSはその変換と入口検査を鏡写しする。PSWB部品を直接
取り込める環境では、そちらへ置き換えること。

## 生成

```sh
python3 examples/webmcp/olnm_webmcp.py
```

`olnm.py` のヘルプ行をテキストとして読み、同じディレクトリへ
`index.html` を生成する。カタログは生成時点のスナップショットであり、
`olnm.py` の更新後は再生成が必要である。生成物はコミットしない。

## 未確認

実ブラウザでの登録は未確認である。改訂版は仕様草案であり、
Chrome 162出荷は申請中、旧入口削除はChrome 166予定である。
入口が無い環境では例外を投げず、状態表示に未登録と出る。
