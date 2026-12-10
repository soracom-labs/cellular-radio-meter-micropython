# SORACOM Query による集計

デバイスが Harvest Data に送信した計測値を、[SORACOM Query](https://users.soracom.io/ja-jp/docs/query/) の SQL で集計する例を示します。

> **どの SQL も、`<SIM_ID>` だけをご自身の SIM ID に置き換えれば、そのまま使用できます。** SIM ID は、ユーザーコンソールの SIM 詳細画面で確認できます (「事前準備」の手順 2)。

## 事前準備

1. [ユーザーコンソール](https://console.soracom.io/) で、表示を **グローバルカバレッジ** に切り替えます (plan01s の IoT SIM のデータはグローバルカバレッジに保存されます)。
2. SIM 管理画面で、測定に使用した IoT SIM の詳細画面を開き、**SIM ID** を確認します。
3. SORACOM Query Studio を開き、SQL を入力できる画面 (アドバンスドモード) に切り替えます。手順は [SORACOM Query Studio を表示する](https://users.soracom.io/ja-jp/docs/query/launch-query-studio/) を参照してください。
4. 以下の SQL を貼り付けて実行します。

### 注意事項

- **無料クエリ (Free プラン) で利用できます。** 申し込みは不要です。実行回数には上限があり、1 回の実行時間は 60 秒以内です。プランと実行回数については、[SORACOM Query のプラン](https://users.soracom.io/ja-jp/docs/query/plans-overview/) を参照してください。
- **Harvest Data のデータ保持期間は 40 日間です。** 保存しておきたい結果は、Query Studio から CSV 形式でダウンロードしてください。
- **`TIMESTAMP` 列は UTC (協定世界時) です。** 日本時間は UTC より 9 時間進んでいます。以下の例では、日本時間に変換した列 (`time_jst`、`jst_timestamp`) を出力しています。CSV に出力すると、これらの列の末尾に `Z` が付く場合がありますが、値は日本時間です。
- `carrier` が `auto` の行は、キャリアを固定せずに自動選択で測定した記録です (実行時間の終了後など)。3 社の比較では除外しています。
- SINR は、ファームウェア v4.4 以降では `CONTENT:sinr` に、それより前の版では `CONTENT:cpsi_raw` の 4 番目の値に記録されています。以下の SQL では `COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4)))` として、どちらの版のデータも集計できるようにしています。値の意味は [README の「結果の見方」](../README.md#結果の見方) を参照してください。
- 計測値は `CONTENT` 列に JSON 形式で保存されています。`CONTENT:rsrp` のように指定すると、JSON 内の値を取り出せます。各キーの意味は、[design.md の「Harvest Data のレコード」](design.md#harvest-data-のレコード) を参照してください。

## 1. 受信したデータを確認する

最新の 20 件を表示し、データが届いていることを確認します。

```sql
SELECT
  CONVERT_TIMEZONE('UTC', 'Asia/Tokyo', TIMESTAMP) AS time_jst,
  CONTENT:type::STRING   AS type,
  CONTENT:target::STRING AS carrier,
  CONTENT:rsrp::NUMBER   AS rsrp,
  CONTENT:band::STRING   AS band,
  CONTENT
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -1, CURRENT_TIMESTAMP())
ORDER BY TIMESTAMP DESC
LIMIT 20;
```

## 2. キャリアごとに比較する

キャリアごとの件数、RSRP の平均値と中央値、RSRQ と SINR の平均値を集計します。結果を比較する際の基本となる集計です。

```sql
SELECT
  CONTENT:target::STRING              AS carrier,
  COUNT(*)                            AS samples,
  ROUND(AVG(CONTENT:rsrp::NUMBER), 1) AS rsrp_avg,
  MEDIAN(CONTENT:rsrp::NUMBER)        AS rsrp_median,
  ROUND(AVG(CONTENT:rsrq::FLOAT), 1)  AS rsrq_avg,
  ROUND(AVG(COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4)))), 1) AS sinr_avg
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -7, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:rsrp IS NOT NULL  -- 圏外 (no_service) の計測を除外します
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
GROUP BY 1
ORDER BY rsrp_avg DESC;
```

期間を指定して集計する場合は、`TIMESTAMP >= DATEADD(...)` の行を次のように書き換えます。日時は UTC で指定します (日本時間から 9 時間を引いた値)。

```sql
  -- 日本時間 12 月 8 日 10:00 から 12 月 9 日 10:00 まで
  AND TIMESTAMP >= '2026-12-08 01:00:00'
  AND TIMESTAMP <  '2026-12-09 01:00:00'
```

`rsrp_avg` と `rsrp_median` の差が大きいキャリアは、一時的に値が大きく低下した時間帯があります。「3. 時系列の変化をグラフで確認する」で確認してください。

## 3. 時系列の変化をグラフで確認する

2 分ごとの計測値を、平均などで集約せずに時刻順に出力します。測定期間全体の変化を俯瞰できます。

```sql
SELECT
  CONVERT_TIMEZONE('UTC', 'Asia/Tokyo', TIMESTAMP) AS jst_timestamp,
  CONTENT:target::STRING AS carrier,
  CONTENT:rsrp::NUMBER   AS rsrp,
  CONTENT:rsrq::FLOAT    AS rsrq,
  COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4))) AS sinr
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -7, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:rsrp IS NOT NULL  -- 圏外 (no_service) の計測を除外します
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
ORDER BY jst_timestamp;
```

実行後に [チャートで表示] をクリックし、次のとおり設定します。

| 項目 | 設定値 |
|---|---|
| チャートの種類 | グループチャート |
| 主要次元 | `JST_TIMESTAMP` |
| グループ | `CARRIER` |
| 値 | `RSRP` (電波の品質を確認する場合は `RSRQ` または `SINR`) |

![SORACOM Query Studio のグループチャート (キャリア別 RSRP の時系列、2026 年 12 月 10 日の例)](images/query-timeseries-rsrp.png)

![SORACOM Query Studio のグループチャート (キャリア別 RSRQ の時系列、2026 年 12 月 10 日の例)](images/query-timeseries-rsrq.png)

グラフの見方は次のとおりです。

- キャリアを 1 時間ずつ順番に測定するため、棒の色は 1 時間ごとに切り替わります。色によって、各時刻にどのキャリアを測定していたかを確認できます。
- RSRP と RSRQ は負の値のため、棒は 0 から下向きに伸びます。**棒の下端が計測値** を示し、下端が 0 に近いほど良好な電波です。
- SINR は正と負の両方の値をとります。上向きの棒が長いほど良好で、下向きの棒は雑音や干渉が信号を上回っている状態です。
- 折れ線表示に切り替えると、測定していない時間帯も線で結ばれます。キャリアを比較する場合は、棒グラフでの表示を推奨します。

## 4. 周波数帯ごとに集計する

同じキャリアでも、接続した周波数帯 (バンド) によって電波の強さが異なります。キャリア間の差の要因を確認する際に使用します。

```sql
SELECT
  CONTENT:target::STRING              AS carrier,
  CONTENT:band::STRING                AS band,
  COUNT(*)                            AS samples,
  ROUND(AVG(CONTENT:rsrp::NUMBER), 1) AS rsrp_avg,
  MEDIAN(CONTENT:rsrq::FLOAT)         AS rsrq_median,
  MEDIAN(COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4)))) AS sinr_median
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -7, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:band IS NOT NULL
GROUP BY 1, 2
ORDER BY 1, 2;
```

B8・B18・B19・B26・B28 など 1 GHz 未満の周波数帯 (プラチナバンド) は、建物の奥まで届きやすい特性があります。窓際と部屋の内側でこれらの周波数帯の件数が大きく異なる場合は、設置場所の影響が考えられます。

## 5. 時間帯ごとに集計する

日本時間の時刻 (0〜23 時) ごとの平均値を集計します。時間帯によって混雑の程度が変わると、RSRQ に差が表れる場合があります。複数日の測定データで確認してください。

```sql
SELECT
  CONTENT:target::STRING AS carrier,
  HOUR(CONVERT_TIMEZONE('UTC', 'Asia/Tokyo', TIMESTAMP)) AS hour_jst,
  COUNT(*)                            AS samples,
  ROUND(AVG(CONTENT:rsrp::NUMBER), 1) AS rsrp_avg,
  ROUND(AVG(CONTENT:rsrq::FLOAT), 1)  AS rsrq_avg,
  ROUND(AVG(COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4)))), 1) AS sinr_avg
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -14, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:rsrp IS NOT NULL  -- 圏外 (no_service) の計測を除外します
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
GROUP BY 1, 2
ORDER BY 1, 2;
```

## 6. 接続できなかった回数を集計する

キャリアを固定している間に接続できていなかった計測 (`status` が `no_service`) の割合を集計します。電波の強さの平均値だけでは分からない、接続しにくさの目安になります。

```sql
SELECT
  CONTENT:target::STRING AS carrier,
  COUNT(*) AS samples,
  COUNT_IF(CONTENT:status::STRING = 'no_service') AS no_service,
  ROUND(100 * COUNT_IF(CONTENT:status::STRING = 'no_service') / COUNT(*), 1) AS no_service_pct
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -7, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
GROUP BY 1
ORDER BY 1;
```

キャリアの切り替え結果 (接続できたか、試行回数、所要時間) は、`type` が `switch` のレコードに記録されています。

```sql
SELECT
  CONVERT_TIMEZONE('UTC', 'Asia/Tokyo', TIMESTAMP) AS time_jst,
  CONTENT:target::STRING      AS carrier,
  CONTENT:registered::BOOLEAN AS registered,
  CONTENT:attempts::NUMBER    AS attempts,
  CONTENT:sec::NUMBER         AS seconds
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= DATEADD(day, -3, CURRENT_TIMESTAMP())
  AND CONTENT:type::STRING = 'switch'
ORDER BY TIMESTAMP;
```

## 7. 設置場所ごとに比較する

測定の途中で設置場所を変えた場合は、移動した時刻で区切って比較します。以下の日時は例です。実際に設置場所を変えた時刻に書き換えてください。時刻は UTC で指定します (日本時間から 9 時間を引いた値)。

```sql
SELECT
  CASE
    WHEN TIMESTAMP < '2026-12-09 12:00:00' THEN '1_窓際'
    ELSE '2_部屋の内側'
  END                                 AS place,
  CONTENT:target::STRING              AS carrier,
  COUNT(*)                            AS samples,
  ROUND(AVG(CONTENT:rsrp::NUMBER), 1) AS rsrp_avg,
  ROUND(AVG(CONTENT:rsrq::FLOAT), 1)  AS rsrq_avg,
  ROUND(AVG(COALESCE(CONTENT:sinr::NUMBER, TRY_TO_NUMBER(SPLIT_PART(CONTENT:cpsi_raw::STRING, ',', 4)))), 1) AS sinr_avg
FROM HARVEST_DATA
WHERE SIM_ID = '<SIM_ID>'
  AND TIMESTAMP >= '2026-12-08 01:00:00'
  AND TIMESTAMP <  '2026-12-10 12:00:00'
  AND CONTENT:type::STRING = 'sample'
  AND CONTENT:rsrp IS NOT NULL  -- 圏外 (no_service) の計測を除外します
  AND CONTENT:target::STRING IN ('kddi', 'docomo', 'softbank')
GROUP BY 1, 2
ORDER BY 1, 2;
```

## SQL アシスタントの利用

SORACOM Query Studio の SQL アシスタントを利用すると、日本語で指示して SQL を生成できます。指示の例を示します。

```text
HARVEST_DATA テーブルで、SIM ID が <SIM_ID> のデータのうち、CONTENT の type が sample のものについて、
CONTENT の target ごとに CONTENT の rsrp の平均と中央値を出してください。期間は直近 7 日間です。
```

生成された SQL を実行する前に、`SIM_ID` と期間の条件が正しいことを確認してください。

## 旧バージョンのデータについて

v4.1 より前のファームウェアで送信した計測値には、`type` キーがありません。これらのデータも含めて集計する場合は、`CONTENT:type::STRING = 'sample'` の代わりに `COALESCE(CONTENT:type::STRING, 'sample') = 'sample'` を指定してください。
