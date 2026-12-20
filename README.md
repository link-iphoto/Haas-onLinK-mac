# Haas-onLinK for Mac

ローカルだけで動く日本語音声入力(Haas-ja-v1.5 ONNX INT8、ストリーミング)。Windows 版 `Haas-onLinK` の Mac 移植。
音声も文字起こしの結果も外へ送らない。

## 準備
- モデルと Haas 公式コード:`~/AI_Work/Haas-onLinK-mac/Haas-ja-v1.5-ONNX-test/`(`config.toml` の `haas_root` / `model_dir` で変更可)
- 環境:`.venv`(Python 3.13。onnxruntime、numpy、sounddevice、PyObjC(Quartz・ApplicationServices・Cocoa)、pytest)
- 個人設定:`config.toml`(git 管理外。項目は `config.example.toml`)

## Step 1:マイクの疎通確認
```
.venv/bin/python scripts/mic_check.py --list   # マイクの一覧
.venv/bin/python scripts/mic_check.py          # Enter で録音開始、もう一度 Enter で停止
```
初回は macOS がマイクの許可を求める(許可の対象は起動したターミナルのアプリ)。

## 使い方
```
.venv/bin/python scripts/key_check.py   # キーが左右の区別つきで届くか
.venv/bin/python -m haas_onlink         # 起動
```
- 右Command を押している間だけ録音し、離すと入力する。素早く2回タップするとハンズフリー。
- 許可が必要:入力監視、アクセシビリティ、マイク(対象は起動したターミナルのアプリ)。
- 状態は画面下のパネルとメニューバーのマイク(待機=濃い青灰、録音中=赤、処理中=黄)に出る。
- 終了:メニューバーのマイク →「終了」(ターミナルで q + Enter でもよい)
- 確認手順:`docs/manual-test.md`

## その他
- ベンチ:`.venv/bin/python bench/bench.py [--threads N]`
- テスト:`.venv/bin/python -m pytest -q`
- ログ:`logs/haas-onlink.log`(本文は書かない。音声は保存しない)
