# Haas-onLinK for Mac

この Mac の中だけで動く、日本語の音声入力アプリです。**キーを押している間だけ録音し、離すと文字が入ります。**
音声も文字起こしの結果も外へ送りません。インターネット接続も、利用料もいりません。

> ※ Haas-onLinK は個人が作った**非公式**のアプリです。Haas-ja-v1.5 / Haas-ASR を開発した third-intelligence とは関係がありません。

- 認識エンジン:[Haas-ja-v1.5](https://huggingface.co/third-intelligence/Haas-ja-v1.5)(third-intelligence、Apache License 2.0)の ONNX INT8 版をアプリに同梱
- 対応:**Apple シリコン(M1 以降)の Mac、macOS 14 以降**
- 大きさ:ダウンロード約 800MB、インストール後 約 1GB

## インストール

### かんたん:ターミナルに1行貼る(おすすめ)
「ターミナル」(アプリケーション → ユーティリティ)を開き、次の1行を貼って Enter を押します。
```bash
curl -fsSL https://raw.githubusercontent.com/link-iphoto/Haas-onLinK-mac/main/install.sh | bash
```
ダウンロードからアプリケーションフォルダへのコピー、起動まで自動で進みます。この方法なら「開発元を確認できません」の警告は出ません。
中身は [install.sh](install.sh) で確認できます(最新の Haas-onLinK.dmg をダウンロードして、アプリを /Applications にコピーするだけです)。

### .dmg をダウンロードする
1. [Releases](https://github.com/link-iphoto/Haas-onLinK-mac/releases/latest) から `Haas-onLinK.dmg` をダウンロードして開きます。
2. 出てきた窓で、Haas-onLinK を「Applications」へドラッグします。
3. アプリケーションフォルダの Haas-onLinK をダブルクリックします。
4. **「開発元を確認できないため開けません」と出たら(初回だけ)**:Apple の有料の開発者登録をしていないためです。
   1. その画面は「完了」で閉じます。
   2. システム設定 →「プライバシーとセキュリティ」を開き、いちばん下の「"Haas-onLinK" は…」の横の「このまま開く」を押します。
   3. もう一度ダブルクリックして「開く」を押します。

## はじめての設定
起動すると「Haas-onLinK の初期設定」の窓が出て、3つの許可を順に案内します。オンにする操作だけはご自身で行います(macOS の決まり)。
| 許可 | 使い道 | 補足 |
|---|---|---|
| アクセシビリティ | 文字の入力、入力欄・パスワード欄の確認 | システム設定では「システムとアプリの保護の上書き」。手順は下 |
| 入力監視 | 録音キーを見分ける | |
| マイク | 録音キーを押している間だけ録音 | 音声は保存も送信もしません |

### アクセシビリティ(「システムとアプリの保護の上書き」)の手順
1. 一覧の左下の「+」を押します。
2. アプリを選ぶ画面で「アプリケーション」の「Haas-onLinK」を選び、「開く」を押します。
3. 「"Haas-onLinK" が制御できるアプリを選択」と出たら、左下の「**システム保護を上書き**」を押します。右下の「アプリを選択」は決まったアプリにだけ入力できる設定で、どこにでも入力する音声入力には向きません。
4. 赤い確認画面(「このMacでは…データを保護できなくなります」)が出ます。macOS がこの種類のアプリすべてに出す決まった画面で、「写真」「ウェブサイト」なども並びますが、Haas-onLinK が使うのは**録音した文字をカーソルの位置に入れることだけ**です。何も読み取らず、外へも送りません。
5. 5つの「OK」を上から順に押し、いちばん下の「システムとアプリの保護の上書きを許可」を押して、パスワードを入れます。一覧に「Haas-onLinK」が出ていれば完了です。

最後に「Mac の起動時に Haas-onLinK を自動で起動する」を選んで[始める]を押すと、メニューバーにマイクが出ます。

## 使い方
- **右Command を押している間だけ録音**し、離すと確定した文がカーソルの位置に入ります。一瞬だけ押した時(0.25 秒未満)は何もしません。
- **素早く2回押すとハンズフリー**:話すそばから文字が入ります。もう1回押すと止まります。
- **声で訂正**:録音中に右Shift も押して「〇〇じゃなくて△△」と言うと直ります(止めてから 30 秒以内なら直前の文も)。
- 状態はメニューバーのマイクの色(待機=濃い青灰、録音中=赤、処理中=黄)と、画面下のパネルに出ます。
- パスワード欄では録音しません。録音中に別のアプリへ移ると止まります。
- メニュー:誤変換辞書… / 語彙の効き / 最後の結果をコピー / 設定ファイルを開く… / 訂正データのフォルダを開く / ログフォルダを開く / ログイン時に自動で起動 / 終了

### 設定
メニュー →「設定ファイルを開く…」でテキストエディットが開きます。保存したら、Haas-onLinK を終了して起動し直すと反映されます。
- `hold_key`:録音キー(`"right_command"` / `"right_option"` / `"right_control"`)。Windows のキーボードからリモートでつなぐ時は `"right_control"`
- `vocabulary`:正しく出したい固有名詞などを `"表記=読み"` で並べる(例:`["IME=アイエムイー"]`)
- 項目の説明は [config.example.toml](config.example.toml)

## 誤変換辞書と語彙(使ってみて分かったこと)
- **誤変換辞書**(メニュー →「誤変換辞書…」):文字列を見つけたら**必ず**置き換える。書き換え前の言葉を自分では絶対に使わない時だけ登録する。
- どちらも実際に使う言葉なら(例:「Windowsアップデート」と「Windows版」)、辞書ではなく、正しく出したい方を 設定ファイルの `vocabulary`(語彙)に入れる。
- 語彙に入れた言葉は似た音を引き寄せる。「Windowsアップデート」を語彙に入れていたら、「Windows版」と言っても「Windowsアップデート」と出た。
- **語彙の効き**(メニュー →「語彙の効き」:自動(標準)/弱め/強め/かなり強め):次の録音から効き、`config.toml` の `vocab_alpha` に保存される。強くしすぎると、普通の言葉まで語彙の言葉に化けることがある。迷ったら「自動(標準)」。

## リモートデスクトップ中の動作
Windows App や Jump Desktop など、リモート画面のアプリが前面にあって待機中の時は、録音キーと右Shiftに反応しない。キーはそのままリモート先へ届くので、リモート先の Windows で動いている Haas-onLinK だけが録音する(両方が同時に録音しない)。
- Mac 側が録音中・処理中の時は、止められるように今まで通り反応する。
- 判定は前面アプリの名前かバンドルID(`passthrough_apps`)と、ブラウザで動くもの用のウィンドウタイトル(`passthrough_titles`)。既定の名前とIDは一般に知られている値で、開発した Mac には該当アプリが入っておらず、実機では確かめていない。
- 自分のリモートアプリが効かない時は、ログ(`~/Library/Logs/Haas-onLinK/haas-onlink.log`)の `recording started; foreground app: …` に出る名前を `passthrough_apps` に足す。`[]` にすると、その判定は使わない。

## アンインストール
アプリケーションフォルダの Haas-onLinK をゴミ箱へ入れます。設定とデータは `~/Library/Application Support/Haas-onLinK`、ログは `~/Library/Logs/Haas-onLinK` にあります(不要なら削除)。自動起動を入れていた時は、先にメニューの「ログイン時に自動で起動」を外してください。

## ライセンス
Haas-onLinK 本体のコードは [MIT License](LICENSE) です(自由に使えます。無保証です)。

アプリには次のものを同梱しています。一覧は [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)、各ライセンスの全文はアプリの中(`Haas-onLinK.app/Contents/Resources/Licenses`)にあります。
- Haas-ASR のコードと Haas-ja-v1.5 のモデル重み:Apache License 2.0
- Python(PSF)、onnxruntime(MIT)、numpy(BSD)、PyObjC(MIT)、sounddevice / PortAudio(MIT) ほか

---

## 開発者向け
- 必要なもの:Haas-ja-v1.5 のモデルと Haas-ASR のコード([Hugging Face](https://huggingface.co/third-intelligence/Haas-ja-v1.5)、[GitHub](https://github.com/third-intelligence/Haas-ASR))、Python 3.13 の `.venv`(onnxruntime、numpy、sounddevice、PyObjC(Quartz・ApplicationServices・Cocoa)、pytest)、Haas-ja-v1.5 のモデルと Haas 公式コード(`config.toml` の `haas_root` / `model_dir`)
- ターミナルから起動:`.venv/bin/python -m haas_onlink`(設定・データ・ログはプロジェクトのフォルダ)
- テスト:`.venv/bin/python -m pytest -q`
- 配布物を作る:
  ```
  .venv/bin/python scripts/make_signing_cert.py   # 初回だけ:署名用の証明書(自己署名、個人名なし)
  .venv/bin/python scripts/build_app.py           # dist/Haas-onLinK.app と dist/Haas-onLinK.dmg
  ```
  clang・codesign・iconutil・hdiutil(Xcode コマンドラインツール)だけを使い、何もダウンロードしません。証明書で署名すると、作り直しても macOS の許可が残ります。
- 実機確認の手順:[docs/manual-test.md](docs/manual-test.md)
- その他のスクリプト:`scripts/mic_check.py`(マイク)、`scripts/key_check.py`(キー)、`scripts/permission_check.py`(許可)、`bench/bench.py`(速度)
