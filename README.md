# Haas-onLinK for Mac

**キーを押しながら話すと、カーソルの位置に日本語が入る**、Mac 用の音声入力アプリです。
メール、チャット、メモ、ブラウザなど、文字を打てる場所ならどこでも使えます。

- **無料**。インターネットにつながっていなくても動きます。
- **声は外に送りません**。文字起こしはすべてこの Mac の中で行います。
- 録音するのは、**キーを押している間だけ**です。

> ※ Haas-onLinK は個人が作った**非公式**のアプリです。音声認識モデル Haas-ja-v1.5 / Haas-ASR を開発した third-intelligence とは関係がありません。

### 使える Mac
- **Apple シリコン(M1 / M2 / M3 / M4 …)の Mac** で、**macOS 14 以降**
- 空き容量 約 2GB(ダウンロード 約 770MB、インストール後 約 1GB)

確かめ方:画面左上の  →「この Mac について」で、「チップ」が「Apple M…」なら使えます(「プロセッサ」が「Intel」の Mac では使えません)。

---

## インストール

やり方は2つあります。どちらでも同じアプリが入ります。

### やり方1:ダウンロードして入れる

1. **[ここから Haas-onLinK.dmg をダウンロード](https://github.com/link-iphoto/Haas-onLinK-mac/releases/latest/download/Haas-onLinK.dmg)** します(約 770MB)。
2. ダウンロードした `Haas-onLinK.dmg` をダブルクリックします。
3. 出てきた窓で、**Haas-onLinK のアイコンを右の「Applications」フォルダへドラッグ**します。
4. 「アプリケーション」フォルダの **Haas-onLinK をダブルクリック**します。

**「"Haas-onLinK" は開けません」「開発元を確認できません」と出た時(初回だけ)**
Apple の有料の開発者登録をしていないため、最初の1回だけこの確認が出ます。
1. 出てきた画面は「完了」(または「OK」)で閉じます。
2. **システム設定 →「プライバシーとセキュリティ」** を開き、いちばん下までスクロールします。
3. 「"Haas-onLinK" は開発元を確認できないため…」の横の **「このまま開く」** を押し、パスワードを入れます。
4. もう一度 Haas-onLinK をダブルクリックし、「開く」を押します。

### やり方2:ターミナルに1行貼る(上の確認が出ません)

1. 「ターミナル」を開きます(Command + スペースで「ターミナル」と入れて Enter)。
2. 次の1行をコピーして貼り付け、Enter を押します。
   ```bash
   curl -fsSL https://raw.githubusercontent.com/link-iphoto/Haas-onLinK-mac/main/install.sh | bash
   ```
3. ダウンロードが終わると、Haas-onLinK が自動で開きます。

この1行は、上の .dmg をダウンロードして「アプリケーション」フォルダにコピーするだけのものです(中身:[install.sh](install.sh))。

---

## 最初の設定(初回だけ、5分ほど)

初めて起動すると「**Haas-onLinK の初期設定**」の窓が出て、3つの許可を順に案内します。
macOS の決まりで、許可をオンにする操作だけは、ご自身で行う必要があります。

| 許可 | 何に使うか |
|---|---|
| **アクセシビリティ** | 認識した文字を、カーソルの位置に入力するため |
| **入力監視** | 録音キー(右Command)が押されたことを知るため |
| **マイク** | 録音キーを押している間だけ録音するため |

入力監視とマイクは、表示される確認画面でオンにするだけです。**アクセシビリティだけ手順が多い**ので、下を見ながら進めてください。

### アクセシビリティの手順
窓の [設定を開く] を押すと、システム設定の「**システムとアプリの保護の上書き**」が開きます。

1. 一覧の左下の **「+」** を押します。
2. アプリを選ぶ画面で、「アプリケーション」の **Haas-onLinK** を選び、「開く」を押します。
3. 「"Haas-onLinK" が制御できるアプリを選択」と出たら、**左下の「システム保護を上書き」** を押します。
   (右下の青い「アプリを選択」は押さないでください。設定されずに戻ってしまいます)
4. 赤い確認画面が出ます。5つの **「OK」を上から順に** 押し、いちばん下の **「システムとアプリの保護の上書きを許可」** を押して、パスワードを入れます。
5. 一覧に Haas-onLinK が出ていれば完了です。

> **赤い確認画面について**:「データを保護できなくなります」「写真」「ウェブサイト」などと出て驚くと思いますが、これは macOS が、ほかのアプリに文字を入力するアプリすべてに出す決まった画面です。Haas-onLinK が実際に行うのは、**録音した文字をカーソルの位置に入れることだけ**です。写真やファイルは読まず、何も外へ送りません。

3つそろったら、「**Mac の起動時に Haas-onLinK を自動で起動する**」を選び(おすすめ)、**[始める]** を押します。
画面右上のメニューバーに **マイクのアイコン** が出たら準備完了です。

---

## 使い方

| やりたいこと | 操作 |
|---|---|
| **話して入力する** | **右Command を押しながら話し、離す** → 文字が入ります |
| 長く話す(ハンズフリー) | 右Command を **素早く2回** 押す → 話すそばから入ります。もう1回押すと止まります |
| 言い間違いを直す | 録音中に **右Shift も押して**「〇〇じゃなくて△△」と言う |

- 今の状態は、メニューバーのマイクの色でも分かります(待機=濃い青灰、録音中=赤、処理中=黄)。画面下にも小さなパネルが出ます。
- パスワード欄では録音しません。
- 録音キーを変えたい、よく使う言葉を覚えさせたい、という時は → **[詳しい使い方](docs/guide.md)**

### 起動と終了
- **終了**:メニューバーのマイク →「終了」
- **起動**:「アプリケーション」フォルダの Haas-onLinK をダブルクリック(または Command + スペースで「Haas」と入れて Enter)
- Dock にはアイコンが出ません。メニューバーのマイクが目印です。

---

## うまくいかない時

| こんな時 | ここを見てください |
|---|---|
| キーを押しても何も起きない | システム設定 →「プライバシーとセキュリティ」で、「入力監視」と「システムとアプリの保護の上書き」に Haas-onLinK が入っていてオンか |
| 録音はされるが文字が入らない | 「システムとアプリの保護の上書き」に Haas-onLinK が入っているか |
| 「録音を開始できませんでした」と出る、または何も聞き取らない | 「プライバシーとセキュリティ」→「マイク」で Haas-onLinK がオンか |
| メニューバーにマイクが出ない | 「アプリケーション」フォルダから Haas-onLinK を起動し直す |

それでも直らない時は、メニュー →「ログフォルダを開く」の `haas-onlink.log` に理由が書かれています。[Issues](https://github.com/link-iphoto/Haas-onLinK-mac/issues) で知らせてもらえると助かります。

## アンインストール
1. メニューの「ログイン時に自動で起動」をオフにして、「終了」します。
2. 「アプリケーション」フォルダの Haas-onLinK をゴミ箱へ入れます。
3. 設定とデータも消す時は、`~/Library/Application Support/Haas-onLinK` と `~/Library/Logs/Haas-onLinK` を削除します。

## ライセンス
- Haas-onLinK 本体:[MIT License](LICENSE)
- 同梱している音声認識モデル [Haas-ja-v1.5](https://huggingface.co/third-intelligence/Haas-ja-v1.5) と [Haas-ASR](https://github.com/third-intelligence/Haas-ASR) のコード:Apache License 2.0(third-intelligence)
- そのほか同梱しているもの(Python、ONNX Runtime など)の一覧:[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。全文はアプリの中の `Contents/Resources/Licenses` にあります。

Windows 版:[Haas-onLinK-windows](https://github.com/link-iphoto/Haas-onLinK-windows)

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
