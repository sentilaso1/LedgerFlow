# LedgerFlow — Kế hoạch dự án

Pipeline dữ liệu tài chính: sổ cái kép (double-entry) và báo cáo tài chính, có đối soát tuyệt đối,
chạy local bằng Docker là chính (miễn phí), AWS chỉ ở giai đoạn cuối và hỏi chi phí trước.

## 1. Mục tiêu

Chứng minh những gì ngân hàng / fintech cần ở một data engineer:

| Năng lực | LedgerFlow chứng minh bằng |
|---|---|
| Đúng từng đồng | Mọi bút toán: tổng Nợ = tổng Có theo từng loại tiền; bảng cân đối thử (trial balance) = 0 mỗi ngày |
| Không mất, không trùng | CDC từ OLTP → lakehouse: số dòng khớp tuyệt đối theo ngày; trùng theo idempotency key = 0 |
| Dữ liệu đến trễ / sai thứ tự | Sự kiện trễ được ghi đúng ngày hiệu lực, đóng sổ có thể mở lại có kiểm soát |
| Lịch sử và sửa sai | Mô hình **bitemporal** (ngày hiệu lực vs ngày ghi nhận) cho restatement báo cáo tài chính |
| Bảo mật | Tokenize PII, row-level security, phân quyền theo vai trò |
| Vận hành | Orchestration, data quality report, lineage, alert, IaC, CI |

## 2. Dữ liệu sẽ xử lý

| # | Nguồn | Nội dung | Quy mô dự kiến | Trạng thái truy cập |
|---|---|---|---|---|
| A | **Giao dịch tổng hợp** do dự án tự sinh (ghi rõ là synthetic) | Khách hàng, tài khoản đa tiền tệ, chuyển khoản, thanh toán thẻ, phí, đổi ngoại tệ, hoàn tiền/chargeback; cố ý có sự kiện trễ, sai thứ tự, gửi trùng | Mặc định 10 triệu giao dịch / 1 năm (~25 triệu dòng bút toán), chỉnh được | Tự sinh, không cần mạng |
| B | **Tỷ giá tham chiếu ECB** (eurofxref-hist) | Tỷ giá hằng ngày ~30 loại tiền so với EUR từ 1999 | Khoảng 7.000 ngày × ~30 loại tiền | Đã kiểm tra: tải được (HTTP 200) |
| C | **SEC EDGAR Financial Statement Data Sets** | Số liệu BCTC (XBRL) của mọi công ty niêm yết Mỹ theo quý: `sub` (hồ sơ), `num` (con số), `tag`, `pre` | Vài triệu dòng `num` mỗi quý; dự kiến 2020–2024 (20 quý), đo thật khi tải | SEC yêu cầu User-Agent có email liên hệ (đang 403) — **hỏi bạn trước khi dùng email** |

Lưu ý dữ liệu:
- Số tiền luôn là `DECIMAL(38, 4)` (hoặc minor units kiểu `BIGINT`), không bao giờ float.
- Mã tiền theo ISO 4217. ECB không có VND, nên tài khoản dùng EUR/USD/GBP/JPY/SGD…
- Ngày cuối tuần/ngày lễ không có tỷ giá: dùng tỷ giá ngày làm việc gần nhất trước đó, ghi rõ trong contract.

## 3. Kiến trúc

```
Generator ──> Postgres (OLTP: accounts, transfers, journal)
                  │  Debezium (CDC, logical replication)
                  v
              Redpanda (Kafka API) ── schema registry
                  │  Spark Structured Streaming (exactly-once, checkpoint)
                  v
   MinIO (S3 local) + Apache Iceberg: bronze (raw CDC) → silver (journal sạch) → quarantine
                  │                                  ^
   ECB FX (batch) ┘    SEC EDGAR (batch, bitemporal) ┘
                  v
   Trino (query Iceberg) ── dbt-trino: sổ cái, số dư, trial balance, đóng sổ, đa tiền tệ, BCTC
                  v
   Airflow (điều phối + đối soát) · Grafana/Prometheus · OpenLineage
```

Giữ máy nhẹ (RAM 16 GB): tắt stack TrustFlow khi chạy LedgerFlow; Redpanda thay Kafka (ít RAM);
Spark local mode; Trino 1 node; profile docker compose tách `core` (≤ 8 GB) và `full`.

AWS (giai đoạn cuối, tùy chọn): MinIO → S3, Iceberg catalog → Glue Data Catalog, truy vấn bằng Athena.

## 4. Các bất biến đối soát (reconciliation invariants)

1. Mỗi bút toán: Σ Nợ = Σ Có theo từng loại tiền. Sai → quarantine kèm lý do.
2. Trial balance toàn hệ thống = 0 mỗi ngày đóng sổ.
3. Số dư cuối ngày (snapshot) = số dư đầu ngày + Σ bút toán trong ngày (tính lại độc lập).
4. CDC đầy đủ: số dòng OLTP = bronze = silver + quarantine theo từng ngày.
5. Idempotency: số giao dịch trùng `idempotency_key` sau xử lý = 0.
6. Quy đổi tiền: dùng đúng tỷ giá theo ngày hiệu lực; mọi quy đổi truy được về dòng tỷ giá gốc.
7. EDGAR: Tổng tài sản = Nợ phải trả + Vốn chủ (trong ngưỡng làm tròn); restatement giữ cả bản cũ lẫn mới.

## 5. Lộ trình theo giai đoạn

| GĐ | Nội dung | Kết quả kiểm chứng | Chi phí |
|---|---|---|---|
| 0 | Khung dự án: repo, CI (lint, test), ADR template, docker compose profile | CI xanh | $0 |
| 1 | Data contract tài chính (DECIMAL, ISO 4217, ngày làm việc, phân loại PII) + generator sổ cái kép | Test: mọi bút toán sinh ra cân Nợ/Có | $0 |
| 2 | Postgres OLTP + generator ghi liên tục, có sự kiện trễ / trùng / đảo ngược | Đếm được loại sự kiện đã sinh | $0 |
| 3 | CDC: Debezium → Redpanda + schema registry | Số sự kiện CDC = số thay đổi OLTP | $0 |
| 4 | Spark Structured Streaming → Iceberg bronze/silver/quarantine, exactly-once | Restart giữa chừng không mất/không trùng | $0 |
| 5 | dbt sổ cái: journal, số dư, trial balance, đóng sổ ngày, FX từ ECB | Bất biến 1, 2, 3, 6 pass | $0 |
| 6 | SEC EDGAR batch + mô hình bitemporal + kiểm tra cân đối BCTC | Bất biến 7; truy vấn "BCTC như đã biết tại ngày X" | $0 |
| 7 | Airflow điều phối + bộ đối soát + data quality report | Bất biến 4, 5; báo cáo mỗi lần chạy | $0 |
| 8 | Bảo mật & governance: tokenize PII, row-level security trên Trino, lineage | Vai trò khác nhau thấy dữ liệu khác nhau | $0 |
| 9 | Observability (Grafana), README có số đo thật, ADR, dbt docs trên GitHub Pages | Ảnh dashboard + số liệu thật | $0 |
| 10 | (Tùy chọn) Chạy trên AWS: S3 + Glue Catalog + Athena, Terraform + OIDC | Số đo trên AWS | Hỏi trước, dự kiến < $2 |

## 6. Rủi ro

| Rủi ro | Cách xử lý |
|---|---|
| RAM 16 GB không đủ cho cả stack | Profile `core`, Redpanda, Spark local, tắt TrustFlow khi chạy |
| SEC chặn request thiếu email liên hệ | Hỏi bạn trước khi dùng email; nếu không, dùng một số quý đã tải tay |
| Dữ liệu tổng hợp bị coi là "không thật" | Ghi rõ synthetic; phần thật là tỷ giá ECB và BCTC SEC |
| Exactly-once khó với streaming | Idempotency key + Iceberg MERGE + test restart có chủ đích |

## 7. Tiến độ

| GĐ | Trạng thái |
|---|---|
| 0 — Kế hoạch | Đã viết kế hoạch này |
