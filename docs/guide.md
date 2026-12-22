# Haas-onLinK 詳しい使い方(Mac)

[← README に戻る](../README.md)

## 設定ファイル
よく使う設定(語彙の効き・録音キー・パネルの位置)は、メニューバーのマイク →「設定…」のウインドウで変えられ、すぐ効きます。
そのほかの項目は、「設定…」のウインドウの下にある[設定ファイルを開く…]で、テキストエディットが開きます。書き換えて保存したら、Haas-onLinK を終了して起動し直すと反映されます。

| 項目 | 内容 | 例 |
|---|---|---|
| `hold_key` | 録音キー(「設定…」からも変えられます) | `"right_command"`(右Command、標準)/ `"right_option"` / `"right_control"` |
| `vocabulary` | 正しく出したい言葉を「表記=読み」で並べる | `["IME=アイエムイー", "Haas=ハース"]` |
| `vocab_alpha` | 語彙の効き(「設定…」からも変えられます) | `0.0`(自動) |
| `panel_position` | 状態パネルの位置(「設定…」からも変えられます) | `"bottom-center"` |

すべての項目の説明は [config.example.toml](../config.example.toml) にあります。
Windows のキーボードからリモートでつないで使う時は、`hold_key = "right_control"` にすると Windows 版と同じ右Ctrl で操作できます。

## 誤変換辞書と語彙の使い分け
- **誤変換辞書**(メニュー →「誤変換辞書…」):登録した文字列が出たら、**必ず**置き換えます。置き換える前の言葉を、自分では絶対に使わない時だけ登録してください。
- どちらの言葉も実際に使う時(例:「Windowsアップデート」と「Windows版」)は、辞書ではなく、正しく出したい方を設定ファイルの `vocabulary`(語彙)に入れます。
- 語彙に入れた言葉は、似た音を引き寄せます。たとえば「Windowsアップデート」を語彙に入れていると、「Windows版」と言っても「Windowsアップデート」と出ることがあります。
- **語彙の効き**(メニュー →「設定…」:自動(標準)/弱め/強め/かなり強め):次の録音から効きます。強くしすぎると、普通の言葉まで語彙の言葉に化けることがあります。迷ったら「自動(標準)」にしてください。

## リモートデスクトップを使う時
Windows App や Jump Desktop など、リモート画面のアプリが前面にある時は、Haas-onLinK は録音キーと右Shift に反応しません。キーはそのままリモート先へ届くので、リモート先の Windows で動いている Haas-onLinK だけが録音します(両方が同時に録音することはありません)。
- Mac 側で録音中・処理中の時は、止められるように、いつもどおり反応します。
- 対応しているのは、Windows App(Microsoft リモート デスクトップ)、Jump Desktop、Screens、RustDesk、AnyDesk、TeamViewer、Parsec、Splashtop、Moonlight、VNC Viewer、Chrome リモート デスクトップです。名前は一般に知られている値で、すべてを実機で確かめたわけではありません。
- 自分のリモートアプリで効かない時は、ログ(`~/Library/Logs/Haas-onLinK/haas-onlink.log`)の `recording started; foreground app: …` に出る名前を、設定ファイルの `passthrough_apps` に足してください。

## データの置き場所
| もの | 場所 |
|---|---|
| 設定ファイル | `~/Library/Application Support/Haas-onLinK/config.toml` |
| 誤変換辞書・訂正データ | `~/Library/Application Support/Haas-onLinK/data/` |
| ログ | `~/Library/Logs/Haas-onLinK/` |

音声は保存しません。認識した文章も、設定で `log_text = true` にしない限りログに書きません。
