# 同梱しているソフトウェアとモデル(Third-party notices)

Haas-onLinK for Mac の配布物(Haas-onLinK.app / Haas-onLinK.dmg)には、次のソフトウェアとモデルを同梱しています。
各ライセンスの全文は、アプリの中の `Haas-onLinK.app/Contents/Resources/Licenses/` にあります。

## 音声認識モデルとエンジン
| 名前 | 提供元 | ライセンス | 同梱しているもの |
|---|---|---|---|
| Haas-ja-v1.5(INT8 ONNX) | third-intelligence(https://huggingface.co/third-intelligence/Haas-ja-v1.5) | Apache License 2.0 | モデル重みと設定ファイル(変更なし) |
| Haas-ASR | third-intelligence(https://github.com/third-intelligence/Haas-ASR) | Apache License 2.0 | `ondevice/common`、`ondevice/onnx` のコード(変更なし)と LICENSE |
| ReDimNet2(Haas-ASR に含まれる) | — | MIT License | Haas-ASR のライセンス表記に従う |

Haas-ASR と Haas-ja-v1.5 は Apache License 2.0 の条件に従って再配布しています。Haas-onLinK はこれらを呼び出して使うだけで、中身は変更していません。

## 実行環境とライブラリ
| 名前 | ライセンス |
|---|---|
| Python 3.13(python-build-standalone) | Python Software Foundation License ほか |
| ONNX Runtime | MIT License |
| NumPy | BSD 3-Clause License ほか |
| PyObjC(pyobjc-core、Cocoa、Quartz、ApplicationServices、CoreText) | MIT License |
| sounddevice / PortAudio | MIT License |
| CFFI、pycparser | MIT License / BSD 3-Clause License |
| protobuf、flatbuffers、packaging | BSD 3-Clause License / Apache License 2.0 / Apache License 2.0・BSD |
