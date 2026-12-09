# cellular-radio-meter-micropython

MicroCat.1U (RP2350B + SIMCom SIM7672JP、MicroPython) で動く LTE の電波測定デバイスです。
国内 3 キャリア (KDDI / docomo / SoftBank) を一定時間ごとに手動で固定しながら RSRP / RSRQ / RSSI を計測し、SORACOM Harvest Data と Harvest Files に記録します。

## ハードウェア

今回は、メカトラックス株式会社の [MicroCat.1U](https://mechatrax.com/products/microcat1/) (LTE Cat.1 bis、外部アンテナ対応モデル) を使いました。
動作を確認したのは MicroCat.1U だけです。アンテナ内蔵の MicroCat.1 でも動く想定ですが、試していません。

ボードの使い方とファームウェアは [mechatrax/microcat1](https://github.com/mechatrax/microcat1) を参照してください。

> このリポジトリはソラコム社員による実験的なプロジェクトで、メカトラックス株式会社のサポート対象ではありません。このコードについてのご質問は、このリポジトリの Issue にお寄せください。

## できること

- **キャリア巡回**: 1 枠 (既定 60 分) ごとに `AT+COPS=1,2,"<PLMN>",7` でキャリアを固定し、KDDI → docomo → SoftBank の順で回ります。登録に失敗したら段階的な間隔で再試行します (既定: 15 秒 ×8 → 3 分休止 → 30 秒 ×8 → 6 分休止 → 60 秒 ×8 → 12 分休止、以降は 60 秒 ×8 → 12 分休止を繰り返す)。試行間隔には ±10% のジッターを掛け (乱数の種は `os.urandom`)、複数台を同時に動かしても再試行のタイミングがそろわないようにしています。休止時間には掛けません。休止に入るときは `AT+COPS=2` で登録をやめ、モデムが自分で再試行を続けないようにします (休止明けの試行で手動指定し直す)。休止中も計測は続けます。
- **計測**: PPP を切った状態で `AT+CPSI?` などを読み、既定 120 秒ごとに 1 件記録します。
- **送信**: 枠の終わりにまとめて Harvest Data (計測値・イベント) と Harvest Files (テキストログ) に送ります。
- **遠隔設定**: SIM タグ `rr_cfg` に書いた設定を、メタデータサービス経由で読み取って反映します。詳しくは [docs/remote-config.md](docs/remote-config.md) を参照してください。
- **止まらないための仕組み**: ウォッチドッグ (8 秒)、再起動後の予定の引き継ぎ、時計のずれの補正、新しい設定のお試しと差し戻しがあります。実行時間が終わっても自動選択で計測を続けます。

## 構成

| パス | 内容 |
|---|---|
| `firmware/main.py` | 本体 (v4.1)。ボードの `main.py` として置く |
| `firmware/rrcfg.py` | 遠隔設定の解釈・範囲チェック・お試し/差し戻し・キャリアの一時除外。ハードウェアに触れないので PC でテストできる |
| `tests/test_rrcfg.py` | `rrcfg.py` の pytest (57 件) |
| `tools/files_watch.sh` | Harvest Files に新しいログが届くのを待ち、主要な行を表示する |
| `tools/serial_logger.py` | USB シリアルの出力をタイムスタンプ付きでファイルに残す |

`microcat1` モジュールは、ボードの MicroPython ファームウェアに組み込まれているものを使います (このリポジトリには含めません)。

## 必要なもの

- MicroCat.1U と、その MicroPython ファームウェアの正式版 (import 名が `microcat1` のもの。プレリリース版の `SIM7672` では動きません)
- SORACOM の SIM と、その SIM が属するグループの設定
  - Harvest Data: 有効。一括書き込みを有効にして [データ配列への JSON Pointer] を `/data`、[送信データの時刻をタイムスタンプに利用する] を有効にして [時刻への JSON Pointer] を `/time` (UNIX 時間 (ミリ秒)) にする
  - Harvest Files: 有効 (ログは `/radio-meter/rr/<epoch>.log` に置かれる)
  - メタデータサービス: 有効 (読み取り専用で十分)
- PC 側: `mpremote`、`soracom-cli` (ログ確認用)、テスト用に Python 3 と pytest

## 書き込み手順

ウォッチドッグは一度動き出すと止められません。`main.py` は起動直後に 10 秒待ってからウォッチドッグを動かすので、**書き込みはリセット直後の 10 秒間に行います**。

```bash
mpremote reset; sleep 2; mpremote cp firmware/rrcfg.py :rrcfg.py + cp firmware/main.py :main.py + reset
```

10 秒を過ぎると、REPL で止めてもウォッチドッグによる再起動がかかります。そのときはもう一度リセットからやり直してください。

ボードに残る状態ファイル:

| ファイル | 内容 |
|---|---|
| `cfg.json` | 確定済みの設定 (LKG)、拒否した版、お試し中の印 |
| `run.json` | いまの予定 (開始時刻・終了時刻・版・巡回順)。再起動後の引き継ぎに使う |
| `boots.json` | 送信に成功しないまま再起動した回数 (起動時の待ち時間に使う) |

## 通信先

デバイスが通信する先は、次の 4 つだけです。どれも SORACOM のプラットフォーム内の宛先で、インターネットに出る通信はありません。

| 宛先 | 用途 | タイミング |
|---|---|---|
| `harvest.soracom.io` (HTTP POST) | 計測値とイベントを Harvest Data に送る | 枠の終わり |
| `harvest-files.soracom.io` (HTTP PUT) | テキストログを Harvest Files に送る | 枠の終わり |
| `metadata.soracom.io` (HTTP GET) | SIM タグ `rr_cfg` を読む | 枠の終わり |
| `pong.soracom.io` (ICMP、`AT+CPING`) | キャリアを切り替えたあとの疎通確認と往復時間の計測 | 切り替えのたび |

時刻は NTP ではなく、網から届く時刻 (`AT+CCLK?`) を使います。

## Harvest Data のレコード

1 回の送信で、計測値とイベントを `{"data": [...]}` の配列にまとめて送ります。どのレコードも `time` (デバイスの時刻、UNIX 時間 (ミリ秒)) と `type` を持ちます。キャリアは列 (`target`) として持ち、1 レコード 1 計測の平たい形にしているので、SQL (SORACOM Query、S3 + Athena など) で `GROUP BY target` のように集計できます。

計測値 (`"type": "sample"`) の例:

```json
{"time": 1796772584376, "type": "sample", "target": "docomo", "cereg": 5, "imsi4": "0000",
 "plmn": "44010", "rsrp": -101, "rsrq": -15.0, "rssi": -67,
 "band": "B28", "eci": 107030036, "pci": 310, "cpsi_raw": "...", "vsys": 4.93}
```

| キー | 内容 |
|---|---|
| `target` | 固定しようとしたキャリア (`kddi` / `docomo` / `softbank`)。自動選択中は `auto` |
| `cereg` | `AT+CEREG?` の登録状態 (1: 登録済み・ホーム、5: 登録済み・ローミング)。登録していないときは `status: "no_service"` が付き、電波の値は入らない (`AT+CESQ` / `AT+CPSI?` の応答をそのまま `cesq_raw` / `cpsi_raw` に残す) |
| `plmn` | 登録先の PLMN |
| `rsrp` / `rsrq` / `rssi` | dBm / dB / dBm。取れなかったときは `null` |
| `band` / `eci` / `pci` | `AT+CPSI?` から読んだバンド・セル ID・物理セル ID |
| `vsys` | 電源電圧 (V) |
| `phase` | `rest` なら再試行の休止中の計測 |

イベントの `type` は `boot` / `config` / `attempt` (登録の試行) / `switch` (キャリアの切り替え結果) / `upload` / `done` です。v4 までの計測値には `type` がなく、`cereg` / `eci` / `pci` は文字列でした。

## 動作の確認

ログは枠の終わり (既定で 1 時間ごと) と、起動後の最初の計測のあとに Harvest Files へ届きます。

```bash
./tools/files_watch.sh $(( ($(date +%s) - 3600) * 1000 ))
```

主な行の意味:

| 行 | 意味 |
|---|---|
| `BOOT rr-meter v4.1` | 起動 |
| `SIM READY after 0 ms` | 起動時の SIM の状態 (`AT+CPIN?`、最大 10 秒待つ)。READY でなければ登録できない理由の手がかりになる |
| `PDP kept APN soracom.io` / `PDP fix ...` | 起動時の APN と認証 (`AT+CGDCONT` / `AT+CGAUTH`)。違うとき (他の SIM の設定が残っているなど) だけ、無線を切って書き換える |
| `COPS already auto` / `COPS mode 1 -> auto` | 自動選択に戻すとき (起動時、送信の非常手段、巡回の終了後)。そのときの `AT+COPS?` と登録状態も出す。すでに自動選択なら `AT+COPS=0` を送らない |
| `SWITCH {...}` | キャリアに登録できた (試行回数・所要秒数・ping) |
| `HARVEST ... 201` | Harvest Data への送信に成功 |
| `CONFIG_FETCH ok <crc>` / `missing` | タグの読み取り結果 |
| `CONFIG {... 'event': ...}` | 設定の受け付け・適用・確定・差し戻しなど |
| `REBASE` | 予定の作り直し (設定変更・時計のずれ) |
| `DONE` | 実行時間の終わり。以後は自動選択で計測を続ける |
| `FATAL` | 想定外の例外。30 秒後に再起動する |

## テスト

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q tests
```

## 既知の課題

- **電源を抜いてもお試し中の設定が差し戻される**: お試し中の再起動は、電源断でも「設定のせいで落ちた」とみなして差し戻します。`machine.reset_cause()` で電源断を区別する予定です。
- **`main()` が長い**: 枠の判定 (成功・失敗・判定不能) が `main()` の中にあり、PC テストが届きません。`rrcfg.py` 側へ移す予定です。
- **ログの重複**: 同じ版を再度読んだときに `ignore` が 1 回記録されます (動作には影響しません)。
