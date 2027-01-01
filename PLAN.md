# LedgerFlow — Kế hoạch dự án

Nền tảng dữ liệu tài chính chạy **hoàn toàn trên dữ liệu thật, công khai, miễn phí**: hệ thống ngân hàng Mỹ (FDIC),
báo cáo tài chính công ty niêm yết (SEC EDGAR), sổ tiền mặt và nợ của Kho bạc Mỹ (Fiscal Data), lãi suất và tỷ giá,
và giao dịch thị trường crypto theo thời gian thực (Coinbase).

Đầu ra không dừng ở pipeline: là **data product** mà data scientist và BI analyst dùng được ngay.
Chạy local bằng Docker là chính ($0). AWS chỉ ở giai đoạn cuối, tùy chọn, hỏi chi phí trước.

---

## 1. Nguyên tắc (góc nhìn senior)

1. **Bắt đầu từ người dùng, không từ công nghệ.** Mỗi bảng ở tầng gold phải trả lời được: ai dùng, để làm gì, cập nhật khi nào.
2. **Lát cắt dọc trước, mở rộng sau.** Giai đoạn 1 đi hết một domain (FDIC) từ nguồn tới dashboard + dataset cho DS, rồi mới thêm domain khác.
3. **Đúng trước, nhanh sau.** Mỗi domain có bất biến đối soát chạy tự động; dữ liệu sai bị cách ly kèm lý do, không bị lọc âm thầm.
4. **Point-in-time là mặc định cho DS.** Mọi feature đều "như đã biết tại ngày X", không rò rỉ tương lai (look-ahead bias). Đây là lỗi phổ biến nhất khi làm model tài chính.
5. **Số đo thật, không tô vẽ.** README chỉ ghi số đã đo.
6. **Chỉ dữ liệu thật.** Không sinh dữ liệu giả.

## 2. Người dùng và câu hỏi họ cần trả lời

| Người dùng | Câu hỏi / việc cần làm | Data product phục vụ |
|---|---|---|
| **Data scientist** | Dự báo ngân hàng đổ vỡ trong 12 tháng tới | `ds.bank_failure_features` (point-in-time, có nhãn, chia train/test theo thời gian) |
| Data scientist | Feature cơ bản của doanh nghiệp không rò rỉ tương lai (định giá, chất lượng lợi nhuận) | `ds.company_fundamentals_pit` (bitemporal) |
| Data scientist | Feature vĩ mô (độ dốc đường cong lợi suất, thanh khoản Kho bạc) để join as-of vào mọi model | `ds.macro_daily` |
| Data scientist | Feature thị trường: OHLCV, VWAP, biến động thực hiện | `ds.crypto_bars_1m`, `ds.crypto_realized_vol` |
| **BI analyst** | Sức khỏe ngành ngân hàng theo bang/quy mô: ROA, NIM, nợ xấu, tỷ lệ vốn, tiền gửi | Dashboard *Banking System Health* + dataset chuẩn hóa |
| BI analyst | Lịch sử sáp nhập/đổi tên ngân hàng, thị phần tiền gửi | `marts.dim_institution` (SCD2), `marts.fct_bank_quarter` |
| BI analyst | So sánh BCTC các công ty cùng ngành | Dashboard *Company Financials Explorer* |
| BI analyst | Thanh khoản Kho bạc, nợ công, lãi suất theo ngày | Dashboard *Treasury & Rates* |

Mỗi data product có: định nghĩa cột (data dictionary), chủ sở hữu, tần suất cập nhật, SLA độ tươi, kiểm tra chất lượng, ví dụ truy vấn.

## 3. Dữ liệu sẽ xử lý (tất cả là dữ liệu thật, đã kiểm tra truy cập từ máy này)

| Domain | Nguồn | Nội dung | Quy mô đã đo | Truy cập |
|---|---|---|---|---|
| **Ngân hàng** | FDIC BankFind API (`api.fdic.gov/banks`) | Báo cáo tài chính quý (call report) mọi ngân hàng được FDIC bảo hiểm | **1,687,023** bản ghi ngân hàng-quý từ 1984, 161 trường mặc định (có thể lấy nhiều hơn) | ✅ HTTP 200 |
| | | Danh mục tổ chức | **27,839** tổ chức | ✅ |
| | | Sự kiện thay đổi cấu trúc (sáp nhập, đổi tên, đóng cửa) | **586,289** sự kiện; GĐ 1 lấy 185,731 sự kiện cấp tổ chức (400,558 sự kiện cấp chi nhánh để sau) | ✅ |
| | | Danh sách ngân hàng đổ vỡ | **4,120** vụ | ✅ |
| **Kho bạc & vĩ mô** | US Treasury Fiscal Data API | Daily Treasury Statement: số dư và thu/chi tiền mặt hằng ngày | **493,989** dòng thu/chi | ✅ |
| | | Debt to the Penny: nợ công hằng ngày | **8,455** ngày | ✅ |
| | Treasury (CSV) | Đường cong lợi suất trái phiếu hằng ngày | theo năm | ✅ |
| | ECB | Tỷ giá tham chiếu hằng ngày ~30 loại tiền từ 1999 | ~7,000 ngày | ✅ |
| **Doanh nghiệp** | SEC EDGAR (`data.sec.gov`, bulk companyfacts) | Số liệu XBRL trong BCTC của mọi công ty niêm yết Mỹ, có ngày nộp và kỳ báo cáo | Hàng chục triệu fact (đo khi tải) | ✅ HTTP 200, nhưng **SEC yêu cầu User-Agent có email liên hệ** — hỏi bạn trước khi dùng |
| **Thị trường (streaming)** | Coinbase Exchange public API + WebSocket | Giao dịch thật BTC-USD, ETH-USD theo thời gian thực, có `trade_id` tăng dần | Liên tục; đo tốc độ khi chạy | ✅ REST HTTP 200 (WebSocket kiểm tra ở GĐ 5) |

Đã loại: giá cổ phiếu Stooq (chặn bot bằng JavaScript), khiếu nại CFPB (Access Denied từ Việt Nam).

## 4. Bất biến đối soát trên dữ liệu thật

| # | Domain | Bất biến | Kiểm tra thử đã chạy |
|---|---|---|---|
| 1 | Ngân hàng | Mỗi ngân hàng-quý: Tổng tài sản = Tổng nợ + Tổng vốn chủ kể cả cổ đông thiểu số (ASSET = LIAB + EQTOT) | ✅ GĐ 1: 98.26% khớp tuyệt đối, 28,233 dòng lệch ≤ 10 nghìn USD do làm tròn, 1,141 dòng (0.068%, gần hết là quỹ tiết kiệm 1984–1990) gắn cờ cảnh báo (ADR 0003) |
| 2 | Ngân hàng | Tổng toàn ngành mỗi quý khớp số tổng hợp FDIC công bố | ✅ GĐ 1: số dòng, tổng tài sản và tổng tiền gửi khớp chính xác cả 171 quý |
| 3 | Ngân hàng | Ngân hàng đã đổ vỡ không còn nộp báo cáo sau ngày đổ vỡ; mỗi sự kiện sáp nhập nối đúng 2 tổ chức | ✅ GĐ 1: 0 báo cáo sau ngày đổ vỡ (đổ vỡ từ 1993; 18 trường hợp 1990–91 dưới quản lý tạm thời được loại trừ có ghi chú); 52 sự kiện sáp nhập thiếu dữ liệu nguồn, báo cảnh báo |
| 4 | Kho bạc | Sổ tiền mặt: số dư đầu ngày + thu − chi = số dư cuối ngày; ngày hôm sau mở bằng số dư hôm trước | ✅ GĐ 4: 5,326/5,328 ngày khớp (trong giới hạn làm tròn; 2 ngày 2015-02-17, 2016-02-08 ghi rõ); liên tục 0 lỗi trên 5,327 cặp ngày; cộng dồn tháng khớp trên tổng công bố (104/112, 4 tháng điều chỉnh hai chiều bằng nhau) |
| 5 | Kho bạc | Đối soát chéo nguồn: nợ công DTS (triệu USD) = Debt to the Penny cùng ngày (thay cho so DTS với MTS, vốn khác cơ sở tiền mặt/ngân sách nên không phải đồng nhất thức) | ✅ GĐ 4: 5,325/5,328 ngày khớp tuyệt đối; 3 ngày bất thường của nguồn ghi rõ |
| 6 | Doanh nghiệp | Tài sản = Nợ + Vốn chủ (`LiabilitiesAndStockholdersEquity`); Q4 = Cả năm − 9 tháng | ✅ GĐ 5: 0.083% trong 834,606 cặp lệch > 1,000 USD (ngưỡng 0.15%); Q4 suy ra khớp Q4 báo cáo 87.8% trong 133,801 trường hợp (sàn 85%) |
| 7 | Doanh nghiệp | Restatement: bản cũ và bản sửa đều được giữ; truy vấn "như đã biết tại ngày X" trả đúng bản tại X | ✅ GĐ 5: 14.8 triệu phiên bản không chồng lấn; phát lại as-of trước mỗi lần sửa trả đúng bản cũ (ví dụ GE FY2017: −5,786 → −8,484 triệu USD) |
| 8 | Thị trường | Không hụt và không trùng `trade_id`; chỗ hụt được bù từ REST rồi đối soát lại | ✅ GĐ 6: 8,839,085 giao dịch, 0 hụt, 0 trùng, qua hai lần ngừng dài (21 giờ 49 phút và gần 6 ngày) |
| 9 | Mọi domain | Số dòng: nguồn = bronze = silver + quarantine cho mỗi lần chạy | ✅ GĐ 7: mọi domain, kiểm tra tự động mỗi lần chạy, lệch thì không công bố |

## 5. Kiến trúc

```
 FDIC API ─┐  Fiscal Data API ─┐  SEC bulk ─┐  ECB/Treasury CSV ─┐       Coinbase WebSocket
           v                   v            v                    v              │
      Batch ingest (Python, phân trang, idempotent, ghi manifest + số dòng)     v
           │                                                         Redpanda (Kafka API)
           v                                                                    │
   SeaweedFS (S3 local; MinIO images were removed from Docker Hub) + Apache Iceberg ◄───── Spark Structured Streaming (exactly-once)
     bronze (nguyên bản) → silver (đã kiểm tra contract) → quarantine (kèm lý do)
           │
   Trino ── dbt-trino: marts (star schema, SCD2, bitemporal) + ds (point-in-time features)
           │
   ├── BI: Apache Superset (dataset + metric đã chứng nhận, dashboard)
   ├── DS: PyIceberg / DuckDB / Trino từ Jupyter; notebook mẫu; dbt docs làm catalog
   └── Airflow (điều phối, backfill, SLA độ tươi) · Prometheus + Grafana · data quality report
```

Giới hạn máy (RAM 16 GB, 20 nhân): profile docker compose `core` (SeaweedFS, Iceberg REST catalog, Trino, Postgres) và
`stream` (thêm Redpanda + Spark) và `bi` (Superset); tắt các stack Docker khác khi chạy.

## 6. Lộ trình theo giai đoạn (mỗi giai đoạn có tiêu chí hoàn thành)

| GĐ | Nội dung | Tiêu chí hoàn thành | Chi phí |
|---|---|---|---|
| 0 | Nền móng: repo, CI (lint/test/dbt), compose `core`, data contract framework, ADR, `.gitattributes` LF | CI xanh; Trino đọc được bảng Iceberg mẫu | $0 |
| 1 | **Lát cắt FDIC**: ingest 1.69 triệu bản ghi + tổ chức + sự kiện + đổ vỡ → bronze/silver/quarantine → `fct_bank_quarter`, `dim_institution` (SCD2 từ sự kiện thật) | Bất biến 1, 2, 3, 9 pass; đo thời gian và số dòng | $0 |
| 2 | **Data product DS #1**: `ds.bank_failure_features` point-in-time + notebook mô hình cơ sở (chia theo thời gian, AUC, kiểm tra rò rỉ) | Notebook chạy lại được; ghi số đo AUC thật | $0 |
| 3 | **BI #1**: Superset + dashboard *Banking System Health* trên dataset chứng nhận | Ảnh dashboard với dữ liệu thật | $0 |
| 4 | Kho bạc & vĩ mô: DTS, nợ công, lợi suất, tỷ giá → `ds.macro_daily`; as-of join vào feature ngân hàng | Bất biến 4, 5 pass | $0 |
| 5 | SEC EDGAR: bulk companyfacts → mô hình bitemporal → `ds.company_fundamentals_pit` + dashboard so sánh doanh nghiệp | Bất biến 6, 7 pass (cần email cho User-Agent) | $0 |
| 6 | Streaming: Coinbase WebSocket → Redpanda → Spark → Iceberg; bù chỗ hụt từ REST; bar 1 phút, VWAP, biến động | Bất biến 8 pass; restart giữa chừng không mất/không trùng | $0 |
| 7 | Airflow cho mọi domain: lịch, backfill, SLA độ tươi, data quality report, cảnh báo | Mỗi lần chạy ghi báo cáo; SLA đo được | $0 |
| 8 | ClickHouse làm lớp phục vụ, nạp từ snapshot đã công bố, đổi phiên bản xanh/lam | Khớp Trino; benchmark thật | $0 |
| 9 | Giám sát, cảnh báo, test tích hợp, diễn tập sự cố | Mọi kịch bản đạt, có runbook | $0 |
| 10 | Phân quyền trên Trino và ClickHouse, dbt docs trên GitHub Pages | Vai trò khác nhau thấy đúng phạm vi dữ liệu | $0 |
| 11 | Rà soát tài liệu, kiến trúc, hướng dẫn bắt đầu | Người mới chạy được theo hướng dẫn | $0 |
| 13 | **Hỗ trợ quyết định**: danh sách ngân hàng cần soi mỗi quý, hai phép kiểm tra (điểm đổ vỡ, lỗ ẩn), backtest so với cách đơn giản, niêm phong dự báo | Có câu trả lời "soi bao nhiêu là đủ" bằng số đo; nêu rõ các vụ bỏ lọt | $0 |
| 12 | (Tùy chọn) AWS: S3 + Glue Catalog cho Iceberg + Athena, Terraform + OIDC | Số đo trên AWS | Hỏi trước, dự kiến < $2 |

Thứ tự ưu tiên nếu thiếu thời gian: 0 → 1 → 2 → 3 là bản tối thiểu đã có giá trị (một domain hoàn chỉnh, có DS + BI).

## 7. Rủi ro

| Rủi ro | Cách xử lý |
|---|---|
| API giới hạn tốc độ / thay đổi | Phân trang có checkpoint, retry có backoff, lưu nguyên bản ở bronze để không phải tải lại |
| SEC yêu cầu email trong User-Agent | Hỏi bạn trước khi dùng email; nếu không, bỏ domain doanh nghiệp hoặc làm sau |
| Rò rỉ tương lai trong feature DS | Mọi feature có `as_of_date`; test tự động: không dùng dữ liệu có ngày công bố > `as_of_date` |
| Trường FDIC thay đổi định nghĩa theo thời kỳ | Data contract ghi rõ phạm vi thời gian hợp lệ của từng trường; quarantine khi vi phạm |
| RAM 16 GB | Profile compose tách nhỏ; Spark local; Trino 1 node |

## 8. Quyết định

Đã chốt: repo public; email liên hệ cho SEC đọc từ `SEC_CONTACT_EMAIL` trong `.env`, không nằm trong repo. Bản AWS cần duyệt chi phí trước.

## 9. Tiến độ

| GĐ | Trạng thái |
|---|---|
| Kế hoạch | Xong: đã kiểm tra truy cập và đo quy mô các nguồn dữ liệu thật |
| 0 — Nền móng | Xong 2026-12-17: data contract framework + contract FDIC đầu tiên + data dictionary có kiểm tra lệch trong CI (21 test); lakehouse local SeaweedFS + Iceberg REST 1.9.2 + Trino 476 + Postgres 16 (khởi động lạnh 45 s, ~1.5 GB RAM khi chạy); smoke test ghi/đọc bảng Iceberg DECIMAL(38,4) chính xác; dbt-trino 1.10; CI 4 job xanh (kể cả dựng stack thật trên GitHub) + gitleaks |
| 1 — Lát cắt FDIC | Xong 2026-12-19: 1,687,023 báo cáo quý (171 quý), 27,839 tổ chức, 185,731 sự kiện, 4,120 vụ đổ vỡ → bronze/silver/quarantine → `fct_bank_quarter`, `dim_institution` (SCD2, 71,338 phiên bản), `fct_bank_failure`; bất biến 1, 2, 3, 9 pass; ingest đầy đủ 14.3 phút (1.41 GB), `dbt build` 71 s (40 node); sửa catalog Iceberg (SQLite in-memory → file WAL) và giới hạn bộ nhớ Trino/SeaweedFS |
| 2 — Data product DS #1 | Xong 2026-12-19: `ds.bank_failure_features` 1,683,293 dòng, point-in-time (báo cáo + 90 ngày), chia theo thời gian có khoảng đệm 1 năm; 6 test chống rò rỉ; notebook cơ sở (đọc bằng PyIceberg): AUC test 0.966–0.967, out-of-time 0.912–0.926; xáo nhãn → AUC trung bình 0.468; datasheet nêu rõ giới hạn (số liệu FDIC là bản đã sửa, không phải bản nộp lần đầu) |
| 3 — BI #1 | Xong 2026-12-20: 3 mart tổng hợp (`agg_banking_quarter/state_quarter/size_quarter`) + 4 test đối soát; Superset 6.1.0 (compose profile `bi`) dựng và cấp nội dung bằng code; 4 dataset chứng nhận, dashboard *Banking System Health* 14 biểu đồ + 3 bộ lọc; KPI quý 2026-09-30 khớp truy vấn Trino trực tiếp |
| 4 — Kho bạc & vĩ mô | Xong 2026-12-22: DTS (số dư, 494,529 dòng thu/chi, nợ), Debt to the Penny, đường cong lợi suất 1990→, tỷ giá ECB 1999→ → silver/marts → `ds.macro_daily` (13,504 ngày, giá trị dùng được từ ngày hôm sau) + `ds.bank_failure_features_macro`; bất biến 4, 5, 9 pass; notebook ablation: feature vĩ mô không cải thiện mô hình (test AUC 0.9676 → 0.9637) |
| 5 — SEC EDGAR | Xong 2026-12-22: bulk companyfacts + submissions (3 GB, tải 1 lần, sha256) → 127.8 triệu fact bronze → 28 triệu fact silver (53 chỉ tiêu) → `fct_financial_fact` bitemporal (14.8 triệu phiên bản, 6.04% khóa bị sửa) → `ds.company_fundamentals_pit` (1.44 triệu dòng) + dashboard *Company Financials Explorer*; bất biến 6, 7, 9 pass; gắn cờ 78 năm-công ty có lỗi gắn thẻ của chính doanh nghiệp |
| 6 — Streaming | Xong 2026-12-29: Coinbase WebSocket + bù REST → Redpanda → Spark Structured Streaming → Iceberg (MERGE) → `ds.crypto_bars_1m` (19,860 nến) và `ds.crypto_realized_vol`; bù 7.9 triệu giao dịch trong 54 phút; bản ghi hỏng vào quarantine kèm lý do; đã sửa lỗi có thể ghi trùng do WebSocket và REST lệch nhau 1 µs; bất biến 8, 9 pass |
| 7 — Airflow | Xong 2026-12-29: 4 pipeline chạy thật trên Airflow 3.4.1, đối soát lệch 0 (SEC 128.8 triệu dòng, 28 phút); công bố bằng view ghim snapshot; diễn tập xóa 1 dòng: chặn công bố, người dùng không thấy số sai; Superset đọc `published`, 24/24 biểu đồ, 6/6 KPI khớp. Bổ sung 2027-01-01: bảng giao dịch crypto chuyển sang incremental, khớp tuyệt đối bản dựng lại từ đầu; SEC giữ dựng lại toàn bộ vì báo cáo mới làm đổi cả dòng cũ |
| 8 — ClickHouse | Xong 2026-12-29: nạp 8.8 triệu giao dịch + 14.9 triệu fact từ snapshot đã công bố trong 48 giây, 11/11 kiểm tra khớp Trino; tra cứu 7–43 ms (Trino 82–289 ms); quét toàn bộ giao dịch thì Trino nhanh hơn. Bổ sung 2027-01-01: dashboard Crypto Market Intraday đọc từ ClickHouse, 11/11 biểu đồ, 3/3 số lớn khớp, đã [thử với vai người dùng](docs/user-trials/2027-01-01-crypto-dashboard.md); 7 test tích hợp trên ClickHouse thật |
| 9 — Độ tin cậy | Xong 2026-12-29: Prometheus + Grafana + 7 cảnh báo có test, 5 test tích hợp (Postgres, Redpanda), 4/4 kịch bản sự cố đạt; diễn tập phát hiện và sửa lỗi "catalog chết mà báo khỏe". Bổ sung 2027-01-01: message bị từ chối được giữ nguyên từng byte trong topic `coinbase.matches.dlq`, diễn tập 2/2; báo lượt chạy trễ hạn từ Airflow tới Prometheus (cảnh báo thứ 8), ảnh Grafana của diễn tập catalog ngừng |
| 10 — Phân quyền | Xong 2026-12-29: 3 vai trò trên Trino, 81 câu lệnh kiểm tra thật, 0 sai lệch; người dùng `bi` chỉ đọc trên ClickHouse; dbt docs trên GitHub Pages |
| 11 — Tài liệu | Xong 2026-12-29: kiến trúc, hướng dẫn bắt đầu, sửa các lỗi tìm thấy khi rà soát README và PLAN |
| 12 — AWS | Xong 2027-01-01: 24 bảng đã công bố (33,6 triệu dòng) lên S3 dạng Iceberg + Glue Catalog, Athena khớp Trino từng giá trị 24/24, 31/31 kiểm tra đạt; hạ tầng tạo và xóa qua GitHub OIDC; truy vấn khoảng 0,01 USD; đã xóa hết |
| 13 — Hỗ trợ quyết định | Xong 2026-12-30: thêm 1,033,266 dòng giá trị chứng khoán từ FDIC (đối soát lệch 0) → `fct_bank_solvency` → `ds.bank_watch_scores` (724,432 dòng, 104 quý). Từ 2014, soi 25 ngân hàng mỗi quý bắt được 44/58 vụ đổ vỡ (tỷ lệ đơn giản tốt nhất: 39); soi 100 thì thêm 3 vụ. Mô hình bỏ lọt SVB, phép kiểm tra lỗ ẩn gắn cờ trước 163 ngày; cả hai bỏ lọt Signature và First Republic. Quý 2026-12-29 đã niêm phong |

## 10. Kế hoạch tiếp theo

Nguyên tắc: làm sâu thêm, không thêm công nghệ. Mỗi bước phải trả lời được một câu hỏi mà bước trước còn bỏ ngỏ.

| Bước | Câu hỏi | Việc cần làm | Tiêu chí hoàn thành | Chi phí |
|---|---|---|---|---|
| A. Chấm điểm dự báo thật | Danh sách có đúng khi chưa biết trước kết quả không? | **Lệnh chấm xong 2026-12-30** (`python -m ledgerflow.watch score`, [luật chốt trước](docs/experiments/2026-12-30-scoring-the-sealed-list.md)); chạy lại 48 quý cũ khớp backtest tuyệt đối. Còn lại: mỗi quý niêm phong một danh sách rồi chấm | Có bảng thành tích công khai, kể cả lần sai. Đợt niêm phong đầu chấm đủ vào cuối 2027 | $0 |
| B. Dùng số liệu nộp lần đầu | Backtest đang được lợi bao nhiêu từ số liệu đã sửa? | **Xong 2026-12-30.** FFIEC không giữ bản gốc; dùng bản sao sớm của Chicago Fed cho 7 quý 2003–2006 ([thí nghiệm](docs/experiments/2026-12-30-first-filed-values.md)) | Top 25 trùng 22,3; bỏ báo cáo cuối trước khi sập thì còn 33/58 (từ 44). Từ 2014 không có bản gốc miễn phí | $0 |
| C. Điểm mù First Republic | Lỗ ẩn nằm ở khoản vay thì sao? | **Xong 2026-12-30, không đưa vào sản phẩm.** Công thức và tiêu chí được công khai trước khi tính ([thí nghiệm](docs/experiments/2026-12-30-hidden-loan-losses.md)) | Bắt thêm First Republic trước 215 ngày, nhưng thêm tới 82 cảnh báo một quý (tối đa cho phép 25) và tương quan với số công bố chỉ 0.31 (cần 0.5) | $0 |
| D. Thử với người dùng | Người ngoài có hiểu và dùng được không? | **Xong bằng agent 2026-12-30** (theo yêu cầu, agent đóng vai sáu người đọc báo cáo, thêm một người thử bảng báo cáo năm, [chi tiết](docs/user-trials/2026-12-30-three-readers.md)). Đây không phải phản hồi của người thật | Đã ghi chỗ hiểu sai và sửa báo cáo; thêm ô tra một ngân hàng | $0 |
| E. Chạy thử trên máy trắng | Hướng dẫn có chạy được không? | **Xong 2026-12-30.** Bản cũ không chạy được tới danh sách; sửa 5 lỗi và thêm lệnh `python -m ledgerflow.quickstart` ([chi tiết](docs/user-trials/2026-12-30-fresh-install.md)) | Ubuntu trắng: 22–25 phút; Windows, bản clone mới: 47 phút; danh sách trùng từng byte với bản niêm phong. Tự chạy lại mỗi tháng trên GitHub | $0 |
| F. GĐ 12 trên AWS | Có chạy được trên đám mây không? | **Xong 2027-01-01** ([kết quả](docs/RESULTS.md#the-gold-tables-on-aws-measured-2027-01-01)) | Số đo trên AWS | Khoảng 0,01 USD truy vấn |

B, C, D, E đã xong. Bước A lặp lại mỗi quý. Việc tiếp theo nằm ở mục 11, chặng 2.

## 11. Kế hoạch dài hạn (viết 2026-12-30)

**Đích đến:** một hệ thống cảnh báo sớm rủi ro tài chính mà người dùng dựa vào được để quyết định, có thành tích dự báo công khai,
kể cả những lần sai.

Đây là phương hướng, không phải thiết kế. Chặng đang làm cần rõ đến công thức; chặng kế tiếp cần rõ câu hỏi; các chặng xa chỉ cần
hướng đi. Thời gian là ước lượng cho việc làm ngoài giờ. Các bước ở mục 10 nằm trong chặng 1 và 4.

| Chặng | Người dùng quyết định được gì | Việc chính | Xong khi | Điều chưa biết, phải tìm hiểu trước |
|---|---|---|---|---|
| 1. Tin được (quý 1/2027) | Danh sách này đáng tin đến đâu? | So số liệu nộp lần đầu với bản đã sửa (mục 10, B); thử hướng dẫn trên máy trắng (E); lệnh chấm dự báo (A) | Biết backtest được lợi bao nhiêu từ số đã sửa | Có tải được bản nộp gốc miễn phí không |
| 2. Kịch bản (quý 2/2027; **bản đầu xong 2026-12-30**, [kết quả](docs/experiments/2026-12-30-rate-and-run-scenarios.md); **phát lại 2008 bằng nợ xấu, 2027-01-01, không đạt**: 144/322 vụ, trong khi chỉ xếp theo khoản vay xây dựng so với vốn được 163, [kết quả](docs/experiments/2027-01-01-loan-loss-replay-2008.md); thêm khoản vay này vào mô hình cũng không đạt: 250/509 vụ, bằng hiện nay, [kết quả](docs/experiments/2027-01-01-construction-loans.md)) | Nếu lãi suất tăng hoặc tiền gửi bị rút, ngân hàng nào thiếu vốn hoặc tiền mặt trước? | Người dùng tự đổi giả định; dùng phần lỗ trái phiếu đã có số công bố | Phát lại được 2008 và 2023; nêu rõ vụ nào vẫn lọt | Tỷ lệ tiền gửi bị rút bao nhiêu là hợp lý |
| 3. Cảnh báo sớm hơn (quý 3/2027; **thử hai lần 2026-12-30, không đạt**: hơn mọi cách đơn giản nhưng chỉ 7,4% rồi 8,6% cảnh báo đúng, mốc là 10%, [lần 1](docs/experiments/2026-12-30-early-weakening.md), [lần 2](docs/experiments/2026-12-30-early-weakening-second-try.md); **danh sách nhìn xa ba năm, 2027-01-01, không đạt**: 119/2.200 chỗ đúng, cần 220, [kết quả](docs/experiments/2027-01-01-three-year-list.md); đóng lại, không thử thêm trên các vụ 2008–2010 đến khi có kết quả thật mới) | Ngân hàng nào sắp yếu đi, khi vẫn còn thời gian hành động? | Dự đoán tụt vốn hoặc thua lỗ trong 4 quý tới; thử thêm thất nghiệp, giá nhà, tiền gửi theo chi nhánh | Tốt hơn cách đơn giản, nếu không thì bỏ | "Yếu đi" định nghĩa thế nào cho đúng việc người dùng cần |
| 4. Người dùng thật (quý 4/2027) | Người ngoài có tự ra quyết định được không? | Trang tra cứu (xong); báo khi thứ hạng đổi mạnh ([đã đo, không đáng làm](docs/experiments/2026-12-30-rank-jumps.md)); mời 3 đến 5 người dùng thử (mục 10, D) | Có người quay lại dùng ở quý sau | Ai chịu dùng thử, họ cần dạng nào |
| 5. Doanh nghiệp (2028; **thử nhanh hai câu hỏi 2026-12-30, chưa xây**: [lợi nhuận bị sửa sau](docs/experiments/2026-12-30-company-restatements.md) đạt sát mốc (15,03% so với 15%), chờ xác nhận bằng báo cáo nộp năm 2025: danh sách đã [niêm phong 2027-01-01](docs/experiments/2027-01-01-company-lists-sealed.md), xem sớm thì đang hụt (12 báo cáo bị sửa, cần 15,8), chấm chính thức tháng 1/2028; [công ty tự rút báo cáo](docs/experiments/2026-12-30-nonreliance-notices.md) thì mô hình chỉ nhỉnh hơn hai dấu hiệu đơn giản, nên hai dấu hiệu thành bảng [`ds.annual_report_signs`](docs/ds/annual_report_signs.md)) | Công ty nào nên đọc kỹ báo cáo trước khi tin số? | Dự đoán việc phải sửa báo cáo tài chính, từ dữ liệu SEC đã có | Có backtest riêng, so với cách đơn giản | Phân biệt sai sót nghiêm trọng với điều chỉnh thông thường |
| 6. Nối rủi ro (sau 2028; [khảo sát dữ liệu 2026-12-31](docs/experiments/2026-12-31-bank-parent-links.md): nên bắt đầu từ quận, vì tên công ty mẹ thiếu ở đúng các vụ lớn; **phần quận làm sớm 2026-12-31, không đạt sát mốc**: tìm trước được 47,3% quận bị ảnh hưởng (mốc 50%), quận bị ảnh hưởng mất thêm 4,4 điểm chi nhánh (mốc 5), [kết quả](docs/experiments/2026-12-31-county-exposure.md); chỉ làm [bảng tra cứu](docs/ds/county_bank_deposits.md), không xếp hạng; **kinh tế địa phương thử 2026-12-31, không đạt**: giá nhà và thất nghiệp không giúp thấy khủng hoảng sớm hơn, 41/170 quận so với 40, [kết quả](docs/experiments/2026-12-31-local-economy.md); **công ty mẹ trên SEC thử 2 bản, không đạt**: 26/30 liên kết đúng, cần 28, [kết quả](docs/experiments/2026-12-31-bank-sec-parents.md), không công bố bảng) | Một ngân hàng gãy thì ai bị ảnh hưởng? | Nối ngân hàng, công ty mẹ niêm yết và kinh tế địa phương | Giải thích lại được một đợt khủng hoảng cũ | Nguồn miễn phí nào nối được các bên |

Lỗ ẩn trong khoản vay đã thử và không đạt (mục 10, C), nên chặng 2 không được coi ước lượng đó là số liệu. Chỉ thử lại khi có cách
ước lượng mới, chỉnh theo giá trị khoản vay đã công bố, và tiêu chí được chốt trước.

### Trước mỗi chặng: 5 câu phải trả lời

1. Ai dùng kết quả này, để quyết định việc gì?
2. Dữ liệu có thật, miễn phí và đủ lịch sử không?
3. Người trong ngành đang tính việc này thế nào?
4. Cách đơn giản nhất để so sánh là gì?
5. Kết quả thế nào thì làm tiếp, thế nào thì bỏ? Ghi và đẩy lên trước khi tính.

Sau đó thử nhanh trên một phần dữ liệu. Có tín hiệu mới xây hoàn chỉnh.

### Sau mỗi kết quả dùng được: thử với vai người dùng

Khi một kết quả đủ hoàn thiện để người khác dùng (báo cáo, bảng, dashboard, trang tra cứu), một agent độc lập đóng vai người dùng thử nó
trước khi coi là xong.

1. **Chọn vai** hợp với kết quả: người giữ quỹ của một công ty, chuyên viên tín dụng, người phân tích BI, data scientist.
2. **Chỉ đưa thứ người dùng thật nhìn thấy**, cùng một việc phải quyết định. Không đưa code, không giải thích thêm, không nói kết quả mong đợi.
3. **Agent phải trả lời:** quyết định là gì; dựa vào con số nào, ở đâu; tin đến mức nào; điều gì khó hiểu hoặc dễ hiểu sai; còn thiếu gì để quyết định.
4. **Đối chiếu** từng nhận định với dữ liệu. Nhận định sai do trình bày là lỗi của sản phẩm: sửa rồi thử lại bằng một agent mới.
5. **Ghi lại** ở `docs/user-trials/`: vai, việc được giao, nhận định, chỗ hiểu sai, đã sửa gì. Không ghi tên ngân hàng đang hoạt động.

Đạt khi agent ra được quyết định có căn cứ, dẫn đúng số và nêu đúng giới hạn. Đây là thử nghiệm bằng agent, không thay được người thật ở chặng 4 và
không được ghi là phản hồi của người dùng.

### Mỗi quý

Chạy pipeline khi FDIC có số mới, niêm phong danh sách mới, chấm danh sách cũ khi đã đủ 12 tháng, ghi cả lần sai.

### Nguyên tắc

- Mỗi lần một chặng. Không tốt hơn cách đơn giản thì ghi lại và bỏ.
- Chỉ thêm công nghệ khi đang vướng thật. Giữ chi phí gần $0.
- Không công khai nhận định rủi ro kèm tên ngân hàng đang hoạt động.
