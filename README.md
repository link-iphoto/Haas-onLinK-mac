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

## アプリとして使う
```
.venv/bin/python scripts/make_signing_cert.py   # 初回だけ:署名用の証明書を作る(下を参照)
.venv/bin/python scripts/build_app.py           # dist/Haas-onLinK.app を作る(clang・codesign・iconutil を使う。ダウンロードなし)
```
- `dist/Haas-onLinK.app` をダブルクリックで起動。アプリケーションフォルダへコピーしても、Dock に置いてもよい。
- 初回は「Haas-onLinK の初期設定」の窓が出て、アクセシビリティ → 入力監視 → マイクの順に、確認画面とシステム設定のページを自動で出す。「Haas-onLinK」をオンにする操作だけは自分で行う(macOS の決まり)。オンになると自動で起動し直す。済んだら、ターミナルに出していた許可は外してよい。
- このアプリは、このプロジェクトの `.venv` とコードをその場で使う。**プロジェクトのフォルダを動かさない**(別の Mac へは持って行けない)。
- Python のコードを直しただけなら作り直し不要(次の起動から反映)。作り直す時は `--force`。
- **署名用の証明書**:`Haas-onLinK Local Signing`(自己署名、10年、個人名なし、ログインキーチェーン)。これで署名すると、作り直しても macOS の許可がそのまま残る。証明書が無いと簡易署名になり、作り直すたびに許可の出し直しが要る。不要になったら「キーチェーンアクセス」で削除する。初回の署名で、macOS がログインキーチェーンのパスワードを尋ねる(「常に許可」を選ぶ)。
- ターミナルが無いので、`print` の出力とPythonのエラーは `logs/console.log` に、起動時のエラーはダイアログに出る。
- **Mac の起動時に自動で起動**:初期設定の窓のチェック「Mac の起動時に Haas-onLinK を自動で起動する」か、メニューの「ログイン時に自動で起動」で切り替える(既定はオフ)。システム設定の「ログイン時に開く」に入る。システム設定での承認を求められたら、そこで Haas-onLinK をオンにする。

## 使い方(ターミナルから)
```
.venv/bin/python scripts/key_check.py   # キーが左右の区別つきで届くか
.venv/bin/python -m haas_onlink         # 起動
```
- 右Command を押している間だけ録音し、離すと入力する。素早く2回タップするとハンズフリー。
- 許可が必要:入力監視、アクセシビリティ、マイク(対象は起動したターミナルのアプリ。アプリとして使う時は Haas-onLinK)。
- 状態は画面下のパネルとメニューバーのマイク(待機=濃い青灰、録音中=赤、処理中=黄)に出る。
- 終了:メニューバーのマイク →「終了」(ターミナルで q + Enter でもよい)
- 確認手順:`docs/manual-test.md`

## 誤変換辞書と語彙(使ってみて分かったこと)
- **誤変換辞書**(メニュー →「誤変換辞書…」):文字列を見つけたら**必ず**置き換える。書き換え前の言葉を自分では絶対に使わない時だけ登録する。
- どちらも実際に使う言葉なら(例:「Windowsアップデート」と「Windows版」)、辞書ではなく、正しく出したい方を `config.toml` の `vocabulary`(語彙)に入れる。
- 語彙に入れた言葉は似た音を引き寄せる。「Windowsアップデート」を語彙に入れていたら、「Windows版」と言っても「Windowsアップデート」と出た。
- **語彙の効き**(メニュー →「語彙の効き」:自動(標準)/弱め/強め/かなり強め):次の録音から効き、`config.toml` の `vocab_alpha` に保存される。強くしすぎると、普通の言葉まで語彙の言葉に化けることがある。迷ったら「自動(標準)」。

## リモートデスクトップ中の動作
Windows App や Jump Desktop など、リモート画面のアプリが前面にあって待機中の時は、録音キーと右Shiftに反応しない。キーはそのままリモート先へ届くので、リモート先の Windows で動いている Haas-onLinK だけが録音する(両方が同時に録音しない)。
- Mac 側が録音中・処理中の時は、止められるように今まで通り反応する。
- 判定は前面アプリの名前かバンドルID(`passthrough_apps`)と、ブラウザで動くもの用のウィンドウタイトル(`passthrough_titles`)。既定の名前とIDは一般に知られている値で、開発した Mac には該当アプリが入っておらず、実機では確かめていない。
- 自分のリモートアプリが効かない時は、ログ(`logs/haas-onlink.log`)の `recording started; foreground app: …` に出る名前を `passthrough_apps` に足す。`[]` にすると、その判定は使わない。

## その他
- ベンチ:`.venv/bin/python bench/bench.py [--threads N]`
- テスト:`.venv/bin/python -m pytest -q`
- ログ:`logs/haas-onlink.log`(本文は書かない。音声は保存しない)
