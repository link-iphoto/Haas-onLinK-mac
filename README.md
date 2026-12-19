# Haas-onLinK for Mac

ローカルだけで動く日本語音声入力(Haas-ja-v1.5 ONNX INT8、ストリーミング)。Windows 版 `Haas-onLinK` の Mac 移植。
音声も文字起こしの結果も外へ送らない。

## 準備
- モデルと Haas 公式コード:`~/AI_Work/Haas-onLinK-mac/Haas-ja-v1.5-ONNX-test/`(`config.toml` の `haas_root` / `model_dir` で変更可)
- 環境:`.venv`(Python 3.13。onnxruntime、numpy、sounddevice、pytest)
- 個人設定:`config.toml`(git 管理外。項目は `config.example.toml`)

## Step 1:マイクの疎通確認
```
.venv/bin/python scripts/mic_check.py --list   # マイクの一覧
.venv/bin/python scripts/mic_check.py          # Enter で録音開始、もう一度 Enter で停止
```
初回は macOS がマイクの許可を求める(許可の対象は起動したターミナルのアプリ)。

## その他
- ベンチ:`.venv/bin/python bench/bench.py [--threads N]`
- テスト:`.venv/bin/python -m pytest -q`
- ログ:`logs/haas-onlink.log`(本文は書かない。音声は保存しない)
