# cellular-radio-meter-micropython

設置予定の場所で、国内 3 キャリア (KDDI / NTT ドコモ / ソフトバンク) の LTE の電波状況を測定するためのファームウェアです。
SORACOM の IoT SIM (plan01s) を挿入した MicroCat.1U にこのファームウェアを書き込んで設置すると、1 時間ごとにキャリアを切り替えながら電波の強さを記録し、SORACOM Harvest に送信します。記録したデータは SORACOM Query で集計し、キャリアごとに比較できます。

- サーバーを用意する必要はありません。データの収集と集計は SORACOM のサービスだけで完結します。
- PC はファームウェアの書き込みにだけ使用します。設置後は USB 電源に接続しておくだけで測定を続けます。
- 設置後の設定変更 (測定時間、測定するキャリアなど) は、ユーザーコンソールで SIM のタグを書き換えて行います。

![MicroCat.1U と付属のアンテナ](docs/images/hardware.jpg)

> **キャリアの固定は、3 社を比較するための例外的な使い方です。** 通常運用するデバイスでは、ネットワークを自動選択にしてください。手動で固定すると、その網の電波が弱い場所や網が利用できないときに、通信モジュールが別の網へ切り替えられなくなります。[ソラコム デバイス実装ガイドライン](https://soracom.jp/files/device_guideline.pdf) でも自動選択が推奨されています。

> このリポジトリはソラコム社員による実験的なプロジェクトです。ソラコムの正式なサービスではなく、メカトラックス株式会社のサポート対象でもありません。ご質問は、このリポジトリの Issue にお寄せください。

## 利用の流れ

1. [必要なものを用意する](#必要なもの)
2. [SORACOM の設定を行う](#1-soracom-の設定) (SIM グループで 3 つの機能を有効にします)
3. [ファームウェアを書き込む](#2-ファームウェアの書き込み)
4. [測定する場所に設置する](#3-設置) (3 キャリアを比較する場合は 24 時間以上を推奨します)
5. [動作を確認する](#4-動作の確認)
6. [SORACOM Query で結果を確認する](#5-soracom-query-による集計)

## 必要なもの

| 品目 | 説明 |
|---|---|
| [MicroCat.1U](https://mechatrax.com/products/microcat1/) | メカトラックス株式会社の LTE Cat.1 bis マイコンボード (外部アンテナ版) です。付属のアンテナを接続して使用します。動作を確認しているのは MicroCat.1U のみです |
| SORACOM の IoT SIM (plan01s) | 国内 3 キャリアに接続できる SIM です。ほかのサブスクリプションでは、3 キャリアを比較できない場合があります |
| USB 電源 | 設置中の電源です。USB AC アダプターなどを使用します |
| PC (書き込み時のみ) | Python 3 と [`mpremote`](https://docs.micropython.org/en/latest/reference/mpremote.html) をインストールしておきます (`pip install mpremote`) |

ボードの MicroPython ファームウェアは、正式版 (import 名が `microcat1` のもの) を使用してください。ボードの使い方は [mechatrax/microcat1](https://github.com/mechatrax/microcat1) を参照してください。

## 1. SORACOM の設定

[ユーザーコンソール](https://console.soracom.io/) にログインし、表示を **グローバルカバレッジ** に切り替えます (plan01s の IoT SIM はグローバルカバレッジで管理します)。
SIM グループを作成して次の 3 つの機能を有効にし、IoT SIM をそのグループに所属させます。

| 機能 | 設定内容 | 参考ドキュメント |
|---|---|---|
| SORACOM Harvest Data | 有効にします。[一括書き込み] を有効にし、[データ配列への JSON Pointer] に `/data` を入力します。[送信データの時刻をタイムスタンプに利用する] を有効にし、[時刻への JSON Pointer] に `/time` を入力して、形式に UNIX 時間 (ミリ秒) を選択します | [Harvest Data を有効化する](https://users.soracom.io/ja-jp/docs/harvest/enable-data/) |
| SORACOM Harvest Files | 有効にします。ほかの項目は空欄のままで構いません | [Harvest Files を有効化する](https://users.soracom.io/ja-jp/docs/harvest/enable-files/) |
| メタデータサービス | [SORACOM Air for セルラー設定] で有効にします。[読み取り専用] のままで構いません | [メタデータサービスを設定する](https://users.soracom.io/ja-jp/docs/air/use-metadata/#configure-metadata-service) |

Harvest Data のタイムスタンプを設定しないと、まとめて送信した計測値の時刻が正しく記録されません。

Harvest Data と Harvest Files には利用料金が発生します。[料金プラン](https://soracom.jp/services/harvest/) を確認してください。

## 2. ファームウェアの書き込み

このリポジトリをダウンロードし、MicroCat.1U を USB で PC に接続します。リポジトリのフォルダーで次のコマンドを実行してください。

```bash
mpremote reset; sleep 2; mpremote cp firmware/rrcfg.py :rrcfg.py + cp firmware/main.py :main.py + reset
```

**書き込みは、リセット後 10 秒以内に完了する必要があります。** このファームウェアは起動の 10 秒後にウォッチドッグ (停止を検出して自動で再起動する仕組み) を開始し、それ以降は書き込みを受け付けないためです。上記のコマンドはリセットと書き込みを続けて実行するため、そのまま実行すれば間に合います。失敗した場合は、同じコマンドをもう一度実行してください。

## 3. 設置

USB 電源に接続し、測定する場所に設置します。電源を入れると、測定が始まります。

- 既定の設定では、KDDI → NTT ドコモ → ソフトバンクの順に **1 時間ずつ** キャリアを固定し、**2 分ごと** に電波を記録します。3 社を 1 巡するのに 3 時間かかります。
- 電波の状況は時間帯によっても変化します。3 社を公平に比較するには、**24 時間以上** (8 巡以上) の測定を推奨します。
- 測定時間、切り替えの間隔、測定するキャリアは、SIM のタグで変更できます。詳しくは [設定の変更](#設定の変更) を参照してください。
- 窓際と部屋の内側では、結果が大きく異なる場合があります。設置場所を変えて比較する場合は、移動した時刻を記録しておいてください。

## 4. 動作の確認

ユーザーコンソールの [メニュー] → [データ収集・蓄積・可視化] で確認します。

- **SORACOM Harvest Data**: SIM を選択すると、2 分ごとの計測値 (`"type": "sample"`) が表示されます。最初のデータは、起動後の最初の計測が終わると届きます。その後は 1 時間ごと (キャリアを切り替えるたび) にまとめて届きます。
- **SORACOM Harvest Files**: `/radio-meter/rr/` に、1 時間ごとの動作ログ (テキスト) が届きます。動作に問題があるときの調査に使用します。

ログの主な行は次のとおりです。

| 行 | 意味 |
|---|---|
| `BOOT rr-meter v4.4` | 起動しました |
| `SWITCH {... 'registered': True ...}` | キャリアの切り替えに成功しました |
| `SWITCH {... 'registered': False ...}` | そのキャリアに接続できませんでした (その場所に電波が届いていない、など)。次のキャリアに進みます |
| `HARVEST ... harvest=201` | Harvest Data への送信に成功しました |
| `FATAL` | 想定外のエラーが発生しました。30 秒後に自動で再起動します |

そのほかの行の意味は、[docs/design.md](docs/design.md) の「ログの確認」を参照してください。

## 5. SORACOM Query による集計

[SORACOM Query](https://users.soracom.io/ja-jp/docs/query/) の SORACOM Query Studio で SQL を実行すると、キャリアごとの平均や時系列の変化を表とグラフで確認できます。
無料クエリ (Free プラン) の範囲でも利用できます。そのまま使える SQL を [docs/query.md](docs/query.md) にまとめています。

次の SQL は、直近 7 日間のキャリアごとの電波の強さを集計します。**`<SIM_ID>` だけを、ご自身の SIM ID に置き換えてください。** SIM ID は、ユーザーコンソールの SIM 管理画面で SIM の詳細画面を開くと確認できます。

```sql
SELECT
  CONTENT:target::STRING              AS carrier,
  COUNT(*)                            AS samples,
  ROUND(AVG(CONTENT:rsrp::NUMBER), 1) AS rsrp_avg,
  MEDIAN(CONTENT:rsrp::NUMBER)        AS rsrp_median,
  ROUND(AVG(CONTENT:rsrq::FLOAT), 1)  AS rsrq_avg
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -7, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:rsrp IS NOT NULL  -- 圏外 (no_service) の計測を除外します
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
GROUP BY 1
ORDER BY rsrp_avg DESC;
```

時系列のグラフは、[docs/query.md](docs/query.md) の「3. 時系列の変化をグラフで確認する」の SQL で作成できます。

![SORACOM Query Studio のグループチャート (キャリア別 RSRP の時系列、2026 年 12 月 10 日の例)](docs/images/query-timeseries-rsrp.png)

![SORACOM Query Studio のグループチャート (キャリア別 RSRQ の時系列、2026 年 12 月 10 日の例)](docs/images/query-timeseries-rsrq.png)

## 結果の見方

### 主な項目

| 項目 | 意味 | 見方 |
|---|---|---|
| `rsrp` (dBm) | RSRP (Reference Signal Received Power)。基地局が送る参照信号の受信電力です | 電波の強さ (カバレッジ) の指標です。負の値で、0 に近いほど強いことを示します |
| `rsrq` (dB) | RSRQ (Reference Signal Received Quality)。RSRP と、雑音や他の基地局の電波を含む受信電力全体 (RSSI) との比です | 電波の品質の指標です。周辺の基地局からの干渉や混雑の影響を受けます。負の値で、0 に近いほど良好です |
| `sinr` (dB) | 参照信号の SN 比 (信号と、雑音・干渉との比)。通信モジュールが `AT+CPSI?` で報告する RSSNR の値です | 信号と雑音・干渉の比で、通信速度との関係が強い指標です。値が大きいほど良好です |
| `rssi` (dBm) | 雑音を含めた、受信した電波全体の強さです | 参考値です。キャリアの比較には RSRP を使用してください |
| `band` | 接続した周波数帯 (B1、B8、B28 など) です | B8・B18・B19・B26・B28 など 1 GHz 未満の周波数帯 (プラチナバンド) は、建物の奥まで届きやすい特性があります |
| `pci` / `eci` | 接続した基地局のセル (物理セル ID とセル ID) です | 同じセルどうしで比べると、アンテナや置き場所の違いを比べやすくなります |
| `earfcn` | 接続したセルの下りのチャネル番号 (EARFCN) です。v4.5 から | 周波数帯の中のどのチャネルかを示します。同じ PCI でもチャネルが違えば別のセルとして扱います |
| `rrc` | 計測したときの無線の接続状態 (RRC) です (0: RRC アイドル (待ち受け)、1: RRC 接続中)。データを送っているかどうかではありません。v4.5 から | 電波の値は、RRC アイドルと RRC 接続中で分けて比べてください |
| `rev` | 計測したときに有効だった設定の rev です。v4.5 から | アンテナや置き場所などの条件を rev ごとに変えておくと、条件ごとに集計できます |

RSRP・RSRQ・RSSI・RS-SINR の定義は、3GPP TS 36.214 (E-UTRA の物理層の測定) の 5.1.1 (RSRP)、5.1.3 (RSRQ と E-UTRA carrier RSSI)、5.1.23 (RS-SINR) にあります。RSRQ は、N × RSRP / RSSI (N は RSSI を測定する帯域のリソースブロック数) と定義されています。

- `rsrp` と `rsrq` は、`AT+CESQ` (3GPP TS 27.007) の報告値を換算しています (RSRP = 報告値 − 141 dBm、RSRQ = 報告値 / 2 − 20 dB)。
- `sinr` は、通信モジュール (SIMCom SIM7672JP) の `AT+CPSI?` の `<RSSNR>` の値をそのまま記録しています。SIMCom の AT コマンドマニュアルでは「サービングセルの参照信号の平均 SN 比」とされており、単位の記載はありません。値の範囲と RSRQ との相関から dB として扱っています。3GPP の RS-SINR と同じ方法で測定された値であるかは確認できていないため、キャリア間・時間帯間の相対的な比較に使用してください。v4.4 より前のファームウェアで記録したデータでは、`cpsi_raw` の 4 番目の値が同じものです ([docs/query.md](docs/query.md) の SQL は両方に対応しています)。
- `earfcn` は `AT+CPSI?` の `<earfcn>`、`rrc` は `AT+CSCON?` (3GPP TS 27.007) の `<mode>` です。RRC 接続中は、データの送受信や登録の手続きのあと、基地局が接続を解放するまで続きます。登録 (アタッチ) とデータ通信のセッションは、RRC アイドルの間も残ります。`AT+CPSI?` が返すトラッキングエリアコード (`tac`) と帯域幅の値 (`dlbw` / `ulbw`) も記録しています ([docs/design.md](docs/design.md))。SIM7672JP では、周辺のセルの情報と LTE の送信電力を返すコマンドが見つからなかったため、これらは記録していません。

### 値の目安

次の表は、[HiCellTek のブログ記事](https://hicelltek.com/en/blog/rsrp-rsrq-sinr-normal-values/) に掲載されている LTE の目安です。3GPP が定めた基準ではなく、測定機器ベンダーによる一般的な目安です。実際に接続できるかどうか、どの程度の通信速度が出るかは、機器、アンテナ、設置場所、混雑の状況によって異なります。

| 評価 | RSRP (dBm) | RSRQ (dB) | SINR (dB) |
|---|---|---|---|
| 非常に良好 | −80 以上 | −10 以上 | 20 以上 |
| 良好 | −80〜−90 | −10〜−12 | 13〜20 |
| 普通 | −90〜−100 | −12〜−15 | 0〜13 |
| 弱い | −100〜−110 | −15〜−17 | −5〜0 |
| 非常に弱い | −110〜−120 | −17 未満 | −5 未満 |
| 圏外に近い | −120 未満 | | |

### 比較するときの注意点

- **3 社を同時に測定しているわけではありません。** 1 時間ずつ順番に測定するため、3 社の測定時刻は異なります。時間帯による変動の影響を抑えるため、複数巡の測定結果で比較してください。
- **平均値だけでなく中央値も確認してください。** 一時的に大きく低下した値があると、平均値はその影響を受けます。
- **同じキャリアでも、接続した周波数帯によって値が変わります。** 周波数帯ごとに集計すると、差の要因を確認できる場合があります ([docs/query.md](docs/query.md) の「4. 周波数帯ごとに集計する」)。
- **`status` が `no_service` の行は、そのキャリアに接続していなかったときの記録です。** 電波の値は含まれません。件数を数えると、接続しにくさの目安になります。
- 測定結果は、特定の場所と期間において 1 台で測定したものです。キャリアのサービスエリアや通信品質を示すものではありません。

## 設定の変更

設置後でも、ユーザーコンソールで IoT SIM に **タグ** を設定すると、設定を変更できます。タグの名前は `rr_cfg`、値は `キー=値` を `;` で連結した文字列です ([タグを設定する手順](https://users.soracom.io/ja-jp/docs/air/set-tag/))。

| 目的 | タグの値の例 |
|---|---|
| 12 時間だけ測定し、その後は自動選択で測定を続ける | `rev=1;dur=12` |
| 30 分ごとにキャリアを切り替える | `rev=2;slot=30` |
| NTT ドコモとソフトバンクの 2 社だけを比較する | `rev=3;car=docomo,softbank` |
| キャリアを固定せず、自動選択で測定する | `rev=4;mode=auto` |

- `rev` は設定の版番号です。**変更するたびに、前回より大きい値を指定してください。** 前回と同じか小さい値の設定は無視されます。
- 指定しなかったキーは既定値に戻ります。維持したい設定は、毎回すべて指定してください (例: `rev=5;slot=30;car=docomo,softbank`)。
- デバイスはタグを 1 時間ごとに読み取り、次の巡回の開始時に反映します。
- 新しい設定で正常に動作しなかった場合、デバイスは自動で直前の設定に戻します。

キーの一覧、指定できる範囲、反映のタイミングは、[docs/remote-config.md](docs/remote-config.md) を参照してください。

## トラブルシューティング

| 症状 | 確認すること |
|---|---|
| Harvest Data にも Harvest Files にもデータが届かない | IoT SIM がグループに所属しているか、グループで Harvest Data と Harvest Files が有効になっているか、IoT SIM のステータスが「使用中」かを確認してください |
| 書き込み後に再起動を繰り返す | [書き込み](#2-ファームウェアの書き込み) のコマンドをもう一度実行してください。ボードのファームウェアが正式版 (`microcat1`) であることも確認してください |
| 特定のキャリアだけ値がない (`no_service` が続く) | その場所で、そのキャリアの電波が弱いか届いていない可能性があります。設置場所を変えて確認してください |
| 計測値の時刻が正しくない、または件数が少ない | Harvest Data の [送信データの時刻をタイムスタンプに利用する] と [時刻への JSON Pointer] (`/time`、ミリ秒) の設定を確認してください |
| タグを変更しても設定が反映されない | `rev` を前回より大きい値にしたかを確認してください。反映は次の巡回の開始時です (既定の設定では最大で約 3 時間後) |

## 関連ドキュメント

- [docs/query.md](docs/query.md): SORACOM Query で使用する SQL の例
- [docs/remote-config.md](docs/remote-config.md): SIM タグ `rr_cfg` による設定変更の詳細
- [docs/design.md](docs/design.md): 設計と実装の詳細 (再試行の仕組み、通信先、送信データの形式、ログの全項目、テスト、既知の課題)
